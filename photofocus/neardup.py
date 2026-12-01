"""Stages 3b + 4 — near-duplicate grouping and deterministic ranking.

Edges between visually-similar files are found with a BK-tree over pHash (confirmed
by dHash), plus a burst signal (same camera + capture within a few seconds). A
union-find turns edges into groups, then a deterministic ruling assigns roles:

  * RAW + its JPEG twin            -> kind 'raw_jpeg', per `raw_jpeg_policy`
  * same picture, different size   -> kind 'near', auto keeper = best quality copy
  * genuine burst / ambiguous      -> kind 'near', role 'undecided' (deferred to AI)

"Same picture" vs "burst" is decided by group cohesion: if every member is within
a tiny pHash distance they're the same frame re-encoded/resized (safe to auto-pick
the best); if they differ more, it's a real burst and we defer to the Phase-4 AI
stage rather than guess which frame is best."""

from __future__ import annotations

import os
from datetime import datetime
from pathlib import Path

from photofocus import explain
from photofocus.bktree import BKTree, hamming
from photofocus.grouping import _keeper_sort_key

# Hamming-distance thresholds on the 64-bit hashes.
#
# pHash and dHash have opposite failure modes (measured): pHash is noisy on smooth
# gradients but catches localized changes; dHash is stable under re-encode/resize
# but can miss small localized edits. So we use an ensemble for grouping rather
# than trusting either alone:
#   edge  iff  min(pHash,dHash) <= T_TIGHT  AND  max(pHash,dHash) <= T_CAP
# i.e. at least one hash strongly agrees, and neither wildly disagrees.
T_TIGHT = 6        # one hash must agree at least this closely
T_CAP = 16         # neither hash may disagree by more than this
T_IDENTICAL = 4    # BOTH hashes within this = same frame -> safe to auto-resolve
T_LOOSE = 14       # looser edge, only trusted with the burst signal below
BURST_WINDOW = 4.0  # seconds; same-camera shots this close are burst candidates
# A pose is often taken again a few seconds later ("one more"). Such a retake is
# the same picture as far as the looser hash threshold goes, but falls outside
# the burst window, and used to be left out of the group its neighbours formed.
# Up to this many seconds it is taken in, provided the same number of people is
# in it (checked in pick.py, where the faces are known).
RETAKE_WINDOW = 12.0
T_VIDEO = 6        # video mid-frame similarity
DUR_TOL = 1.0      # seconds; videos must match duration this closely

RAW_JPEG_POLICY = os.environ.get("PHOTOFOCUS_RAW_JPEG_POLICY", "keep_both")


def _epoch(capture_time: str | None) -> float | None:
    if not capture_time:
        return None
    try:
        return datetime.fromisoformat(capture_time.replace("Z", "")).timestamp()
    except ValueError:
        return None


class _DSU:
    def __init__(self):
        self.p: dict = {}

    def find(self, x):
        self.p.setdefault(x, x)
        while self.p[x] != x:
            self.p[x] = self.p[self.p[x]]
            x = self.p[x]
        return x

    def union(self, a, b):
        ra, rb = self.find(a), self.find(b)
        if ra != rb:
            self.p[ra] = rb


def _load_candidates(conn):
    """Files eligible for near-dup analysis: have a pHash and aren't already an
    exact-dup 'move' (those will be moved anyway — keep each file in one group)."""
    exact_move = {
        r["file_id"]
        for r in conn.execute(
            "SELECT gm.file_id FROM group_members gm JOIN groups g ON g.id=gm.group_id "
            "WHERE g.kind='exact' AND gm.role='move'"
        )
    }
    rows = conn.execute(
        "SELECT f.id, f.rel_path, f.kind, f.size, "
        "       m.width, m.height, m.camera, m.capture_time, m.duration, "
        "       h.phash, h.dhash, h.sharpness "
        "FROM files f JOIN hashes h ON h.file_id=f.id "
        "LEFT JOIN meta m ON m.file_id=f.id "
        "WHERE h.phash IS NOT NULL"
    ).fetchall()

    out = []
    for r in rows:
        if r["id"] in exact_move:
            continue
        out.append({
            "id": r["id"], "rel_path": r["rel_path"], "kind": r["kind"],
            "size": r["size"] or 0,
            "res": (r["width"] or 0) * (r["height"] or 0),
            "camera": r["camera"], "t": _epoch(r["capture_time"]),
            "duration": r["duration"],
            "phash": int(r["phash"], 16), "dhash": int(r["dhash"], 16),
            "sharp": r["sharpness"] or 0.0,
        })
    return out


