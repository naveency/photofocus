"""Same-scene groups: looser matching than the near-duplicate stage.

The near-duplicate stage finds the same frame twice and bursts. It does not find
a run of shots of one subject taken a few seconds apart from slightly different
positions (a car from five angles, a group asked to pose again): their picture
hashes differ as much as those of unrelated photos. What such a run does share
is the camera, the moment and the colours, so that is what is matched here:

  same camera, each shot within `window` seconds of the one before, and a
  colour histogram that overlaps the previous shot's and the first shot's.

Comparing with the first shot as well keeps a group from drifting, one small
step at a time, into a different scene.

Colours cannot tell who is in the picture: in front of one backdrop, a couple
and the same couple joined by a third person look alike. Those are two
pictures, not two tries at one, so a run is split where the number of faces
changes (pick.same_people).

A photo is shown in one group only: one that is already in a group of
duplicates takes no part here.

Each run becomes a group of kind 'scene'. The best shot of the run is chosen
the way the near-duplicate stage chooses (eyes open, then sharpness; pick.py)
and marked with score 1. What happens to the others is a per-folder choice
(`options.scene_pick`), because this is a looser kind of likeness and a run may
be five poses that are all wanted:

  all   (default) every shot is kept; the app shows which one is suggested and
        offers to set the others aside
  best  the scan keeps the suggested shot and sets the others aside

How loosely to match is a per-folder choice too (`options.scene`)."""

from __future__ import annotations

from datetime import datetime

import numpy as np

from photofocus import db, pick

# level: (overlap with the previous shot, overlap with the first, seconds between shots)
LEVELS = {
    "careful": (0.85, 0.75, 45.0),
    "wide": (0.72, 0.60, 120.0),
}
DEFAULT = "careful"
CHOICES = ("off", *LEVELS)
PICKS = ("all", "best")
_MAX = 40   # shots in one group; a longer run is split


def chosen(conn) -> str:
    level = db.get_option(conn, "scene") or DEFAULT
    return level if level in CHOICES else DEFAULT


def chosen_pick(conn) -> str:
    how = db.get_option(conn, "scene_pick") or PICKS[0]
    return how if how in PICKS else PICKS[0]


_NO_FACES = {"faces": 0, "eyes_closed": 0, "eyes_unknown": 0, "face_sharp": None}


def _epoch(capture_time) -> float | None:
    if not capture_time:
        return None
    try:
        return datetime.fromisoformat(str(capture_time).replace("Z", "")).timestamp()
    except ValueError:
        return None


def _hist(text) -> np.ndarray | None:
    if not text:
        return None
    try:
        a = np.frombuffer(bytes.fromhex(text), dtype=np.uint8).astype(np.float32)
    except ValueError:
        return None
    total = a.sum()
    return a / total if total > 0 and a.size == 64 else None


def _overlap(a: np.ndarray, b: np.ndarray) -> float:
    return float(np.minimum(a, b).sum())


def _span(seconds: float) -> str:
    if seconds < 90:
        return f"{max(1, round(seconds))} seconds"
    return f"{round(seconds / 60)} minutes"


def _by_people(shots: list[dict]) -> list[list[dict]]:
    """The shots of a run, in order, split where the people in them change."""
    parts: list[list[dict]] = []
    for s in shots:
        if parts and pick.same_people(parts[-1][0]["q"]["faces"], s["q"]["faces"]):
            parts[-1].append(s)
        else:
            parts.append([s])
    return parts


