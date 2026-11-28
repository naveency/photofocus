"""Culling beyond duplicates: photos and videos worth a second look even though
nothing else resembles them (blurry, nearly black, blown out, screenshots,
accidental clips).

Nothing is set aside here. Each kind of problem becomes a group of kind 'cull'
whose members are all marked 'keeper'; the app shows them next to the duplicate
groups and the user sets aside the ones they agree with. A hand-made pick is
remembered like any other (see overrides.py)."""

from __future__ import annotations

import statistics
from pathlib import Path

import numpy as np
from PIL import Image

from photofocus import imaging, neardup
from photofocus.db import DB_DIRNAME

_GROUP_SIZE = 60           # members per group, so one problem never fills the page
_BLUR_RATIO = 0.2          # sharpness below this share of the folder's median ...
_BLUR_ABS = 80.0           # ... and below this in absolute terms
_SHORT_VIDEO = 1.5         # seconds


def _measure(conn, root: Path, progress=None) -> None:
    """Brightness figures for every photo that has none yet, from its thumbnail."""
    rows = conn.execute(
        "SELECT f.id, f.rel_path, f.kind, s.orientation FROM files f "
        "LEFT JOIN looks l ON l.file_id = f.id LEFT JOIN settings s ON s.file_id = f.id "
        "WHERE l.file_id IS NULL AND f.kind IN ('image','raw')").fetchall()
    for n, r in enumerate(rows, 1):
        mean = dark = bright = None
        rel = imaging.thumb_rel(root, r["id"], r["rel_path"], r["kind"], r["orientation"])
        if rel is not None:
            try:
                with Image.open(root / DB_DIRNAME / rel) as im:
                    a = np.asarray(im.convert("L"), dtype=np.float32) / 255.0
                mean = float(a.mean())
                dark = float((a < 0.04).mean())
                bright = float((a > 0.96).mean())
            except Exception:  # noqa: BLE001
                pass
        conn.execute("INSERT OR REPLACE INTO looks (file_id, luma_mean, dark_frac, bright_frac) "
                     "VALUES (?,?,?,?)", (r["id"], mean, dark, bright))
        if n % 100 == 0:
            conn.commit()
        if progress:
            progress(n, len(rows))
    conn.commit()


def _is_screenshot(rel_path: str, ext: str, camera) -> bool:
    name = rel_path.rsplit("/", 1)[-1].lower()
    if "screenshot" in name or "screen shot" in name or "screen_shot" in name:
        return True
    return ext == "png" and not camera


def rebuild(conn, root: Path, progress=None) -> dict:
    """Recompute the 'cull' groups. Returns {problem: number of files}."""
    conn.execute("DELETE FROM groups WHERE kind='cull'")
    _measure(conn, root, progress)

    aside = {r["file_id"] for r in conn.execute(
        "SELECT file_id FROM group_members WHERE role='move'")}
    clips = neardup.companion_videos(conn)
    rows = [r for r in conn.execute(
        "SELECT f.id, f.rel_path, f.kind, f.ext, m.camera, m.duration, h.sharpness, "
        "       l.luma_mean, l.dark_frac, l.bright_frac "
        "FROM files f LEFT JOIN meta m ON m.file_id=f.id LEFT JOIN hashes h ON h.file_id=f.id "
        "LEFT JOIN looks l ON l.file_id=f.id ORDER BY m.capture_time, f.rel_path")
        if r["id"] not in aside]

    sharp = [r["sharpness"] for r in rows if r["kind"] != "video" and r["sharpness"]]
    median = statistics.median(sharp) if len(sharp) >= 5 else None

    found: dict[str, list[int]] = {}
    for r in rows:
        if r["kind"] == "video":
            if r["duration"] is not None and r["duration"] < _SHORT_VIDEO and r["id"] not in clips:
                found.setdefault("short", []).append(r["id"])
            continue
        if _is_screenshot(r["rel_path"], r["ext"], r["camera"]):
            found.setdefault("screenshot", []).append(r["id"])
            continue   # sharpness and brightness mean nothing for a screenshot
        if r["luma_mean"] is not None and (r["luma_mean"] < 0.06 or r["dark_frac"] > 0.9):
            found.setdefault("dark", []).append(r["id"])
        elif r["bright_frac"] is not None and r["bright_frac"] > 0.6:
            found.setdefault("bright", []).append(r["id"])
        elif (median and r["sharpness"] is not None
              and r["sharpness"] < _BLUR_ABS and r["sharpness"] < _BLUR_RATIO * median):
            found.setdefault("blurry", []).append(r["id"])

    reasons = {
        "blurry": "Blurry: much less sharp than the rest of this folder",
        "dark": "Nearly black: possibly an accidental shot",
        "bright": "Blown out: most of the picture is pure white",
        "screenshot": "Screenshots and graphics: not taken with a camera",
        "short": "Very short videos: possibly recorded by accident",
    }
    for key, ids in found.items():
        for i in range(0, len(ids), _GROUP_SIZE):
            gid = conn.execute("INSERT INTO groups (kind, reason) VALUES ('cull', ?)",
                               (reasons[key],)).lastrowid
            conn.executemany(
                "INSERT INTO group_members (group_id, file_id, role, score) VALUES (?,?,'keeper',NULL)",
                [(gid, fid) for fid in ids[i:i + _GROUP_SIZE]])
    conn.commit()
    return {k: len(v) for k, v in found.items()}