def _edges_photos(items):
    tree = BKTree()
    for it in items:
        tree.add(it["phash"], it)
    edges = []
    # Search radius must cover the widest pHash an edge can have (T_CAP): an edge
    # may rely on dHash agreement while pHash is as far as T_CAP.
    radius = max(T_CAP, T_LOOSE)
    for a in items:
        for pd, _h, b in tree.find(a["phash"], radius):
            if b["id"] <= a["id"]:
                continue  # each unordered pair once
            dd = hamming(a["dhash"], b["dhash"])
            visual = min(pd, dd) <= T_TIGHT and max(pd, dd) <= T_CAP
            burst = (
                pd <= T_LOOSE and a["camera"] and a["camera"] == b["camera"]
                and a["t"] is not None and b["t"] is not None
                and abs(a["t"] - b["t"]) <= RETAKE_WINDOW
            )
            if visual or burst:
                edges.append((a["id"], b["id"]))
    return edges


def _edges_videos(items):
    tree = BKTree()
    for it in items:
        tree.add(it["phash"], it)
    edges = []
    for a in items:
        for pd, _h, b in tree.find(a["phash"], T_VIDEO):
            if b["id"] <= a["id"]:
                continue
            da, db = a["duration"], b["duration"]
            if da is None or db is None or abs(da - db) <= DUR_TOL:
                edges.append((a["id"], b["id"]))
    return edges


def _components(items, edges):
    dsu = _DSU()
    by_id = {it["id"]: it for it in items}
    for it in items:
        dsu.find(it["id"])
    for a, b in edges:
        dsu.union(a, b)
    comps: dict = {}
    for it in items:
        comps.setdefault(dsu.find(it["id"]), []).append(it)
    return [c for c in comps.values() if len(c) >= 2]


def _cohesions(members):
    """Return (max pairwise pHash distance, max pairwise dHash distance)."""
    pmax = dmax = 0
    for i, a in enumerate(members):
        for b in members[i + 1:]:
            pmax = max(pmax, hamming(a["phash"], b["phash"]))
            dmax = max(dmax, hamming(a["dhash"], b["dhash"]))
    return pmax, dmax


def _best(members):
    """Highest-quality member: resolution, then sharpness, then size, then a
    stable path preference (non-backup, non-copy)."""
    return min(
        members,
        key=lambda m: (-m["res"], -m["sharp"], -m["size"], _keeper_sort_key(m["rel_path"])),
    )


def _emit(conn, kind, reason, role_map, members):
    cur = conn.execute("INSERT INTO groups (kind, reason) VALUES (?, ?)", (kind, reason))
    gid = cur.lastrowid
    for m in members:
        conn.execute(
            "INSERT INTO group_members (group_id, file_id, role, score) VALUES (?, ?, ?, ?)",
            (gid, m["id"], role_map[m["id"]], float(m["res"])),
        )


def _name(m) -> str:
    return m["rel_path"].rsplit("/", 1)[-1]


def _record_copies(conn, members, keeper, what: str) -> None:
    """Why the largest of some copies of one picture (or video) is kept."""
    mp = lambda m: round(m["res"] / 1e6, 1) if m["res"] else None   # noqa: E731
    for m in members:
        if m["id"] == keeper["id"]:
            explain.record(conn, m["id"], "near", f"{what}_keep")
        else:
            explain.record(conn, m["id"], "near", f"{what}_copy", keeper=_name(keeper),
                           mp=mp(m), keeper_mp=mp(keeper))


def _rule_photo_component(conn, members):
    pcoh, dcoh = _cohesions(members)
    # "Same frame" only when BOTH hashes agree tightly — a single noisy hash must
    # not trigger an auto-move. Anything looser is deferred to the AI stage.
    identical = pcoh <= T_IDENTICAL and dcoh <= T_IDENTICAL
    raws = [m for m in members if m["kind"] == "raw"]
    nonraws = [m for m in members if m["kind"] != "raw"]
    ids = [m["id"] for m in members]

    # Hashes this close don't prove it's one picture: consecutive frames of a posed
    # burst can differ only in someone's eyes. Count distinct shots (a RAW and its
    # JPEG share a filename stem) and only auto-resolve what is clearly one shot.
    stems = {m["rel_path"].rsplit("/", 1)[-1].rsplit(".", 1)[0].lower() for m in members}
    times = {m["t"] for m in members if m["t"] is not None}
    sizes = [m["res"] for m in members]
    resized_copies = len(times) <= 1 and len(set(sizes)) == len(sizes)

    # RAW + JPEG twin of the same shot.
    if identical and raws and nonraws and len(stems) == 1:
        policy = RAW_JPEG_POLICY
        if policy == "keep_both":
            roles = {i: "keep_both" for i in ids}
            for i in ids:
                explain.record(conn, i, "near", "raw_jpeg")
            _emit(conn, "raw_jpeg", explain.group_line("raw_jpeg", {}), roles, members)
            return
        if policy in ("keep_raw", "keep_jpeg"):
            prefer = raws if policy == "keep_raw" else nonraws
            if len(prefer) == 1:
                keeper = prefer[0]
                roles = {i: ("keeper" if i == keeper["id"] else "move") for i in ids}
                keep = "RAW" if policy == "keep_raw" else "JPEG"
                for i in ids:
                    explain.record(conn, i, "near", "raw_jpeg_policy", keep=keep)
                _emit(conn, "raw_jpeg", explain.group_line("raw_jpeg_policy", {"keep": keep}), roles, members)
                return
        # multiple masters / fall-through -> let the AI stage decide
        roles = {i: "undecided" for i in ids}
        _emit(conn, "raw_jpeg", explain.group_line("undecided", {}), roles, members)
        return

    # Same frame at different size/quality, all the same rawness -> auto keeper.
    if identical and not raws and resized_copies:
        keeper = _best(members)
        roles = {i: ("keeper" if i == keeper["id"] else "move") for i in ids}
        _record_copies(conn, members, keeper, "resized")
        _emit(conn, "near", explain.group_line("resized", {"keeper": _name(keeper)}), roles, members)
        return

    # Genuine burst or otherwise ambiguous -> defer to the pick (or AI) stage.
    roles = {i: "undecided" for i in ids}
    _emit(conn, "near", explain.group_line("undecided", {}), roles, members)


