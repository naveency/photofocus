"""Stage 5 (local) — choose the best shot in every group the deterministic
ranking left 'undecided' (bursts and retakes of the same scene).

Ranking, in order:
  0. not a frame much darker than the others (a flash that did not fire)
  1. fewest faces with closed eyes (a face missing from a frame, or one whose eyes
     couldn't be read, counts as a smaller penalty)
  2. sharpest faces (whole-image sharpness when the group has no faces)
  3. resolution

A RAW and its camera JPEG are one *shot*: they are judged once and kept or moved
together (subject to PHOTOFOCUS_RAW_JPEG_POLICY).

Near-duplicate grouping chains similar photos together (A~B, B~C => one group),
which can string a long sequence of different moments into one group. Before
picking, each group is therefore split so every shot in a sub-group resembles
that sub-group's first shot; only then is one keeper chosen per sub-group."""

from __future__ import annotations

import json
from pathlib import PurePosixPath

from photofocus import imaging, neardup, parallel
from photofocus.bktree import hamming
from photofocus.faces import ANALYSIS_EDGE, ScorerPool
from photofocus.grouping import _keeper_sort_key

# Photos whose faces are read at once. The face models spread one photo's work
# over several cores themselves, so more readers gain little (193 photos on 20
# cores: 63 s with one, 26 s with 3, 17 s with 6, 14 s with 12 or 19), and each
# reader holds its own copy of the models in memory.
FACES_AT_ONCE = 8

_MISSING_FACE_PENALTY = 0.5
_UNKNOWN_EYES_PENALTY = 0.25
# A frame much darker than the brightest of its group (the flash did not fire)
# is passed over even when more faces were found in it: under this share of the
# brightest frame's average brightness it counts as dark.
_DARK_SHARE = 0.7
_DARK_PENALTY = 3.0


def _shot_key(rel_path: str) -> tuple[str, str]:
    p = PurePosixPath(rel_path)
    return (str(p.parent).lower(), p.stem.lower())


def _load_group(conn, gid: int) -> list[dict]:
    return load_files(conn, [r["file_id"] for r in conn.execute(
        "SELECT file_id FROM group_members WHERE group_id = ?", (gid,))])


def load_files(conn, ids: list[int]) -> list[dict]:
    """The photos among these files, with what is needed to judge them."""
    rows = [r for fid in ids for r in conn.execute(
        "SELECT f.id, f.rel_path, f.kind, f.size, m.width, m.height, m.capture_time, "
        "       h.phash, h.dhash, h.sharpness, s.orientation "
        "FROM files f "
        "LEFT JOIN meta m ON m.file_id = f.id LEFT JOIN hashes h ON h.file_id = f.id "
        "LEFT JOIN settings s ON s.file_id = f.id "
        "WHERE f.id = ? AND f.kind IN ('image','raw')", (fid,))]
    return [{
        "id": r["id"], "rel_path": r["rel_path"], "kind": r["kind"], "size": r["size"] or 0,
        "res": (r["width"] or 0) * (r["height"] or 0),
        "t": neardup._epoch(r["capture_time"]),
        "phash": int(r["phash"], 16) if r["phash"] else None,
        "dhash": int(r["dhash"], 16) if r["dhash"] else None,
        "sharp": r["sharpness"] or 0.0, "orientation": r["orientation"],
    } for r in rows]


def _shots(members: list[dict]) -> list[dict]:
    by_key: dict = {}
    for m in members:
        by_key.setdefault(_shot_key(m["rel_path"]), []).append(m)
    shots = []
    for files in by_key.values():
        # Judge the shot by its camera JPEG when there is one (full resolution,
        # already upright), otherwise by the RAW's embedded preview.
        rep = min(files, key=lambda m: (m["kind"] == "raw", m["rel_path"]))
        shots.append({
            "files": files, "rep": rep, "t": rep["t"],
            "phash": rep["phash"], "dhash": rep["dhash"],
            "res": max(m["res"] for m in files), "sharp": rep["sharp"],
        })
    shots.sort(key=lambda s: (s["t"] is None, s["t"] or 0, s["rep"]["rel_path"]))
    return shots