def rebuild(conn, root=None, progress=None) -> dict:
    """Recompute the 'scene' groups. Returns {"groups": n, "files": n, "moves": n}.

    With `root` the faces of shots not looked at before are read, which is what
    takes the time; without it a shot nobody has looked at is judged by its
    sharpness alone."""
    conn.execute("DELETE FROM groups WHERE kind='scene'")
    level = chosen(conn)
    if level == "off":
        conn.commit()
        return {"groups": 0, "files": 0, "moves": 0}
    set_aside = chosen_pick(conn) == "best"
    near, first, window = LEVELS[level]

    aside = {r["file_id"] for r in conn.execute("SELECT file_id FROM group_members WHERE role='move'")}
    # A photo is shown in one group only. One that a stricter stage has already
    # put in a group of duplicates (kept there or set aside) takes no part here:
    # seeing it again under "same scene" reads as a contradiction.
    grouped = {r["file_id"] for r in conn.execute(
        "SELECT gm.file_id FROM group_members gm JOIN groups g ON g.id=gm.group_id "
        "WHERE g.kind IN ('near','exact')")}
    # A RAW and its camera JPEG are one shot, not a group of duplicates.
    together: dict[int, set[int]] = {}
    for r in conn.execute("SELECT gm.file_id, gm.group_id FROM group_members gm JOIN groups g ON g.id=gm.group_id "
                          "WHERE g.kind='raw_jpeg'"):
        together.setdefault(r["file_id"], set()).add(r["group_id"])

    shots = []
    for r in conn.execute(
            "SELECT f.id, m.camera, m.capture_time, l.hist FROM files f "
            "JOIN meta m ON m.file_id=f.id JOIN looks l ON l.file_id=f.id "
            "WHERE f.kind IN ('image','raw') ORDER BY f.rel_path"):
        t, h = _epoch(r["capture_time"]), _hist(r["hist"])
        if r["id"] in aside or r["id"] in grouped or t is None or h is None or not r["camera"]:
            continue
        shots.append({"id": r["id"], "camera": r["camera"], "t": t, "hist": h})
    shots.sort(key=lambda s: (s["camera"], s["t"], s["id"]))

    runs, cur = [], []
    for s in shots:
        if (cur and s["camera"] == cur[-1]["camera"] and s["t"] - cur[-1]["t"] <= window
                and len(cur) < _MAX
                and _overlap(s["hist"], cur[-1]["hist"]) >= near
                and _overlap(s["hist"], cur[0]["hist"]) >= first):
            cur.append(s)
            continue
        runs.append(cur)
        cur = [s]
    runs.append(cur)

    # A RAW and its camera JPEG are one shot: judged once, kept or set aside together.
    found = []
    for run in runs:
        if len(run) < 2:
            continue
        shared = set.intersection(*(together.get(s["id"], set()) for s in run))
        if shared:
            continue   # one shot: a RAW and its JPEG
        shots = pick._shots(pick.load_files(conn, [s["id"] for s in run]))
        if len(shots) >= 2:
            found.append((run, shots))

    total, seen, scorer = sum(len(shots) for _, shots in found), 0, None
    groups = files = moves = 0
    try:
        for run, shots in found:
            for s in shots:
                row = conn.execute("SELECT * FROM quality WHERE file_id=?", (s["rep"]["id"],)).fetchone()
                if row is None and root is None:
                    s["q"] = _NO_FACES
                else:
                    if row is None and scorer is None:
                        from photofocus.faces import FaceScorer

                        scorer = FaceScorer()
                    s["q"] = pick._quality(conn, root, scorer, s["rep"])
                seen += 1
                if progress:
                    progress(seen, total)
            for shots in _by_people(shots):
                if len(shots) < 2:
                    continue
                if set.intersection(*(together.get(m["id"], set()) for s in shots for m in s["files"])):
                    continue   # one shot: a RAW and its JPEG
                best, why = pick._choose(shots)
                why = why.split(": ", 1)[1]   # "IMG_1 (eyes open on 3 of 3 faces)"
                span = _span((shots[-1]["t"] or 0) - (shots[0]["t"] or 0))
                reason = (f"Same scene: {len(shots)} shots taken within {span} that look alike. "
                          + (f"Kept the best, {why}; the others are set aside." if set_aside
                             else f"Suggested best: {why}. Nothing is set aside for you."))
                gid = conn.execute("INSERT INTO groups (kind, reason) VALUES ('scene', ?)", (reason,)).lastrowid
                for s in shots:
                    role = "move" if set_aside and s is not best else "keeper"
                    for m in s["files"]:
                        conn.execute("INSERT INTO group_members (group_id, file_id, role, score) VALUES (?,?,?,?)",
                                     (gid, m["id"], role, 1.0 if s is best else 0.0))
                        files += 1
                        moves += role == "move"
                groups += 1
            conn.commit()
    finally:
        if scorer is not None:
            scorer.close()
    conn.commit()
    return {"groups": groups, "files": files, "moves": moves}