def _rule_video_component(conn, members):
    keeper = _best(members)
    ids = [m["id"] for m in members]
    roles = {i: ("keeper" if i == keeper["id"] else "move") for i in ids}
    _record_copies(conn, members, keeper, "video")
    _emit(conn, "near", explain.group_line("video", {"keeper": _name(keeper)}), roles, members)


LIVE_MAX_DURATION = 6.0  # seconds; a Live Photo clip is about 3


def _stem_key(rel_path: str) -> tuple[str, str]:
    head, _, name = rel_path.rpartition("/")
    return (head.lower(), name.rsplit(".", 1)[0].lower())


def companion_videos(conn) -> dict[int, int]:
    """Map each Live Photo clip to its still: a short video sharing a folder and
    filename stem with a photo (IMG_1234.HEIC + IMG_1234.MOV). The clip is part
    of the photo, not a video in its own right."""
    stills: dict = {}
    for r in conn.execute("SELECT id, rel_path, kind FROM files WHERE kind IN ('image','raw')"):
        key = _stem_key(r["rel_path"])
        if key not in stills or r["kind"] == "image":
            stills[key] = r["id"]
    out = {}
    for r in conn.execute(
        "SELECT f.id, f.rel_path, m.duration FROM files f "
        "LEFT JOIN meta m ON m.file_id=f.id WHERE f.kind='video'"
    ):
        still = stills.get(_stem_key(r["rel_path"]))
        if still is not None and (r["duration"] is None or r["duration"] <= LIVE_MAX_DURATION):
            out[r["id"]] = still
    return out


def attach_companions(conn) -> int:
    """Make every Live Photo clip follow its still: wherever the still is marked
    'move', mark the clip 'move' in the same group. Returns clips attached."""
    n = 0
    for video_id, still_id in companion_videos(conn).items():
        for g in conn.execute(
            "SELECT group_id FROM group_members WHERE file_id=? AND role='move'", (still_id,)
        ).fetchall():
            cur = conn.execute(
                "INSERT OR IGNORE INTO group_members (group_id, file_id, role, score) "
                "VALUES (?, ?, 'move', NULL)", (g["group_id"], video_id),
            )
            n += cur.rowcount
    conn.commit()
    return n


def rebuild_near(conn) -> dict:
    """Recompute all 'near' / 'raw_jpeg' groups. Returns counts."""
    conn.execute("DELETE FROM groups WHERE kind IN ('near','raw_jpeg')")
    explain.forget(conn, "near")

    items = _load_candidates(conn)
    photos = [it for it in items if it["kind"] in ("image", "raw")]
    # Live Photo clips are judged with their still, never as separate videos:
    # they all last ~3 s and look alike, so they would be grouped wrongly.
    companions = companion_videos(conn)
    videos = [it for it in items if it["kind"] == "video" and it["id"] not in companions]

    for comp in _components(photos, _edges_photos(photos)):
        _rule_photo_component(conn, comp)
    for comp in _components(videos, _edges_videos(videos)):
        _rule_video_component(conn, comp)

    conn.commit()
    attach_companions(conn)

    stats = conn.execute(
        "SELECT g.kind, COUNT(DISTINCT g.id) groups, "
        "       SUM(CASE WHEN gm.role='move' THEN 1 ELSE 0 END) moves, "
        "       SUM(CASE WHEN gm.role='undecided' THEN 1 ELSE 0 END) undecided "
        "FROM groups g JOIN group_members gm ON gm.group_id=g.id "
        "WHERE g.kind IN ('near','raw_jpeg') GROUP BY g.kind"
    ).fetchall()
    result = {r["kind"]: {"groups": r["groups"], "moves": r["moves"] or 0,
                          "undecided": r["undecided"] or 0} for r in stats}
    return result