def same_people(a: int, b: int) -> bool:
    """Whether two face counts can be the same people. Up to seven faces the
    counts must agree: a photo of two people and one of three are different
    pictures. In a crowd the detector's count wavers from frame to frame (46,
    50, 48 for one hall of people), so there one in eight is allowed."""
    return abs(a - b) <= max(a, b) // 8


def _resembles(anchor: dict, shot: dict) -> bool:
    if anchor["phash"] is None or shot["phash"] is None:
        return False
    pd = hamming(anchor["phash"], shot["phash"])
    dd = hamming(anchor["dhash"], shot["dhash"])
    if min(pd, dd) <= neardup.T_TIGHT and max(pd, dd) <= neardup.T_CAP:
        return True   # the same picture, whatever the faces found in it
    if anchor["t"] is None or shot["t"] is None or pd > neardup.T_LOOSE:
        return False
    gap = abs(anchor["t"] - shot["t"])
    if gap <= neardup.BURST_WINDOW:
        return True   # one burst: a face turned away is a worse frame, not another picture
    # A retake some seconds later, alike only loosely: the same picture if the
    # same people are in it. Someone joining or leaving makes it a different one.
    return (gap <= neardup.RETAKE_WINDOW and "q" in anchor and "q" in shot
            and same_people(anchor["q"]["faces"], shot["q"]["faces"]))


def _split(shots: list[dict]) -> list[list[dict]]:
    """Shots in time order, put with the first cluster they belong to: one whose
    first shot they resemble, or whose latest shot they resemble and follow
    within the retake window. The second rule keeps a pose together when its
    frames are each like the one before but the last is no longer like the
    first enough (a dark frame after a bright one, a slow change of framing);
    the time limit keeps a long sequence from chaining into one group."""
    clusters: list[list[dict]] = []
    for s in shots:
        for c in clusters:
            last = c[-1]
            follows = (last["t"] is not None and s["t"] is not None
                       and abs(s["t"] - last["t"]) <= neardup.RETAKE_WINDOW)
            if _resembles(c[0], s) or (follows and _resembles(last, s)):
                c.append(s)
                break
        else:
            clusters.append([s])
    return clusters


def _luma(root, m: dict) -> float | None:
    """Average brightness (0-255) of a shot, from a small copy of it."""
    import numpy as np

    img = imaging.load_upright(root, m["id"], m["rel_path"], m["kind"], m["orientation"], 64)
    return float(np.asarray(img.convert("L"), dtype=np.float32).mean()) if img is not None else None


NO_FACES = {"faces": 0, "eyes_closed": 0, "eyes_unknown": 0, "face_sharp": None}


def quality(conn, file_id: int) -> dict | None:
    """What was found in a photo when its faces were read, or None if they
    have not been."""
    row = conn.execute("SELECT * FROM quality WHERE file_id=?", (file_id,)).fetchone()
    if row is None:
        return None
    return {"faces": row["faces"] or 0, "eyes_closed": row["eyes_closed"] or 0,
            "eyes_unknown": row["eyes_unknown"] or 0, "face_sharp": row["face_sharp"]}


def read_faces(conn, root, members: list[dict], progress=None, luma: bool = False) -> dict:
    """Read the faces of these photos, several photos at once, and keep what
    was found in `quality`. A photo read on an earlier scan is not read again.
    With `luma`, each photo's average brightness is measured on the way and
    returned by file id."""
    members = list({m["id"]: m for m in members}.values())
    have = {r["file_id"] for r in conn.execute("SELECT file_id FROM quality")}
    pool = ScorerPool()
    lumas: dict = {}
    seen = 0

    def work(m):
        q = None
        if m["id"] not in have:
            img = imaging.load_upright(root, m["id"], m["rel_path"], m["kind"], m["orientation"],
                                       ANALYSIS_EDGE)
            q = pool.score(img) if img is not None else {**NO_FACES, "detail": []}
        return q, (_luma(root, m) if luma else None)

    def record(m, found):
        nonlocal seen
        q, lumas[m["id"]] = found
        if q is not None:
            conn.execute(
                "INSERT OR REPLACE INTO quality (file_id, faces, eyes_closed, eyes_unknown, "
                "face_sharp, detail) VALUES (?,?,?,?,?,?)",
                (m["id"], q["faces"], q["eyes_closed"], q["eyes_unknown"], q["face_sharp"],
                 json.dumps(q["detail"])),
            )
        seen += 1
        if seen % 50 == 0:
            conn.commit()
        if progress:
            progress(seen, len(members))

    try:
        parallel.for_each(work, members, record, limit=FACES_AT_ONCE)
    finally:
        pool.close()
        conn.commit()   # stopped half way, what was read is kept
    return lumas


