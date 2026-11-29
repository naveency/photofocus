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

Because this is a looser kind of likeness, nothing is ever set aside here. Each
run becomes a group of kind 'scene' whose members are all marked to keep; the
app shows it next to the other groups and the user sets aside what they do not
want. How loosely to match is a per-folder choice (`options.scene`)."""

from __future__ import annotations

from datetime import datetime

import numpy as np

from photofocus import db

# level: (overlap with the previous shot, overlap with the first, seconds between shots)
LEVELS = {
    "careful": (0.85, 0.75, 45.0),
    "wide": (0.72, 0.60, 120.0),
}
DEFAULT = "careful"
CHOICES = ("off", *LEVELS)
_MAX = 40   # shots in one group; a longer run is split


def chosen(conn) -> str:
    level = db.get_option(conn, "scene") or DEFAULT
    return level if level in CHOICES else DEFAULT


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


def rebuild(conn) -> dict:
    """Recompute the 'scene' groups. Returns {"groups": n, "files": n}."""
    conn.execute("DELETE FROM groups WHERE kind='scene'")
    level = chosen(conn)
    if level == "off":
        conn.commit()
        return {"groups": 0, "files": 0}
    near, first, window = LEVELS[level]

    aside = {r["file_id"] for r in conn.execute("SELECT file_id FROM group_members WHERE role='move'")}
    # Shots the stricter stages already put together need no second group.
    together: dict[int, set[int]] = {}
    for r in conn.execute("SELECT gm.file_id, gm.group_id FROM group_members gm JOIN groups g ON g.id=gm.group_id "
                          "WHERE g.kind IN ('near','raw_jpeg','exact')"):
        together.setdefault(r["file_id"], set()).add(r["group_id"])

    shots = []
    for r in conn.execute(
            "SELECT f.id, m.camera, m.capture_time, l.hist FROM files f "
            "JOIN meta m ON m.file_id=f.id JOIN looks l ON l.file_id=f.id "
            "WHERE f.kind IN ('image','raw') ORDER BY f.rel_path"):
        t, h = _epoch(r["capture_time"]), _hist(r["hist"])
        if r["id"] in aside or t is None or h is None or not r["camera"]:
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

    groups = files = 0
    for run in runs:
        if len(run) < 2:
            continue
        shared = set.intersection(*(together.get(s["id"], set()) for s in run))
        if shared:
            continue   # all of them are one near-duplicate group already
        reason = (f"Same scene: {len(run)} shots taken within {_span(run[-1]['t'] - run[0]['t'])} "
                  "that look alike. Nothing is set aside for you.")
        gid = conn.execute("INSERT INTO groups (kind, reason) VALUES ('scene', ?)", (reason,)).lastrowid
        conn.executemany(
            "INSERT INTO group_members (group_id, file_id, role, score) VALUES (?,?,'keeper',NULL)",
            [(gid, s["id"]) for s in run])
        groups += 1
        files += len(run)
    conn.commit()
    return {"groups": groups, "files": files}
