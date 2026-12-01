"""Culling beyond duplicates: photos and videos worth a second look even though
nothing else resembles them (blurry, nearly black, blown out, blank, screenshots,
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

from photofocus import explain, imaging, neardup, parallel
from photofocus.db import DB_DIRNAME

_GROUP_SIZE = 60           # members per group, so one problem never fills the page
_BLUR_RATIO = 0.2          # sharpness below this share of the folder's median ...
_BLUR_ABS = 80.0           # ... and below this in absolute terms
_SHORT_VIDEO = 1.5         # seconds
_BLANK_STD = 0.04          # brightness varies less than this across the frame: nothing in it.
                           # (The flattest real photo of a 160-photo shoot measured 0.155.)


def _measure(conn, root: Path, progress=None) -> None:
    """Brightness and colour figures for every photo and video that has none
    yet, from its thumbnail (a video's is a frame from its middle)."""
    rows = conn.execute(
        "SELECT f.id, f.rel_path, f.kind, s.orientation FROM files f "
        "LEFT JOIN looks l ON l.file_id = f.id LEFT JOIN settings s ON s.file_id = f.id "
        "WHERE (l.file_id IS NULL OR l.luma_std IS NULL) AND f.kind IN ('image','raw','video')").fetchall()
    seen = 0

    def work(r):
        """Make the photo's thumbnail (the slow part) and measure it."""
        mean = dark = bright = std = hist = None
        rel = imaging.thumb_rel(root, r["id"], r["rel_path"], r["kind"], r["orientation"])
        if rel is not None:
            try:
                with Image.open(root / DB_DIRNAME / rel) as im:
                    rgb = im.convert("RGB")
                    rgb.thumbnail((128, 128))
                a = np.asarray(rgb.convert("L"), dtype=np.float32) / 255.0
                mean = float(a.mean())
                dark = float((a < 0.04).mean())
                bright = float((a > 0.96).mean())
                std = float(a.std())
                # 4 levels of each of red, green and blue: 64 bins, as shares of 255.
                q = (np.asarray(rgb, dtype=np.uint8) // 64).reshape(-1, 3).astype(np.int32)
                bins = np.bincount(q[:, 0] * 16 + q[:, 1] * 4 + q[:, 2], minlength=64).astype(np.float64)
                hist = np.round(bins / bins.sum() * 255).clip(0, 255).astype(np.uint8).tobytes().hex()
            except Exception:  # noqa: BLE001
                pass
        if std is None:
            std = -1.0   # measured, and it could not be read: do not try again every scan
        return mean, dark, bright, std, hist

    def record(r, figures):
        nonlocal seen
        conn.execute("INSERT OR REPLACE INTO looks (file_id, luma_mean, dark_frac, bright_frac, luma_std, hist) "
                     "VALUES (?,?,?,?,?,?)", (r["id"], *figures))
        seen += 1
        if seen % 100 == 0:
            conn.commit()
        if progress:
            progress(seen, len(rows))

    try:
        parallel.for_each(work, rows, record)
    finally:
        conn.commit()


def _is_screenshot(rel_path: str, ext: str, camera) -> bool:
    name = rel_path.rsplit("/", 1)[-1].lower()
    if "screenshot" in name or "screen shot" in name or "screen_shot" in name:
        return True
    return ext == "png" and not camera


def rebuild(conn, root: Path, progress=None) -> dict:
    """Recompute the 'cull' groups. Returns {problem: number of files}."""
    conn.execute("DELETE FROM groups WHERE kind='cull'")
    explain.forget(conn, "flag")
    _measure(conn, root, progress)

    aside = {r["file_id"] for r in conn.execute(
        "SELECT file_id FROM group_members WHERE role='move'")}
    clips = neardup.companion_videos(conn)
    rows = [r for r in conn.execute(
        "SELECT f.id, f.rel_path, f.kind, f.ext, m.camera, m.duration, h.sharpness, "
        "       l.luma_mean, l.dark_frac, l.bright_frac, l.luma_std "
        "FROM files f LEFT JOIN meta m ON m.file_id=f.id LEFT JOIN hashes h ON h.file_id=f.id "
        "LEFT JOIN looks l ON l.file_id=f.id ORDER BY m.capture_time, f.rel_path")
        if r["id"] not in aside]

    sharp = [r["sharpness"] for r in rows if r["kind"] != "video" and r["sharpness"]]
    median = statistics.median(sharp) if len(sharp) >= 5 else None

    found: dict[str, list[int]] = {}
    facts: dict[int, dict] = {}   # the figures behind each, for explain.py
    for r in rows:
        flat = r["luma_std"] is not None and 0 <= r["luma_std"] < _BLANK_STD
        if r["kind"] == "video":
            if r["id"] in clips:
                continue
            if r["duration"] is not None and r["duration"] < _SHORT_VIDEO:
                found.setdefault("short", []).append(r["id"])
                facts[r["id"]] = {"seconds": r["duration"]}
            elif flat:   # judged by one frame from the middle, so only a suggestion
                found.setdefault("blank", []).append(r["id"])
                facts[r["id"]] = {"std": r["luma_std"]}
            continue
        if _is_screenshot(r["rel_path"], r["ext"], r["camera"]):
            found.setdefault("screenshot", []).append(r["id"])
            name = r["rel_path"].rsplit("/", 1)[-1].lower()
            facts[r["id"]] = {"by": "name" if "screen" in name else "png"}
            continue   # sharpness and brightness mean nothing for a screenshot
        if r["luma_mean"] is not None and (r["luma_mean"] < 0.06 or r["dark_frac"] > 0.9):
            found.setdefault("dark", []).append(r["id"])
            facts[r["id"]] = {"mean": r["luma_mean"], "dark": r["dark_frac"]}
        elif r["bright_frac"] is not None and r["bright_frac"] > 0.6:
            found.setdefault("bright", []).append(r["id"])
            facts[r["id"]] = {"bright": r["bright_frac"]}
        elif flat:
            found.setdefault("blank", []).append(r["id"])
            facts[r["id"]] = {"std": r["luma_std"]}
        elif (median and r["sharpness"] is not None
              and r["sharpness"] < _BLUR_ABS and r["sharpness"] < _BLUR_RATIO * median):
            found.setdefault("blurry", []).append(r["id"])
            facts[r["id"]] = {"sharp": r["sharpness"], "median": median, "ratio": round(r["sharpness"] / median, 3)}

    reasons = {
        "blurry": "Blurry: much less sharp than the rest of this folder",
        "dark": "Nearly black: possibly an accidental shot",
        "bright": "Blown out: most of the picture is pure white",
        "blank": "Blank: almost nothing in the frame (a lens cap, a pocket, a plain surface)",
        "screenshot": "Screenshots and graphics: not taken with a camera",
        "short": "Very short videos: possibly recorded by accident",
    }
    for key, ids in found.items():
        for fid in ids:
            explain.record(conn, fid, "flag", key, **facts.get(fid, {}))
        for i in range(0, len(ids), _GROUP_SIZE):
            gid = conn.execute("INSERT INTO groups (kind, reason) VALUES ('cull', ?)",
                               (reasons[key],)).lastrowid
            conn.executemany(
                "INSERT INTO group_members (group_id, file_id, role, score) VALUES (?,?,'keeper',NULL)",
                [(gid, fid) for fid in ids[i:i + _GROUP_SIZE]])
    conn.commit()
    return {k: len(v) for k, v in found.items()}