def _choose(cluster: list[dict]) -> tuple[dict, dict]:
    """Return (winning shot, the figures behind the choice). The figures are
    what explain.py words: for the winner, how its eyes and faces were and what
    it won on; for every other shot (under "others", in time order), the first
    thing in the ranking it lost on."""
    max_faces = max(s["q"]["faces"] for s in cluster)
    brightest = max((s.get("luma") or 0.0) for s in cluster)

    def dark(s):
        return s.get("luma") is not None and s["luma"] < _DARK_SHARE * brightest

    def penalty(s):
        q = s["q"]
        return (q["eyes_closed"] + _MISSING_FACE_PENALTY * (max_faces - q["faces"])
                + _UNKNOWN_EYES_PENALTY * q["eyes_unknown"] + _DARK_PENALTY * dark(s))

    def sharpness(s):
        return (s["q"]["face_sharp"] or 0.0) if max_faces else s["sharp"]

    def key(s):
        return (penalty(s), -sharpness(s), -s["res"], _keeper_sort_key(s["rep"]["rel_path"]))

    ranked = sorted(cluster, key=key)
    best = ranked[0]
    q = best["q"]

    def lost_on(s) -> dict:
        sq = s["q"]
        if dark(s) and not dark(best):
            return {"lost_on": "darker", "luma_ratio": round((s["luma"] or 0) / brightest, 2) if brightest else None}
        if penalty(s) > penalty(best) + 1e-9:
            if sq["eyes_closed"] > q["eyes_closed"]:
                return {"lost_on": "blinked", "closed": sq["eyes_closed"] - q["eyes_closed"],
                        "best_closed": q["eyes_closed"], "faces": sq["faces"]}
            if sq["faces"] < q["faces"]:
                return {"lost_on": "fewer_faces", "faces": sq["faces"], "best_faces": q["faces"]}
            if sq["eyes_unknown"] > q["eyes_unknown"]:
                return {"lost_on": "eyes_unclear", "unknown": sq["eyes_unknown"]}
            return {"lost_on": "worse_faces"}
        if sharpness(s) < sharpness(best):
            b = sharpness(best)
            return {"lost_on": "less_sharp", "sharp_ratio": round(sharpness(s) / b, 2) if b else None,
                    "by_faces": bool(max_faces)}
        if s["res"] < best["res"]:
            return {"lost_on": "smaller"}
        return {"lost_on": "tie"}

    others = [{"id": s["rep"]["id"], "name": PurePosixPath(s["rep"]["rel_path"]).stem, **lost_on(s)}
              for s in cluster if s is not best]
    rivals = [s for s in ranked[1:] if abs(penalty(s) - penalty(best)) < 1e-9]
    times = [s["t"] for s in cluster if s["t"] is not None]
    facts = {
        "winner": PurePosixPath(best["rep"]["rel_path"]).stem, "shots": len(cluster),
        "span": (max(times) - min(times)) if len(times) >= 2 else None,
        "faces": q["faces"] if max_faces else 0, "closed": q["eyes_closed"], "unknown": q["eyes_unknown"],
        "by": "nofaces" if not max_faces else ("sharp" if rivals else "eyes"),
        "others": others,
    }
    return best, facts


def _record(conn, topic: str, cluster: list[dict], best: dict, facts: dict, **extra) -> None:
    """Keep why each shot of a cluster was kept or not (explain.py)."""
    from photofocus import explain

    lost = {o["id"]: o for o in facts["others"]}
    group = {k: facts[k] for k in ("winner", "shots", "span")} | extra   # what a set-aside shot is told
    for s in cluster:
        for m in s["files"]:
            if s is best:
                explain.record(conn, m["id"], topic, "best", **facts, **extra)
            else:
                mine = {k: v for k, v in lost[s["rep"]["id"]].items() if k not in ("id", "name")}
                explain.record(conn, m["id"], topic, "lost", **group, **mine)


def _winner_roles(shot: dict) -> dict[int, str]:
    files = shot["files"]
    raws = [m for m in files if m["kind"] == "raw"]
    others = [m for m in files if m["kind"] != "raw"]
    policy = neardup.RAW_JPEG_POLICY
    if raws and others and policy in ("keep_raw", "keep_jpeg"):
        keep = raws if policy == "keep_raw" else others
        keep_ids = {m["id"] for m in keep}
        return {m["id"]: ("keeper" if m["id"] in keep_ids else "move") for m in files}
    return {m["id"]: "keeper" for m in files}


def _emit(conn, kind: str, reason: str, roles: dict[int, str], scores: dict[int, float]):
    gid = conn.execute("INSERT INTO groups (kind, reason) VALUES (?, ?)", (kind, reason)).lastrowid
    for fid, role in roles.items():
        conn.execute(
            "INSERT INTO group_members (group_id, file_id, role, score) VALUES (?,?,?,?)",
            (gid, fid, role, scores.get(fid)),
        )


def run(conn, root, progress=None) -> dict:
    """Resolve every group that still has 'undecided' members. Returns counts."""
    gids = [r["group_id"] for r in conn.execute(
        "SELECT DISTINCT group_id FROM group_members WHERE role='undecided' ORDER BY group_id")]
    stats = {"groups_in": len(gids), "groups_out": 0, "kept": 0, "moves": 0,
             "split_off": 0, "shots_scored": 0}
    if not gids:
        return stats

    # Reading the faces is what takes the time, so every group's shots are read
    # first, several at once; choosing within the groups is then quick.
    groups = [(gid, _shots(_load_group(conn, gid))) for gid in gids]
    judged = [s for _, shots in groups if len(shots) > 1 for s in shots]
    lumas = read_faces(conn, root, [s["rep"] for s in judged], progress, luma=True)
    for s in judged:   # who is in each shot decides what counts as a retake
        s["q"] = quality(conn, s["rep"]["id"])
        s["luma"] = lumas[s["rep"]["id"]]
        stats["shots_scored"] += 1
    for gid, shots in groups:
        clusters = _split(shots)
        conn.execute("DELETE FROM groups WHERE id=?", (gid,))
        for cluster in clusters:
            if len(cluster) == 1:
                files = cluster[0]["files"]
                if len(files) > 1:  # a lone RAW+JPEG pair
                    roles = _winner_roles(cluster[0])
                    both = all(r == "keeper" for r in roles.values())
                    if both:
                        roles = {fid: "keep_both" for fid in roles}
                    from photofocus import explain
                    code = "raw_jpeg" if both else "raw_jpeg_policy"
                    for fid in roles:
                        explain.record(conn, fid, "near", code, keep="RAW" if neardup.RAW_JPEG_POLICY == "keep_raw" else "JPEG")
                    _emit(conn, "raw_jpeg", explain.group_line(code, {}), roles, {})
                else:
                    stats["split_off"] += 1
                continue
            best, facts = _choose(cluster)
            from photofocus import explain
            reason = explain.group_line("near", facts)
            _record(conn, "near", cluster, best, facts)
            roles: dict[int, str] = {}
            scores: dict[int, float] = {}
            for s in cluster:
                if s is best:
                    roles.update(_winner_roles(s))
                else:
                    roles.update({m["id"]: "move" for m in s["files"]})
                for m in s["files"]:
                    scores[m["id"]] = s["q"]["face_sharp"] or s["sharp"]
            _emit(conn, "near", reason, roles, scores)
            stats["groups_out"] += 1
            stats["kept"] += sum(1 for r in roles.values() if r == "keeper")
            stats["moves"] += sum(1 for r in roles.values() if r == "move")
        conn.commit()
    stats["live_clips"] = neardup.attach_companions(conn)
    return stats
