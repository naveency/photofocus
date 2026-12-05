"""`fix` stage — write a colour-corrected copy of every photo being kept into
<root>/_fixed/, mirroring the folder layout. Originals are never modified.

A RAW's picture is by default the full-size JPEG the camera stored inside it,
corrected like any JPEG (see RAW_SOURCE). When it is developed from the sensor
data instead, a wrong in-camera white balance costs nothing: the tool picks its
own. JPEGs have the camera's white balance baked in and can only be nudged, so
their correction is clamped.

How the white balance is chosen
  * The light colour is estimated per photo by combining two classic methods:
    "grey pixels" (find surfaces that look neutral apart from the light falling
    on them) and "shades of grey" (a robust average of the scene).
  * If the camera was on auto white balance its choice is treated as roughly
    right and only partly corrected (`strength`, default 0.6). If it was on a
    preset or a manual temperature, the setting is ignored: what the camera's
    automatic white balance measured is used where the file has it, else the
    estimate, kept to the light the camera's presets cover (`_by_camera`).
  * Photos taken close together in time are one scene and share most of their
    correction, so a burst doesn't come out a different colour in each frame.

When a shot exists as both RAW and JPEG, only the RAW is developed.

_fixed/ is meant to be uploaded as it is: a photo whose colour changed is named
with a `_wb` suffix, a photo that needed nothing is copied under its own name,
and kept videos are copied too. Live Photo clips are left out."""

from __future__ import annotations

import io
import json
import math
import os
import re
import shutil
import threading
import time
from pathlib import Path, PurePosixPath

import numpy as np
from PIL import Image

from photofocus import adjust
from photofocus import hdr
from photofocus import imaging  # noqa: F401 - importing it registers the HEIC opener
from photofocus import neardup
from photofocus import parallel
from photofocus import rawengine
from photofocus import runtime
from photofocus.db import DB_DIRNAME
from photofocus.media import FIXED_DIRNAME
from photofocus.settings import is_auto_wb

SCENE_GAP = 90.0          # seconds between shots before a new scene starts
SCENE_WEIGHT = 0.75       # share of the correction taken from the scene median
AWB_STRENGTH = 0.6        # how far to correct when the camera was on auto WB
_JPEG_MAX_LOG = math.log(1.8)   # largest per-channel gain applied to a JPEG
_RAW_MAX_LOG = math.log(3.0)    # largest departure from the baseline for a RAW
_NEGLIGIBLE = 0.02        # log-gain below which a JPEG is copied unchanged
_JPEG_QUALITY = 93
_TIFF_COMPRESSION = 8     # "deflate": lossless, and read by every editor


# --- colour maths -----------------------------------------------------------

def _srgb_to_linear(u: np.ndarray) -> np.ndarray:
    u = u.astype(np.float32)
    return np.where(u <= 0.04045, u / 12.92, ((u + 0.055) / 1.055) ** 2.4)


def _linear_to_srgb(v: np.ndarray) -> np.ndarray:
    v = np.clip(v, 0.0, 1.0)
    return np.where(v <= 0.0031308, v * 12.92, 1.055 * np.power(v, 1 / 2.4) - 0.055)


def estimate_log_gains(lin: np.ndarray) -> tuple[float, float] | None:
    """Estimate the (red, blue) gains, as natural logs relative to green, that
    would neutralise the light in a linear-RGB image. None if it can't be judged
    (nearly black, blown out, or monochrome)."""
    import cv2

    h, w = lin.shape[:2]
    s = 384 / max(h, w)
    small = cv2.resize(lin.astype(np.float32), (max(8, round(w * s)), max(8, round(h * s))),
                       interpolation=cv2.INTER_AREA)
    peak = float(np.percentile(small, 99.5))
    if peak <= 1e-4:
        return None
    small = small / peak
    valid = (small.max(axis=2) < 0.95) & (small.sum(axis=2) > 0.06)
    if valid.sum() < 500:
        return None
    x = np.clip(small, 1e-4, None)

    # Shades of grey (Minkowski p=6): robust scene average, biased to bright areas.
    px = x[valid]
    sog = np.power(np.mean(np.power(px, 6.0), axis=0), 1 / 6.0)

    # Grey pixels: where brightness changes but colour ratios do not, the surface
    # is neutral and its colour is the colour of the light.
    lum = x.mean(axis=2)
    log_lum = np.log(lum)

    def contrast(c):
        return cv2.Laplacian(cv2.GaussianBlur(c, (5, 5), 0), cv2.CV_32F, ksize=3)

    d_lum = np.abs(contrast(log_lum))
    d_chroma = np.sqrt(contrast(np.log(x[..., 0]) - log_lum) ** 2
                       + contrast(np.log(x[..., 2]) - log_lum) ** 2)
    textured = valid & (d_lum > 1e-3)
    est = sog
    if textured.sum() >= 500:
        gi = cv2.blur(d_chroma / (d_lum + 1e-3), (7, 7))
        gi[~textured] = np.inf
        n = max(50, int(textured.sum() * 0.01))
        idx = np.argpartition(gi.ravel(), n)[:n]
        grey = x.reshape(-1, 3)[idx].mean(axis=0)
        est = np.exp((np.log(sog) + np.log(grey)) / 2)  # geometric mean of the two

    r, g, b = (float(v) for v in est)
    if min(r, g, b) <= 0:
        return None
    return (math.log(g / r), math.log(g / b))


def _is_monochrome(lin_small: np.ndarray) -> bool:
    return float(np.abs(lin_small - lin_small.mean(axis=2, keepdims=True)).max()) < 0.01


# --- candidates and scenes --------------------------------------------------

def _candidates(conn) -> list[dict]:
    """One entry per shot being kept: the RAW if the shot has one, else the image."""
    moved = {r["file_id"] for r in conn.execute(
        "SELECT file_id FROM group_members WHERE role='move'")}
    rows = conn.execute(
        "SELECT f.id, f.rel_path, f.kind, f.ext, m.capture_time, m.camera, "
        "       s.wb_mode, s.color_temp, s.exposure_comp, s.orientation, s.iso, l.bright_frac "
        "FROM files f LEFT JOIN meta m ON m.file_id=f.id "
        "LEFT JOIN settings s ON s.file_id=f.id LEFT JOIN looks l ON l.file_id=f.id "
        "WHERE f.kind IN ('image','raw')"
    ).fetchall()
    shots: dict = {}
    for r in rows:
        if r["id"] in moved:
            continue
        p = PurePosixPath(r["rel_path"])
        key = (str(p.parent).lower(), p.stem.lower())
        cur = shots.get(key)
        if cur is None or (r["kind"] == "raw" and cur["kind"] != "raw"):
            shots[key] = dict(r) | {"t": neardup._epoch(r["capture_time"])}
    return sorted(shots.values(), key=lambda c: (c["t"] is None, c["t"] or 0, c["rel_path"]))


# Where a RAW's pixels come from: "camera" uses the full-size JPEG the camera
# stores inside every RAW (its own colour, noise reduction and lens correction),
# "engine" converts the sensor data with RawTherapee (see rawengine; falls back
# to "camera" when it is not installed), "auto" uses the camera's JPEG unless
# the photo is being corrected so far that the sensor data is worth the wait
# (see _worth_engine), "develop" converts it with the built-in plain converter.
# With "camera" and "auto", a RAW with no full-size JPEG inside is developed.
# One photo can be given a source of its own (the `sources` table).
RAW_SOURCE = os.environ.get("PHOTOFOCUS_RAW_SOURCE", "camera")
_EMBED_TAGS = ("JpgFromRaw", "PreviewImage")
_EMBED_MIN_BYTES = 1_000_000   # smaller than this is a screen preview, not full size
_EMBEDDED: dict = {}           # (path, mtime) -> tag holding the full-size JPEG, or None


RAW_SOURCES = ("camera", "auto", "engine", "develop")
OWN_SOURCES = ("camera", "engine")   # what a single photo can be set to

# With "auto", the corrections from which a RAW is converted from its sensor
# data. A JPEG has 256 levels and its highlights are already cut off: half a
# stop of exposure or a fifth of white balance is where stretching it starts
# to show, and darkening brings back nothing that was clipped.
_ENGINE_EV = 0.5              # stops of exposure, either way
_ENGINE_WB = math.log(1.2)    # red or blue changed by a fifth
_ENGINE_DARKEN = 0.25         # stops of darkening, when highlights are blown ...
_ENGINE_BLOWN = 0.01          # ... in at least this share of the picture
_ENGINE_HL = -0.3             # Highlights pulled down this far, when highlights are blown


# How a copy converted by RawTherapee is marked in `fixes.adj`: a copy made with
# an earlier profile (see rawengine.PROFILE) counts as out of date.
_ENGINE_TAG = "engine" if rawengine.PROFILE == 1 else f"engine{rawengine.PROFILE}"


def own_sources(conn) -> dict[int, str]:
    """The photos given a RAW source of their own, whatever the folder's is."""
    return {r["file_id"]: r["source"] for r in conn.execute("SELECT file_id, source FROM sources")
            if r["source"] in OWN_SOURCES}


def set_source(conn, file_ids: list[int], source: str | None) -> None:
    """Give photos a RAW source of their own, or (None) the folder's again."""
    if source is not None and source not in OWN_SOURCES:
        raise ValueError("unknown RAW source")
    for fid in file_ids:
        if source is None:
            conn.execute("DELETE FROM sources WHERE file_id=?", (fid,))
        else:
            conn.execute("INSERT OR REPLACE INTO sources (file_id, source) VALUES (?,?)", (fid, source))
    conn.commit()


def _mode(it: dict, source: str, own: dict[int, str], engine_ok: bool) -> str:
    """The source in force for one RAW: its own if it has one, else the folder's;
    the camera's JPEG where RawTherapee is asked for but is not installed."""
    mode = own.get(it["id"], source)
    return "camera" if mode in ("auto", "engine") and not engine_ok else mode


def engine_reason(it: dict, adj: dict) -> tuple[str, dict] | None:
    """Why this RAW is worth converting from its sensor data, as (code,
    figures) for explain.py, or None when the camera's JPEG will do. Judged
    from the hand adjustment and the automatic white balance: the one just
    worked out, or (`was`) the one its copy was written with."""
    ev = adj["exposure"]
    if abs(ev) >= _ENGINE_EV:
        return "exposure", {"ev": ev}
    blown = it.get("bright_frac") or 0.0
    if ev <= -_ENGINE_DARKEN and blown >= _ENGINE_BLOWN:
        return "darken_blown", {"ev": ev, "blown": blown}
    if adj.get("highlights", 0.0) <= _ENGINE_HL and blown >= _ENGINE_BLOWN:
        return "highlights_blown", {"hl": adj.get("highlights", 0.0), "blown": blown}
    final = it["final"] if "final" in it else it.get("was")
    wb = adjust.wb_offset(adj)
    if final is not None:
        wb = (adj["amount"] * final[0] + wb[0], adj["amount"] * final[1] + wb[1])
    if max(abs(wb[0]), abs(wb[1])) >= _ENGINE_WB:
        return "wb", {"r": wb[0], "b": wb[1]}
    return None


def worth_engine(it: dict, adj: dict) -> str | None:
    """`engine_reason` in a few words, or None."""
    from photofocus import explain

    found = engine_reason(it, adj)
    return None if found is None else explain.engine_short(*found)


def source_reason(conn, it: dict, adj: dict) -> tuple[str, dict]:
    """How a kept RAW becomes a picture, and why, as (code, figures) for
    explain.py. `it` has been through _mark_sources."""
    mode, own = it.get("mode"), own_sources(conn).get(it["id"])
    if mode == "develop" or it.get("develop"):
        return "develop", {}
    if own == "engine" and mode == "engine":
        return "engine_own", {}
    if own == "camera":
        return "camera_own", {}
    if mode == "engine":
        return "engine_folder", {}
    if mode == "auto":
        found = engine_reason(it, adj)
        return ("engine_auto", {"why": found[0], **found[1]}) if found else ("camera_auto", {})
    if chosen_source(conn) in ("engine", "auto") or own == "engine":
        return "camera_missing", {}
    return "camera_folder", {}


def wb_reason(it: dict, adj: dict | None = None) -> tuple[str, dict]:
    """The automatic white balance of a kept photo, as (code, figures) for
    explain.py: the correction as it is applied, with the amount set by hand."""
    adj = adj or adjust.DEFAULT
    if it.get("develop"):
        return "developed", {}
    if it.get("est") is None:
        return ("mono" if "monochrome" in (it.get("note") or "") else "unjudged"), {}
    final = it.get("final") or (0.0, 0.0)
    r, b = adj["amount"] * final[0], adj["amount"] * final[1]
    held = {"skin_hold": it["skin_hold"], "skin_faces": "skin_own" in it} if "skin_hold" in it else {}
    if max(abs(r), abs(b)) < _NEGLIGIBLE:
        return "neutral", held
    return "corrected", {"r": r, "b": b, "auto_wb": is_auto_wb(it.get("wb_mode")), "wb_mode": it.get("wb_mode"),
                         "jpeg": it["kind"] != "raw", "scene_n": it.get("scene_n", 1),
                         "by": camera_guide(it), **held}


def engine_bound(conn, file_ids) -> list[int]:
    """Which of these kept RAW photos RawTherapee converts with their present
    adjustment (by exposure, bright areas or a colour change set by hand; the
    automatic white balance is not worked out here)."""
    from photofocus import rawengine as _re

    ids = set(file_ids)
    source, own, engine_ok = chosen_source(conn), own_sources(conn), _re.find() is not None
    adjs = adjust.load(conn)
    out = []
    for it in _candidates(conn):
        if it["id"] in ids and it["kind"] == "raw":
            it["mode"] = _mode(it, source, own, engine_ok)
            if uses_engine(it, adjust.normalise(adjs.get(it["id"])) if it["id"] in adjs else adjust.DEFAULT):
                out.append(it["id"])
    return out


def uses_engine(it: dict, adj: dict) -> bool:
    """Whether RawTherapee converts this shot, with this adjustment."""
    mode = it.get("mode")
    return mode == "engine" or (mode == "auto" and worth_engine(it, adj) is not None)


def chosen_source(conn, explicit: str | None = None) -> str:
    """The RAW source in force: the one asked for, else the one chosen for this
    folder in the app, else the default."""
    from photofocus import db

    chosen = explicit or db.get_option(conn, "raw_source") or RAW_SOURCE
    return chosen if chosen in RAW_SOURCES else "camera"


def _orphans(conn, root: Path) -> list[Path]:
    """Copies in _fixed of files that have since been moved to _dupes. Once a
    file is moved and the folder scanned again the index forgets it, and with it
    the record of its copy; the copy would otherwise stay in the upload set.
    Only names this tool would have written for a moved file are looked for,
    and never a copy that belongs to a photo still being kept."""
    current = {r["out_path"] for r in conn.execute("SELECT out_path FROM fixes")}
    kept = {r["rel_path"] for r in conn.execute("SELECT rel_path FROM files")}
    found = []
    for r in conn.execute("SELECT DISTINCT from_path FROM moves"):
        rel = r["from_path"]
        if rel in kept:   # put back since (or another file now has that name)
            continue
        for cand in {_dest_rel(rel, keep_ext=True), _dest_rel(rel, keep_ext=False),
                     _dest_rel(rel, keep_ext=False, changed=False)}:
            if cand not in current and (root / cand).is_file():
                found.append(root / cand)
    return found


def _stale_videos(conn, root: Path) -> list[Path]:
    """Copies in _fixed of videos that are set aside but still in the index (the
    folder has not been scanned since). Photos are tracked in `fixes`; a video is
    copied as it is and has no record there, so it is found by its name. Only an
    exact copy goes: the same size as the video, wherever that now is."""
    found = []
    for r in conn.execute(
            "SELECT DISTINCT f.rel_path FROM files f JOIN group_members gm ON gm.file_id=f.id "
            "WHERE f.kind='video' AND gm.role='move'"):
        dest = root / FIXED_DIRNAME / r["rel_path"]
        if not dest.is_file():
            continue
        moved = conn.execute("SELECT to_path FROM moves WHERE from_path=? ORDER BY id DESC",
                             (r["rel_path"],)).fetchone()
        for src in (root / r["rel_path"], root / moved["to_path"] if moved else None):
            try:
                if src is not None and src.is_file() and src.stat().st_size == dest.stat().st_size:
                    found.append(dest)
                    break
            except OSError:
                pass
    return found


def pending(conn, root: Path | None = None) -> int:
    """How many copies in _fixed are missing or out of date: kept photos not
    written yet, photos adjusted or given another RAW source since they were
    written, and copies of photos that have been set aside since."""
    source, own, engine_ok = chosen_source(conn), own_sources(conn), rawengine.find() is not None
    adjs = adjust.load(conn)
    written = {r["file_id"]: r for r in conn.execute("SELECT file_id, adj, gain_r, gain_b FROM fixes")}
    kept, n = set(), 0
    for it in _candidates(conn):
        kept.add(it["id"])
        row = written.get(it["id"])
        if row is None:
            n += 1
            continue
        base, _, how = (row["adj"] or "").partition("|")
        adj = adjs.get(it["id"], adjust.DEFAULT)
        if base != adjust.sig(adj):
            n += 1
        elif it["kind"] == "raw":
            it["mode"], it["was"] = _mode(it, source, own, engine_ok), _was(row)
            want_engine = uses_engine(it, adj)
            if (how.startswith("engine") != want_engine or (want_engine and how != _ENGINE_TAG)
                    or (it["mode"] == "develop" and how != "")):
                n += 1
        elif "|" + how != _hdr_tag(it) and (how or _hdr_tag(it)):
            n += 1   # a phone's photo, its copy written before HDR was kept
    n += sum(1 for fid in written if fid not in kept)
    return n + (len(_orphans(conn, root)) + len(_stale_videos(conn, root)) if root is not None else 0)


def _was(row) -> tuple[float, float] | None:
    """The automatic white balance a copy was written with, from its record."""
    if row is None or not row["gain_r"] or not row["gain_b"]:
        return None
    return (math.log(row["gain_r"]), math.log(row["gain_b"]))


def _mark_sources(root: Path, items: list[dict], source: str | None = None,
                  own: dict[int, str] | None = None) -> list[dict]:
    """Decide for each RAW how it becomes a picture: `mode` is the source in
    force for it, `develop` says the built-in converter is used, `embedded`
    names the tag of the camera's JPEG inside it. Whether RawTherapee converts
    it is `uses_engine`, which with "auto" depends on the adjustment."""
    source, engine_ok = source or RAW_SOURCE, rawengine.find() is not None
    raws = []
    for it in items:
        if it["kind"] != "raw":
            continue
        it["mode"] = _mode(it, source, own or {}, engine_ok)
        it["develop"] = it["mode"] == "develop"
        if it["mode"] in ("camera", "auto"):   # "engine" is judged from the camera's preview
            raws.append(it)
    keys = {}
    for it in raws:
        p = (root / it["rel_path"]).resolve()
        try:
            keys[it["id"]] = (str(p), p.stat().st_mtime_ns)
        except OSError:
            keys[it["id"]] = (str(p), 0)
    todo = [k for k in keys.values() if k not in _EMBEDDED]
    for i in range(0, len(todo), 100):
        chunk = {k[0]: k for k in todo[i:i + 100]}
        res = runtime.exiftool(["-j", "-q", *(f"-{t}" for t in _EMBED_TAGS), *chunk], text=True)
        try:
            recs = json.loads(res.stdout) if res.stdout.strip() else []
        except ValueError:
            recs = []
        for k in chunk.values():
            _EMBEDDED[k] = None
        for r in recs:
            k = chunk.get(str(Path(r.get("SourceFile", "")).resolve()))
            if k is None:
                continue
            for tag in _EMBED_TAGS:
                m = re.search(r"Binary data (\d+) bytes", str(r.get(tag, "")))
                if m and int(m.group(1)) >= _EMBED_MIN_BYTES:
                    _EMBEDDED[k] = tag
                    break
    for it in raws:
        it["embedded"] = _EMBEDDED.get(keys[it["id"]])
        it["develop"] = it["embedded"] is None
        if it["develop"]:
            it["mode"] = "develop"   # no camera's JPEG to use, or to compare with
    _mark_camera_wb(root, items)
    return items


# --- what the camera knew about the light --------------------------------------
#
# A photo taken on a white balance preset (or a set temperature) may have the
# wrong colour, and the picture alone is a poor judge of by how much: a scene
# full of one colour (dry grass, a wall, stage light) reads as coloured light.
# The camera recorded more than its setting. Some (the EOS R) store what their
# automatic white balance measured in every file, whatever the setting was: that
# measurement is then used in place of the setting. Others (the EOS R6 Mark III)
# store only the figures of each of their presets. Real light lies on the line
# those run along, from tungsten to shade, so the picture's estimate is moved to
# the nearest point of that line, and in bright light (outdoors, by day) to the
# part of it between daylight and shade.
#
# The figures are the camera's, for its sensor; they are applied to its finished
# picture as they are. Measured on places that are neutral, the camera's JPEG
# needs about that in its lighter half and more in the darker (the colour
# matrix would say up to twice as much in blue): the smaller figure is used.
_CAM_LINE = ("Tungsten", "Daylight", "Cloudy", "Shade")   # the presets, warmest light first
_CAM_TAGS = ("WB_RGGBLevelsAsShot", "WB_RGGBLevelsAuto", "LightValue",
             *(f"WB_RGGBLevels{n}" for n in _CAM_LINE))
_DAYLIGHT_LV = 9.0   # light value (aperture, shutter, ISO) from which a photo was taken by daylight
_CAM_WB: dict = {}   # (path, mtime) -> what the camera recorded, or None


def _levels(v) -> tuple[float, float] | None:
    """(red, blue) relative to green from the camera's "R G G B" figures."""
    try:
        p = [float(x) for x in str(v).split()]
    except ValueError:
        return None
    if len(p) != 4 or min(p) <= 0:
        return None
    g = (p[1] + p[2]) / 2
    return (p[0] / g, p[3] / g)


def _camera_wb(rec: dict) -> dict | None:
    """From one exiftool record: {"auto": the change from the white balance as
    shot to the camera's own measurement, as (log red, log blue), or None when
    it stored none; "line": the same for each preset it stored; "lv": the light
    value}. None when the file does not say what it was shot with."""
    shot = _levels(rec.get("WB_RGGBLevelsAsShot"))
    if shot is None:
        return None

    def change(name):
        to = _levels(rec.get(f"WB_RGGBLevels{name}"))
        return None if to is None else (math.log(to[0] / shot[0]), math.log(to[1] / shot[1]))

    line = {n: c for n in _CAM_LINE if (c := change(n)) is not None}
    try:
        lv = float(rec.get("LightValue"))
    except (TypeError, ValueError):
        lv = None
    return {"auto": change("Auto"), "line": line, "lv": lv}


def _mark_camera_wb(root: Path, items: list[dict]) -> None:
    """Give every photo not taken on automatic white balance `cam_wb`, what its
    camera recorded about the light (see above), read a hundred files at a time."""
    keys = {}
    for it in items:
        if is_auto_wb(it.get("wb_mode")) or it.get("develop"):
            continue
        p = (root / it["rel_path"]).resolve()
        try:
            keys[it["id"]] = (str(p), p.stat().st_mtime_ns)
        except OSError:
            pass
    todo = [k for k in set(keys.values()) if k not in _CAM_WB]
    for i in range(0, len(todo), 100):
        chunk = {k[0]: k for k in todo[i:i + 100]}
        try:
            res = runtime.exiftool(["-j", "-q", *(f"-{t}" for t in _CAM_TAGS), *chunk], text=True)
            recs = json.loads(res.stdout) if res.stdout.strip() else []
        except Exception:  # noqa: BLE001 - without it the picture alone is the judge, as before
            recs = []
        for k in chunk.values():
            _CAM_WB[k] = None
        for r in recs:
            k = chunk.get(str(Path(r.get("SourceFile", "")).resolve()))
            if k is not None:
                _CAM_WB[k] = _camera_wb(r)
    for it in items:
        if it["id"] in keys:
            it["cam_wb"] = _CAM_WB.get(keys[it["id"]])


def camera_guide(it: dict) -> str | None:
    """What of the camera's own figures decides a preset photo's colour:
    "measured" (its automatic measurement), "daylight" or "line" (its presets,
    by daylight or in any light), or None (the picture alone)."""
    cam = it.get("cam_wb")
    if not cam or it.get("develop") or is_auto_wb(it.get("wb_mode")):
        return None
    if cam["auto"] is not None:
        return "measured"
    bright = cam["lv"] is not None and cam["lv"] >= _DAYLIGHT_LV
    names = [n for n in (_CAM_LINE[1:] if bright else _CAM_LINE) if n in cam["line"]]
    return None if len(names) < 2 else "daylight" if bright else "line"


def _by_camera(est: tuple[float, float] | None, it: dict) -> tuple[tuple[float, float] | None, str | None]:
    """The picture's estimate for a preset photo, put right by what the camera
    recorded: (the correction, a note), or the estimate as it was and None."""
    guide = camera_guide(it)
    if guide is None:
        return est, None
    cam = it["cam_wb"]
    if guide == "measured":
        return cam["auto"], "camera WB setting replaced by the camera's own measurement"
    if est is None:
        return est, None
    pts = [np.array(cam["line"][n]) for n in (_CAM_LINE[1:] if guide == "daylight" else _CAM_LINE)
           if n in cam["line"]]
    e = np.array(est)
    best = None
    for a, b in zip(pts, pts[1:]):
        d = b - a
        t = float(np.clip(np.dot(e - a, d) / max(float(np.dot(d, d)), 1e-9), 0.0, 1.0))
        p = a + t * d
        if best is None or np.linalg.norm(e - p) < np.linalg.norm(e - best):
            best = p
    return (float(best[0]), float(best[1])), "camera WB setting corrected, within the camera's presets"


def _sig(it: dict, adj: dict) -> str:
    """What a written copy depends on besides the photo itself. A copy made one
    way is redone when the RAW source setting changes."""
    how = "|" + _ENGINE_TAG if uses_engine(it, adj) else (
        "|camera" if it["kind"] == "raw" and not it.get("develop") else "")
    return adjust.sig(adj) + how + _hdr_tag(it)


def _hdr_tag(it: dict) -> str:
    """The mark on a copy of a phone's photo written since a corrected copy
    takes the phone's HDR with it (hdr.py): one written before is out of date."""
    return "|hdr" if (it.get("ext") or "").lower().lstrip(".") in hdr.HEIF_EXT else ""


def _scenes(items: list[dict]) -> list[list[dict]]:
    """Consecutive shots from one camera, close in time, corrected the same way."""
    scenes: list[list[dict]] = []
    for it in items:
        prev = scenes[-1][-1] if scenes else None
        same = (
            prev is not None and it["t"] is not None and prev["t"] is not None
            and it["t"] - prev["t"] <= SCENE_GAP
            and it["camera"] == prev["camera"] and it["kind"] == prev["kind"]
            and bool(it.get("develop")) == bool(prev.get("develop"))
            # A JPEG's correction is relative to the WB baked into it, so JPEGs
            # shot with different settings can't share one. The targets of a
            # developed RAW are absolute, so they can.
            and (bool(it.get("develop"))
                 or (it["wb_mode"], it["color_temp"]) == (prev["wb_mode"], prev["color_temp"]))
        )
        if same:
            scenes[-1].append(it)
        else:
            scenes.append([it])
    return scenes


def _settle(scene: list[dict]) -> None:
    """Pull each photo's correction toward the scene median."""
    known = [it["est"] for it in scene if it.get("est") is not None]
    if not known:
        return
    med = (float(np.median([e[0] for e in known])), float(np.median([e[1] for e in known])))
    for it in scene:
        it["scene_n"] = len(known)
        own = it.get("est")
        if own is None:
            it["final"] = None  # unjudgeable (e.g. monochrome): never borrow a cast
        elif len(known) >= 2:
            it["final"] = tuple(SCENE_WEIGHT * m + (1 - SCENE_WEIGHT) * o
                                for m, o in zip(med, own))
        else:
            it["final"] = own
    _hold_for_skin(scene, len(known))


SKIN_BURST = 3.0   # seconds: frames no further apart than this share how far skin holds them back


def _hold_for_skin(scene: list[dict], known: int) -> None:
    """Shorten the automatic correction where it would pull ordinary-looking
    faces away from the colour the camera gave them (skin.py). The light is the
    scene's, so like the correction itself the share kept is the scene's middle
    value, three quarters, and the burst's, one quarter: frames seconds apart
    show the same people in the same light, and a face found in one frame and
    missed in the next must not change its colour. Photos without faces take
    their scene's and burst's share. Sets `skin_hold` (the share, below 1) and
    `skin_own` (the photo's own, when it had faces to judge by)."""
    from photofocus import skin

    for it in scene:
        it.pop("skin_hold", None)
        it.pop("skin_own", None)
        if it.get("final") is not None and not it.get("develop") and it.get("skin") is not None:
            own = skin.hold(it["skin"], it["final"])
            if own is not None:
                it["skin_own"] = own
    judged = [it["skin_own"] for it in scene if "skin_own" in it]
    if not judged:
        return
    whole = float(np.median(judged))
    bursts: list[list[dict]] = []
    for it in sorted(scene, key=lambda x: (x["t"] is None, x["t"] or 0.0)):
        prev = bursts[-1][-1] if bursts else None
        if (prev is not None and it["t"] is not None and prev["t"] is not None
                and it["t"] - prev["t"] <= SKIN_BURST):
            bursts[-1].append(it)
        else:
            bursts.append([it])
    for burst in bursts:
        mine = [it["skin_own"] for it in burst if "skin_own" in it]
        share = float(np.median(mine)) if mine else whole
        t = SCENE_WEIGHT * whole + (1 - SCENE_WEIGHT) * share if known >= 2 else share
        t = round(t * 40) / 40
        if t >= 1.0:
            continue
        for it in burst:
            if it.get("final") is not None and not it.get("develop"):
                it["final"] = (it["final"][0] * t, it["final"][1] * t)
                it["skin_hold"] = t


# --- RAW ---------------------------------------------------------------------

def _norm_wb(wb) -> tuple[float, float] | None:
    """(red, blue) multipliers relative to green, or None if unusable."""
    try:
        r, g, b = float(wb[0]), float(wb[1]), float(wb[2])
    except (TypeError, IndexError, ValueError):
        return None
    if min(r, g, b) <= 0:
        return None
    return (r / g, b / g)


def _estimate_raw(path: Path, auto: bool, strength: float):
    """Absolute target white balance for a RAW as (log red, log blue) multipliers,
    a note, and the baseline (the camera's or daylight white balance) it started from."""
    import rawpy

    with rawpy.imread(str(path)) as raw:
        cam = _norm_wb(raw.camera_whitebalance)
        day = _norm_wb(raw.daylight_whitebalance)
        base = (cam or day) if auto else (day or cam)
        if base is None:
            return None, "no usable white balance in file", (0.0, 0.0)
        lin = raw.postprocess(
            half_size=True, user_wb=[base[0], 1.0, base[1], 1.0], gamma=(1, 1),
            no_auto_bright=True, output_bps=16,
        ).astype(np.float32) / 65535.0
    est = estimate_log_gains(lin)
    k = strength if auto else 1.0
    lr, lb = (0.0, 0.0) if est is None else (
        float(np.clip(est[0] * k, -_RAW_MAX_LOG, _RAW_MAX_LOG)),
        float(np.clip(est[1] * k, -_RAW_MAX_LOG, _RAW_MAX_LOG)))
    note = ("camera auto WB, refined" if auto else "camera WB setting ignored, re-estimated")
    if est is None:
        note = "could not estimate; " + ("camera WB kept" if auto else "daylight WB used")
    start = (math.log(base[0]), math.log(base[1]))
    return (start[0] + lr, start[1] + lb), note, start


def _median_luma(rgb: np.ndarray) -> float:
    """Median brightness (0-1, sRGB-encoded) of a subsample of an 8/16-bit image."""
    sub = rgb[::8, ::8].astype(np.float32) / float(np.iinfo(rgb.dtype).max)
    return float(np.median(sub @ np.array([0.2126, 0.7152, 0.0722], dtype=np.float32)))


def _brightness_target(preview: Path | None, exposure_comp: float | None) -> float | None:
    """How bright the developed RAW should be: as bright as the camera's own
    rendering (its embedded preview), with any exposure compensation that was
    dialled in undone. None when there is no preview to go by."""
    if preview is None or not preview.exists():
        return None
    try:
        with Image.open(preview) as im:
            im.draft("RGB", (512, 512))
            target = _median_luma(np.asarray(im.convert("RGB")))
    except Exception:  # noqa: BLE001
        return None
    if exposure_comp:
        lin = float(_srgb_to_linear(np.array([target]))[0]) * 2.0 ** (-exposure_comp)
        target = float(_linear_to_srgb(np.array([min(lin, 0.5)]))[0])
    return target


def _render_raw(src: Path, target: tuple[float, float], preview: Path | None = None,
                exposure_comp: float | None = None, half_size: bool = False) -> np.ndarray:
    """Develop a RAW with the given white balance into upright 8-bit RGB.
    `half_size` is the quick, quarter-resolution conversion used for previews."""
    import rawpy

    with rawpy.imread(str(src)) as raw:
        rgb = raw.postprocess(
            user_wb=[math.exp(target[0]), 1.0, math.exp(target[1]), 1.0],
            gamma=(2.4, 12.92), output_bps=16, half_size=half_size,
            no_auto_bright=False, auto_bright_thr=0.001,
        )
    # A plain RAW conversion has no camera tone curve and comes out darker than
    # the camera's JPEG. Lift (or lower) the midtones with a gamma curve, which
    # moves brightness without clipping highlights.
    gamma = 1.0
    want = _brightness_target(preview, exposure_comp)
    have = _median_luma(rgb)
    if want and 0.02 < have < 0.98 and 0.02 < want < 0.98:
        gamma = float(np.clip(math.log(want) / math.log(have), 0.5, 1.4))
    lut = np.round(np.power(np.arange(65536, dtype=np.float64) / 65535.0, gamma) * 255.0).astype(np.uint8)
    return lut[rgb]


def _develop_raw(src: Path, dest: Path, target: tuple[float, float],
                 preview: Path | None = None, exposure_comp: float | None = None,
                 gains: tuple[float, float] | None = None, adj: dict | None = None) -> None:
    rgb = _render_raw(src, target, preview, exposure_comp)
    dest.parent.mkdir(parents=True, exist_ok=True)
    _save_jpeg(_finish_a(rgb, gains, adj), dest)
    # Carry over date, camera and lens details. Pixels are already upright.
    _copy_tags(src, dest)


# --- JPEG and other ordinary images -----------------------------------------

def _estimate_image(path: Path, auto: bool, strength: float, orientation: int | None = None,
                    it: dict | None = None):
    """Relative correction for an ordinary image as (log red gain, log blue gain),
    a note, the baseline, which for a relative correction is no change, and the
    colour of the faces' skin (skin.reading) when the camera chose its own white
    balance. `orientation` turns a RAW's preview upright, which carries none of
    its own; an ordinary image is turned by its own tag. `it` is the shot, for
    what its camera recorded about the light (`_by_camera`)."""
    from PIL import ImageOps

    from photofocus import skin

    with Image.open(path) as im:
        im.draft("RGB", (768, 768))
        full = im.convert("RGB")
        upright = (full.transpose(imaging._ORIENT[orientation]) if orientation in imaging._ORIENT
                   else full if orientation is not None else ImageOps.exif_transpose(im).convert("RGB"))
    small = full.copy()
    small.thumbnail((512, 512))
    lin = _srgb_to_linear(np.asarray(small, dtype=np.float32) / 255.0)
    if _is_monochrome(lin):
        return None, "monochrome, copied unchanged", (0.0, 0.0), None
    est = estimate_log_gains(lin)
    how = None
    if not auto and it is not None:
        est, how = _by_camera(est, it)
    if est is None:
        return None, "could not estimate, copied unchanged", (0.0, 0.0), None
    k = strength if auto else 1.0
    return ((est[0] * k, est[1] * k), ("camera auto WB, refined" if auto
                                       else (how or "camera WB setting corrected") + " (limited: JPEG)"),
            (0.0, 0.0), skin.reading(upright) if auto else None)


def _apply_gains_a(a: np.ndarray, gains: tuple[float, float]) -> np.ndarray:
    """Apply (log red, log blue) gains to an 8-bit RGB picture in linear light."""
    import cv2

    lr = float(np.clip(gains[0], -_JPEG_MAX_LOG, _JPEG_MAX_LOG))
    lb = float(np.clip(gains[1], -_JPEG_MAX_LOG, _JPEG_MAX_LOG))
    g = np.array([math.exp(lr), 1.0, math.exp(lb)], dtype=np.float64)
    g /= 0.2126 * g[0] + 0.7152 * g[1] + 0.0722 * g[2]  # keep overall brightness
    lin = _srgb_to_linear(np.arange(256, dtype=np.float32) / 255.0)
    # One table for each colour, looked up in one pass over the picture.
    lut = np.stack([np.round(_linear_to_srgb(lin * gain) * 255.0).astype(np.uint8) for gain in g], axis=1)
    return cv2.LUT(a, lut[:, None, :])


def _apply_gains(rgb: Image.Image, gains: tuple[float, float]) -> Image.Image:
    return Image.fromarray(_apply_gains_a(np.asarray(rgb.convert("RGB")), gains))


def _gains_for(it: dict, adj: dict) -> tuple[float, float] | None:
    """The (log red, log blue) gains to apply to a photo's pixels, or None for
    none. For an ordinary image that is the whole correction: the automatic one,
    scaled by the hand-set amount, plus the hand-set warmth and tint. A RAW has
    already been developed at the automatic white balance, so for it this is
    only how far the hand settings depart from that."""
    final, base = it.get("final"), it.get("base") or (0.0, 0.0)
    off = adjust.wb_offset(adj)
    if it.get("develop"):
        k = adj["amount"] - 1.0
        g = (k * (final[0] - base[0]) + off[0], k * (final[1] - base[1]) + off[1])
        return g if max(abs(g[0]), abs(g[1])) >= 1e-3 else None
    f = final or (0.0, 0.0)
    g = (adj["amount"] * f[0] + off[0], adj["amount"] * f[1] + off[1])
    return g if max(abs(g[0]), abs(g[1])) >= _NEGLIGIBLE else None


def _finish_a(a: np.ndarray, gains: tuple[float, float] | None, adj: dict | None) -> np.ndarray:
    """White balance gains and the adjustment on an upright 8-bit RGB picture."""
    if gains is not None:
        a = _apply_gains_a(a, gains)
    return adjust.apply_tone_a(a, adj)


def _finish(im: Image.Image, gains: tuple[float, float] | None, adj: dict | None) -> Image.Image:
    if gains is None and (not adj or adjust.tone_neutral(adj)):
        return im
    return Image.fromarray(_finish_a(np.asarray(im.convert("RGB")), gains, adj))


def _segment(marker: int, data: bytes) -> bytes:
    return bytes((0xFF, marker)) + (len(data) + 2).to_bytes(2, "big") + data


def _save_jpeg(a: np.ndarray, dest: Path, exif: bytes | None = None, icc: bytes | None = None,
               gain: tuple[np.ndarray, float] | None = None) -> None:
    """Write an 8-bit RGB picture as a JPEG, with the EXIF block and colour
    profile given, and with `gain` (a phone's HDR gain map and its headroom,
    see hdr.py) the HDR that goes with it. OpenCV does the compressing, with the settings Pillow was
    given before (quality 93, full colour detail), since Pillow holds Python's
    lock while it compresses and photos written on several cores at once then
    queue for it: 8 pictures took 0.80 s with Pillow and 0.23 s this way."""
    import cv2

    ok, data = cv2.imencode(".jpg", cv2.cvtColor(a, cv2.COLOR_RGB2BGR),
                            [cv2.IMWRITE_JPEG_QUALITY, _JPEG_QUALITY,
                             cv2.IMWRITE_JPEG_SAMPLING_FACTOR, cv2.IMWRITE_JPEG_SAMPLING_FACTOR_444])
    if not ok:
        raise RuntimeError("the JPEG could not be made")
    data = data.ravel()
    extra = b""
    if exif and not exif.startswith(b"Exif\0\0"):
        exif = b"Exif\0\0" + exif
    if exif and len(exif) <= 65533:
        extra += _segment(0xE1, exif)
    if icc:
        step = 65519   # what fits in one block beside its heading
        parts = [icc[i:i + step] for i in range(0, len(icc), step)]
        if len(parts) <= 255:
            for n, part in enumerate(parts, 1):
                extra += _segment(0xE2, b"ICC_PROFILE\0" + bytes((n, len(parts))) + part)
    with open(dest, "wb") as f:
        if gain is not None:
            f.write(hdr.with_map(data.tobytes(), extra, *gain))
        elif not extra:
            f.write(data)
        else:
            # After the start of the file and the heading OpenCV writes first.
            head = bytes(data[:4])
            at = 2 + (2 + int.from_bytes(bytes(data[4:6]), "big") if head[:2] == b"\xff\xd8" and head[2:] == b"\xff\xe0"
                      else 0)
            f.write(data[:at])
            f.write(extra)
            f.write(data[at:])


def _correct_image(src: Path, dest: Path, gains: tuple[float, float] | None,
                   adj: dict | None = None) -> bool:
    """Write a corrected copy of a picture that is not a RAW. True when it
    took a phone's HDR with it (hdr.py)."""
    from PIL import ImageOps

    with Image.open(src) as im:
        # Upright before anything else: faces are looked for the right way up,
        # and a crop means the sides the user saw. The copy's own details then
        # say it needs no turning.
        up = ImageOps.exif_transpose(im)
        exif, icc = up.info.get("exif"), up.info.get("icc_profile")
        gain = hdr.read(src, up.size)
        a = _finish_a(np.asarray(up.convert("RGB")), gains, adj)
    if gain is not None:
        # Turned and cropped with the picture; its tone is the phone's own.
        gain = (hdr.framed(gain[0], adj), gain[1])
    dest.parent.mkdir(parents=True, exist_ok=True)
    _save_jpeg(a, dest, exif, icc, gain)
    return gain is not None


def _camera_jpeg(src: Path, dest: Path, it: dict, gains: tuple[float, float] | None,
                 adj: dict | None) -> None:
    """Write a RAW's shot from the full-size JPEG the camera stored inside it.
    With nothing to correct the camera's JPEG is written out as it is, so it is
    not compressed a second time."""
    data = runtime.exiftool_kept(["-b", f"-{it['embedded']}", str(src)])
    if not data or len(data) < _EMBED_MIN_BYTES:
        raise RuntimeError("the camera's JPEG could not be read from the RAW")
    dest.parent.mkdir(parents=True, exist_ok=True)
    tags = ["-overwrite_original", "-TagsFromFile", str(src), "-EXIF:all", "-GPS:all"]
    if gains is None and adjust.tone_neutral(adj or adjust.DEFAULT):
        dest.write_bytes(data)   # sensor orientation; the copied tags say how to turn it
    else:
        with Image.open(io.BytesIO(data)) as im:
            rgb = im.convert("RGB")
        if it.get("orientation") in imaging._ORIENT:
            rgb = rgb.transpose(imaging._ORIENT[it["orientation"]])
        _save_jpeg(_finish_a(np.asarray(rgb), gains, adj), dest)
        tags += ["--Orientation", "-Orientation#=1"]   # pixels are already upright
    runtime.exiftool_kept([*tags, str(dest)])


def _like(root: Path, it: dict) -> Image.Image | None:
    """A small upright copy of the camera's own JPEG of a RAW: what RawTherapee's
    conversion is compared with to see how far the camera lightened the corners."""
    return imaging.load_upright(root, it["id"], it["rel_path"], "raw", it.get("orientation"), 512)


def _engine_picture(root: Path, it: dict, gains: tuple[float, float] | None, adj: dict):
    """A RAW's shot converted by RawTherapee and finished, 16 bits a colour:
    (the picture as an array, its colour profile). White balance and exposure
    go into the conversion, where the sensor data has room for them; turning,
    leveling, contrast and saturation are applied to the result while it still
    has all its levels."""
    a, icc = rawengine.develop16(root / it["rel_path"], it.get("iso"), gains, adj["exposure"],
                                 like=_like(root, it),
                                 compress=rawengine.compression_for(adj.get("highlights", 0.0)))
    return adjust.apply_tone16(a, adj | {"exposure": 0.0}), icc


def _copy_tags(src: Path, dest: Path, extra: list[str] | None = None) -> None:
    """Carry date, camera and lens details over to a written picture, whose
    pixels are already upright."""
    runtime.exiftool_kept(
        ["-overwrite_original", "-TagsFromFile", str(src),
         "-EXIF:all", "-GPS:all", "--Orientation", "-Orientation#=1", *(extra or []), str(dest)])


def _engine_jpeg(root: Path, dest: Path, it: dict, gains: tuple[float, float] | None,
                 adj: dict) -> None:
    """Write a RAW's shot converted by RawTherapee as a JPEG: cut to 8 bits
    once, at the very end."""
    a, _icc = _engine_picture(root, it, gains, adj)
    dest.parent.mkdir(parents=True, exist_ok=True)
    _save_jpeg(adjust.to8(a), dest)
    _copy_tags(root / it["rel_path"], dest)


def export_tiff(conn, root: Path, file_ids: list[int], dest: Path, strength: float = AWB_STRENGTH,
                progress=None, check=None) -> dict:
    """Write the given kept RAW photos into `dest` as TIFFs with 16 bits a
    colour, converted from the sensor data by RawTherapee with each photo's
    adjustments: the file to hand to an editor or a print lab, with nothing
    rounded away and nothing compressed away. A TIFF of the same name already
    there is replaced. Nothing is recorded in the folder and `_fixed` is not
    touched.

    Returns {"written", "replaced", "skipped" (not kept RAW photos), "failed":
    [(name, why)], "bytes"}."""
    import cv2

    if rawengine.find() is None:
        raise RuntimeError("RawTherapee is not installed")
    ids = set(file_ids)
    scenes = _scenes(_mark_sources(root, _candidates(conn), chosen_source(conn), own_sources(conn)))
    wanted = [(it, scene) for scene in scenes for it in scene if it["id"] in ids and it["kind"] == "raw"]
    adjs = adjust.load(conn)
    stats = {"written": 0, "replaced": 0, "skipped": len(ids) - len(wanted), "failed": [], "bytes": 0}
    used: set[str] = set()
    dest.mkdir(parents=True, exist_ok=True)
    names = {}
    for it, _scene in wanted:   # names first, on this thread: two photos never share one
        stem = PurePosixPath(it["rel_path"]).stem
        names[it["id"]] = f"{stem}.tif" if stem.lower() not in used else f"{stem}_{it['id']}.tif"
        used.add(stem.lower())

    def one(job):
        """Convert and write one TIFF; any thread. Returns (replaced, bytes) or the error."""
        it, scene = job
        src = root / it["rel_path"]
        name = names[it["id"]]
        try:
            if it.get("develop"):
                raise RuntimeError("this RAW has no camera's JPEG inside to judge its colour from")
            adj = adjs.get(it["id"], adjust.DEFAULT)
            a, icc = _engine_picture(root, it, _gains_for(it, adj), adj)
            ok, data = cv2.imencode(".tif", a[:, :, ::-1], [cv2.IMWRITE_TIFF_COMPRESSION, _TIFF_COMPRESSION])
            if not ok:
                raise RuntimeError("the TIFF could not be made")
            out, part = dest / name, dest / (name + ".part")
            was_there = out.exists()
            try:
                data.tofile(part)
                extra = []
                if icc:
                    (dest / (name + ".icc")).write_bytes(icc)
                    extra = [f"-ICC_Profile<={dest / (name + '.icc')}"]
                _copy_tags(src, part, extra)
                os.replace(part, out)
            finally:
                part.unlink(missing_ok=True)
                (dest / (name + ".icc")).unlink(missing_ok=True)
            return was_there, out.stat().st_size
        except Exception as e:  # noqa: BLE001
            return e

    done = 0

    def finished(job, res):
        nonlocal done
        if isinstance(res, Exception):
            stats["failed"].append((PurePosixPath(job[0]["rel_path"]).name, str(res)))
        else:
            stats["replaced" if res[0] else "written"] += 1
            stats["bytes"] += res[1]
        done += 1
        if check:
            check()
        if progress:
            progress(done, len(wanted))

    for scene in {id(sc): sc for _it, sc in wanted}.values():
        _ensure_estimates(root, scene, strength)   # before the workers: they only read them
    parallel.for_each(one, wanted, finished, each_gb=ENGINE_GB)
    return stats


def raw_now(conn, root: Path, file_id: int, adj: dict | None = None,
            strength: float = AWB_STRENGTH) -> dict | None:
    """How a kept RAW becomes a picture right now, with the given hand
    adjustment (the stored one when None): {"mode": the source in force,
    "own": the photo's own choice or None, "engine": whether RawTherapee
    converts it, "why": the reason when that was decided automatically}."""
    found = scene_item(conn, root, file_id, strength)
    if found is None or found[0]["kind"] != "raw":
        return None
    it = found[0]
    if adj is None:
        adj = adjust.load(conn).get(file_id, adjust.DEFAULT)
    return {"mode": it.get("mode"), "own": own_sources(conn).get(file_id),
            "engine": uses_engine(it, adj),
            "why": worth_engine(it, adj) if it.get("mode") == "auto" else None}


# --- driver ------------------------------------------------------------------

def _raw_preview(root: Path, it: dict) -> Path | None:
    """The RAW's cached embedded preview, re-extracted if the cache was cleaned."""
    from photofocus import imaging

    pv = imaging.preview_path(root, it["id"])
    if not pv.exists():
        imaging.load_image(root, it["id"], it["rel_path"], "raw")
    return pv if pv.exists() else None

FIXED_SUFFIX = "_wb"  # marks a file whose colour was changed, e.g. IMG_1234_wb.jpg


def _dest_rel(rel_path: str, keep_ext: bool, changed: bool = True) -> str:
    """Where a photo goes in _fixed/. An unchanged copy keeps its name; a
    corrected one gets the suffix, so the two can be told apart after upload.
    The camera's own JPEG taken out of a RAW unchanged is a .jpg with no suffix."""
    p = PurePosixPath(rel_path)
    name = p.name if keep_ext else p.stem + (FIXED_SUFFIX if changed else "") + ".jpg"
    return str(PurePosixPath(FIXED_DIRNAME) / p.parent / name)


def _marked_live(root: Path, videos: list[dict]) -> set[int]:
    """Ids of the videos an iPhone recorded as the moving half of a Live Photo.
    Apple writes a ContentIdentifier into such a clip and into its still; an
    ordinary video has none."""
    out: set[int] = set()
    for i in range(0, len(videos), 100):
        # Keyed by resolved path: exiftool reports paths with forward slashes,
        # which on Windows is not how they were passed in.
        ids = {str((root / v["rel_path"]).resolve()): v["id"] for v in videos[i:i + 100]}
        res = runtime.exiftool(["-j", "-q", "-fast", "-ContentIdentifier", *ids], text=True)
        try:
            recs = json.loads(res.stdout) if res.stdout.strip() else []
        except ValueError:
            recs = []
        for r in recs:
            src = r.get("SourceFile")
            fid = ids.get(str(Path(src).resolve())) if src else None
            if fid is not None and r.get("ContentIdentifier"):
                out.add(fid)
    return out


def _kept_videos(conn, root: Path) -> tuple[list[dict], list[dict]]:
    """(videos to copy, Live Photo clips to leave out) among the videos being
    kept. A clip belongs to its still and would show up in an album as a stray
    three-second video. It is recognised by sharing a name with a photo or, when
    the photo is elsewhere (renamed, or moved to _dupes), by Apple's marker."""
    moved = {r["file_id"] for r in conn.execute(
        "SELECT file_id FROM group_members WHERE role='move'")}
    rows = [dict(r) for r in conn.execute(
                "SELECT f.id, f.rel_path, m.duration FROM files f "
                "LEFT JOIN meta m ON m.file_id=f.id WHERE f.kind='video' ORDER BY f.rel_path")
            if r["id"] not in moved]
    live = set(neardup.companion_videos(conn))
    short = [v for v in rows if v["id"] not in live
             and (v["duration"] is None or v["duration"] <= neardup.LIVE_MAX_DURATION)]
    live |= _marked_live(root, short)
    return ([v for v in rows if v["id"] not in live], [v for v in rows if v["id"] in live])


# --- previews for the report ---------------------------------------------------

PREVIEW_EDGE = 2048  # long edge of the corrected copy the report viewer shows


def _estimate(root: Path, it: dict, strength: float):
    """(estimate, note, baseline, skin) for a shot, from the pixels `fix` will
    use. A RAW the app develops itself has no skin reading: its correction
    starts from the sensor data, not from a picture the camera made."""
    auto = is_auto_wb(it["wb_mode"])
    if it.get("develop"):
        return (*_estimate_raw(root / it["rel_path"], auto, strength), None)
    if it["kind"] != "raw":
        return _estimate_image(root / it["rel_path"], auto, strength, it=it)
    pv = _raw_preview(root, it)   # a reduced copy of the camera's JPEG
    if pv is None:
        raise RuntimeError("no preview in the RAW")
    est, note, base, skin = _estimate_image(pv, auto, strength, it.get("orientation") or 1, it)
    return est, note.replace("copied unchanged", "camera's JPEG used as it is").replace(
        "(limited: JPEG)", "(limited: camera's JPEG)"), base, skin


def _ensure_estimates(root: Path, scene: list[dict], strength: float) -> None:
    def found(x, res):
        x["est"], x["note"], x["base"], x["skin"] = res

    parallel.for_each(lambda x: _estimate_safe(root, x, strength), [x for x in scene if "est" not in x], found)
    _settle(scene)


def _preview_image(root: Path, it: dict, scene: list[dict], strength: float,
                   fixed_row, adj: dict | None = None) -> tuple[Image.Image | None, dict]:
    """(corrected image or None when nothing changes, details for the report)."""
    from PIL import ImageOps

    if fixed_row is not None:  # `fix` already ran: show exactly what it wrote
        note = fixed_row["note"] or ""
        info = {"gain_r": fixed_row["gain_r"], "gain_b": fixed_row["gain_b"], "note": note}
        if note.endswith(("copied unchanged", "used as it is")):
            return None, info
        with Image.open(root / fixed_row["out_path"]) as im:
            im.draft("RGB", (PREVIEW_EDGE, PREVIEW_EDGE))
            return ImageOps.exif_transpose(im).convert("RGB"), info

    _ensure_estimates(root, scene, strength)
    adj = adj or adjust.DEFAULT
    final = it.get("final")
    info = {"note": it["note"]}
    if final is not None:
        info |= {"gain_r": math.exp(final[0]), "gain_b": math.exp(final[1])}
    if it.get("develop"):
        if final is None:
            return None, info
        rgb = _render_raw(root / it["rel_path"], final, _raw_preview(root, it),
                          it["exposure_comp"], half_size=True)
        return _finish(Image.fromarray(rgb), _gains_for(it, adj), adj), info
    gains = _gains_for(it, adj)
    if gains is None and adjust.tone_neutral(adj):
        return None, (info | {"note": "already neutral"} if final is not None else info)
    im = imaging.load_upright(root, it["id"], it["rel_path"], it["kind"], it["orientation"],
                              PREVIEW_EDGE)
    if im is None:
        raise RuntimeError("unreadable")
    return _finish(im, gains, adj), info


def preview(conn, root: Path, file_ids: set[int], strength: float = AWB_STRENGTH,
            progress=None) -> dict[int, dict]:
    """Corrected JPEG copies of the given kept photos for the report, written to
    the cache only (nothing goes to _fixed). They show what `fix` would write, or
    what it did write if it has already run.

    Returns {file_id: {changed, note, gain_r, gain_b, view, thumb, fixed}} with
    paths relative to the .photofocus directory. A shot that exists as RAW and
    JPEG appears once, under its RAW."""
    d = root / DB_DIRNAME / "cache" / "wb"
    d.mkdir(parents=True, exist_ok=True)
    fixed = {r["file_id"]: r for r in conn.execute(
        "SELECT file_id, out_path, gain_r, gain_b, note, adj FROM fixes")}
    adjs = adjust.load(conn)
    wanted = [(it, scene)
              for scene in _scenes(_mark_sources(root, _candidates(conn), chosen_source(conn),
                                                 own_sources(conn)))
              for it in scene if it["id"] in file_ids]
    out: dict[int, dict] = {}
    for n, (it, scene) in enumerate(wanted, 1):
        fid = it["id"]
        view, thumb, meta = d / f"{fid}.jpg", d / f"{fid}_t.jpg", d / f"{fid}.json"
        row = fixed.get(fid)
        adj = adjs.get(fid, adjust.DEFAULT)
        # A copy written before the photo was adjusted by hand no longer shows
        # what `fix` would write now.
        if row is not None and (not (root / row["out_path"]).exists()
                                or (row["adj"] or "") != _sig(it, adj)):
            row = None
        # What the cached copy depends on; anything else means render it again.
        sig = ({"fixed": row["out_path"], "mtime": (root / row["out_path"]).stat().st_mtime}
               if row is not None else {"strength": strength, "scene": [x["id"] for x in scene],
                                        "adj": _sig(it, adj)})
        res = None
        try:
            saved = json.loads(meta.read_text(encoding="utf-8"))
            if saved.get("sig") == sig and (not saved["changed"] or (view.exists() and thumb.exists())):
                res = saved
        except (OSError, ValueError, KeyError):
            pass
        if res is None:
            try:
                im, res = _preview_image(root, it, scene, strength, row, adj)
                res["changed"] = im is not None
                if im is not None:
                    im.thumbnail((PREVIEW_EDGE, PREVIEW_EDGE))
                    im.save(view, "JPEG", quality=88)
                    im.thumbnail((360, 360))
                    im.save(thumb, "JPEG", quality=80)
                meta.write_text(json.dumps(res | {"sig": sig}), encoding="utf-8")
            except Exception as e:  # noqa: BLE001
                res = {"changed": False, "note": f"no preview ({e})"}
        out[fid] = {
            "changed": res["changed"], "note": res.get("note") or "",
            "gain_r": res.get("gain_r"), "gain_b": res.get("gain_b"),
            "view": f"cache/wb/{fid}.jpg", "thumb": f"cache/wb/{fid}_t.jpg",
            "fixed": row["out_path"] if row is not None else None,
        }
        if progress:
            progress(n, len(wanted))
    return out


# --- live rendering for the app ----------------------------------------------

# Estimating a photo's white balance means reading its whole scene, which is too
# slow to repeat for every slider movement. The app's server process keeps the
# scenes, with their estimates, in memory until the index changes.
_SCENES: dict = {}
_SCENES_LOCK = threading.Lock()


def forget(root: Path | None = None) -> None:
    """Drop the remembered scenes (for one folder, or all)."""
    with _SCENES_LOCK:
        for key in [k for k in _SCENES if root is None or k[0] == str(root)]:
            del _SCENES[key]


def _stamp(conn) -> tuple:
    a = conn.execute("SELECT COUNT(*), COALESCE(MAX(scanned_at), 0) FROM files").fetchone()
    b = conn.execute("SELECT COUNT(*) FROM group_members WHERE role='move'").fetchone()
    return (a[0], a[1], b[0])


def scene_item(conn, root: Path, file_id: int, strength: float = AWB_STRENGTH):
    """(the shot, its scene) with the white balance estimated, or None when the
    file is not a kept photo."""
    key = (str(root), strength)
    with _SCENES_LOCK:
        source, own = chosen_source(conn), own_sources(conn)
        stamp = (*_stamp(conn), source, tuple(sorted(own.items())), rawengine.find() is not None)
        held = _SCENES.get(key)
        if held is None or held["stamp"] != stamp:
            held = {"stamp": stamp, "scene_of": {
                it["id"]: scene
                for scene in _scenes(_mark_sources(root, _candidates(conn), source, own))
                for it in scene}}
            _SCENES[key] = held
        scene = held["scene_of"].get(file_id)
        if scene is None:
            return None
        _ensure_estimates(root, scene, strength)
        return next(x for x in scene if x["id"] == file_id), scene


def _developed(root: Path, it: dict) -> Image.Image:
    """A RAW developed at its automatic white balance, at preview size. Slow to
    make, so it is kept in the cache; hand adjustments are applied on top."""
    d = root / DB_DIRNAME / "cache" / "raw"
    d.mkdir(parents=True, exist_ok=True)
    out, meta = d / f"{it['id']}.jpg", d / f"{it['id']}.json"
    sig = [round(v, 4) for v in it["final"]]
    try:
        if json.loads(meta.read_text(encoding="utf-8")) == sig:
            with Image.open(out) as im:
                return im.convert("RGB")
    except (OSError, ValueError):
        pass
    rgb = _render_raw(root / it["rel_path"], it["final"], _raw_preview(root, it),
                      it["exposure_comp"], half_size=True)
    im = Image.fromarray(rgb)
    im.thumbnail((PREVIEW_EDGE, PREVIEW_EDGE))
    im.save(out, "JPEG", quality=92)
    meta.write_text(json.dumps(sig), encoding="utf-8")
    return im


# A RAW converted by RawTherapee for the preview. One conversion takes seconds,
# so one is kept per photo in the cache, with the white balance and exposure it
# was made with, and only one runs at a time.
_ENGINE_LOCK = threading.Lock()


def _engine_wanted(it: dict, adj: dict) -> list:
    """The white balance, exposure and highlight compression `fix` would pass
    to RawTherapee. (The compression is listed only when there is some, so
    previews made before it existed still count as made with none.)"""
    gains = _gains_for(it, adj)
    wanted = [[round(v, 4) for v in gains] if gains else None, round(adj["exposure"], 4),
              rawengine.PROFILE]
    compress = rawengine.compression_for(adj.get("highlights", 0.0))
    return wanted + [compress] if compress else wanted


def _engine_cached(root: Path, it: dict) -> tuple[Image.Image, list] | None:
    d = root / DB_DIRNAME / "cache" / "engine"
    try:
        made = json.loads((d / f"{it['id']}.json").read_text(encoding="utf-8"))
        with Image.open(d / f"{it['id']}.jpg") as im:
            return im.convert("RGB"), made
    except (OSError, ValueError):
        return None


def _engine_preview(root: Path, it: dict, adj: dict, develop: bool) -> Image.Image | None:
    """The preview of a RAW as RawTherapee renders it, before contrast,
    saturation and leveling. Exact when a conversion with these settings is in
    the cache, or `develop` allows making one. Otherwise the last conversion is
    brought to the settings asked for (close, not exact), or None when there is
    none yet and the camera's JPEG has to stand in."""
    wanted = _engine_wanted(it, adj)
    held = _engine_cached(root, it)
    if held is not None and held[1] == wanted:
        return held[0]
    if develop:
        with _ENGINE_LOCK:
            held = _engine_cached(root, it)   # made while this one waited
            if held is not None and held[1] == wanted:
                return held[0]
            im = rawengine.develop(root / it["rel_path"], it.get("iso"),
                                   tuple(wanted[0]) if wanted[0] else None, wanted[1],
                                   like=_like(root, it), compress=wanted[3] if len(wanted) > 3 else 0)
            im.thumbnail((PREVIEW_EDGE, PREVIEW_EDGE))
            d = root / DB_DIRNAME / "cache" / "engine"
            d.mkdir(parents=True, exist_ok=True)
            (d / f"{it['id']}.json").unlink(missing_ok=True)   # never a picture with the wrong label
            im.save(d / f"{it['id']}.jpg", "JPEG", quality=92)
            (d / f"{it['id']}.json").write_text(json.dumps(wanted), encoding="utf-8")
            return im
    if held is None or held[1][2:] != wanted[2:]:   # none, or made with an earlier profile
        return None
    im, made = held
    a, b = wanted[0] or (0.0, 0.0), made[0] or (0.0, 0.0)
    delta = (a[0] - b[0], a[1] - b[1])
    if max(abs(delta[0]), abs(delta[1])) >= 1e-3:
        im = _apply_gains(im, delta)
    return adjust.apply_tone(im, adjust.DEFAULT | {"exposure": wanted[1] - made[1]})


def render(conn, root: Path, file_id: int, adj: dict | None = None, edge: int = 1600,
           strength: float = AWB_STRENGTH, develop: bool = False) -> tuple[Image.Image, dict] | None:
    """What `fix` would write for a kept photo with the given hand adjustment (the
    stored one when None), at preview size. Returns (image, details) or None when
    the file is not a kept photo or cannot be read. For a RAW that RawTherapee
    converts, `develop` allows running the conversion (seconds); without it the
    answer is quick and may only be close (see _engine_preview)."""
    found = scene_item(conn, root, file_id, strength)
    if found is None:
        return None
    it, _scene = found
    if adj is None:
        adj = adjust.load(conn).get(file_id, adjust.DEFAULT)
    final = it.get("final")
    info = {"note": it.get("note") or "", "auto": final is not None,
            "gain_r": math.exp(final[0]) if final else None,
            "gain_b": math.exp(final[1]) if final else None}
    if uses_engine(it, adj):
        im = _engine_preview(root, it, adj, develop)
        if im is not None:
            im.thumbnail((edge, edge))
            return adjust.apply_tone(im, adj | {"exposure": 0.0}), info
    if it.get("develop"):
        if final is None:
            return None
        im = _developed(root, it)
    else:
        rel = imaging.thumb_rel(root, it["id"], it["rel_path"], it["kind"], it["orientation"],
                                edge=PREVIEW_EDGE, folder="view")
        if rel is None:
            return None
        with Image.open(root / DB_DIRNAME / rel) as src:
            im = src.convert("RGB")
    im.thumbnail((edge, edge))
    return _finish(im, _gains_for(it, adj), adj), info


# Memory one full-size RAW conversion takes while it runs (RawTherapee, or the
# built-in converter): what decides how many run at once (parallel.workers).
ENGINE_GB = 4.0   # RawTherapee measured at 3.6 GB at its peak on a 32 MP CR3, plus the picture held here
_COPIES_AT_ONCE = 4   # whole files copied at once (videos): the disk is the limit


def _estimate_safe(root: Path, it: dict, strength: float):
    """`_estimate`, with a photo that cannot be read reported, not raised."""
    try:
        return _estimate(root, it, strength)
    except Exception as e:  # noqa: BLE001
        return None, f"unreadable: {e}", (0.0, 0.0), None


def _write_one(root: Path, it: dict) -> tuple:
    """Write one kept photo's copy into _fixed. Touches no index, so it can run
    on any thread. Returns (where it went, the note for it, which count it
    adds to, None), or (None, None, None, the error) when it failed."""
    src = root / it["rel_path"]
    final = it.get("final")
    note = it["note"]
    adj = it["adj"]
    by_hand = "" if adjust.is_default(adj) else "; adjusted by hand"
    try:
        if it.get("develop"):
            if final is None:
                raise RuntimeError(note)
            rel = _dest_rel(it["rel_path"], keep_ext=False)
            _develop_raw(src, root / rel, final, _raw_preview(root, it),
                         it["exposure_comp"], _gains_for(it, adj), adj)
            return rel, note + by_hand, "developed", None
        if it["kind"] == "raw":
            gains = _gains_for(it, adj)
            changed = gains is not None or not adjust.tone_neutral(adj)
            rel = _dest_rel(it["rel_path"], keep_ext=False, changed=changed)
            if uses_engine(it, adj):
                _engine_jpeg(root, root / rel, it, gains, adj)
                why = worth_engine(it, adj) if it.get("mode") == "auto" else None
                note = (f"converted by RawTherapee{f' ({why})' if why else ''}; "
                        + (note + by_hand if changed else "colour left as shot"))
                return rel, note, "engine", None
            _camera_jpeg(src, root / rel, it, gains, adj)
            if changed:
                note += by_hand
            elif final is not None:
                note = "already neutral, camera's JPEG used as it is"
            return rel, note, "camera", None
        if _gains_for(it, adj) is None and adjust.tone_neutral(adj):
            rel = _dest_rel(it["rel_path"], keep_ext=True)
            (root / rel).parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src, root / rel)
            if final is not None:
                note = "already neutral, copied unchanged"
            return rel, note, "copied", None
        rel = _dest_rel(it["rel_path"], keep_ext=False)
        kept_hdr = _correct_image(src, root / rel, _gains_for(it, adj), adj)
        return (rel, note.removesuffix(", copied unchanged") + by_hand + ("; HDR kept" if kept_hdr else ""),
                "corrected", None)
    except Exception as e:  # noqa: BLE001
        return None, None, None, e


def run(conn, root: Path, strength: float = AWB_STRENGTH, force: bool = False,
        progress=None, raw_source: str | None = None) -> dict:
    source = chosen_source(conn, raw_source)
    items = _mark_sources(root, _candidates(conn), source, own_sources(conn))
    videos, clips = _kept_videos(conn, root)
    if source in ("engine", "auto") and rawengine.find() is None:
        print("  RawTherapee is not installed: using the camera's JPEG inside each RAW")
    stats = {"shots": len(items), "developed": 0, "camera": 0, "engine": 0, "corrected": 0,
             "copied": 0,
             "skipped": 0, "failed": 0, "videos": len(videos), "videos_copied": 0,
             "videos_skipped": 0, "live_clips": len(clips), "live_removed": 0}
    rows = {r["file_id"]: r for r in conn.execute("SELECT file_id, out_path, adj, gain_r, gain_b FROM fixes")}
    done = {fid: r["out_path"] for fid, r in rows.items()}
    done_adj = {fid: r["adj"] or "" for fid, r in rows.items()}
    adjs = adjust.load(conn)
    total = len(items) * 2 + len(videos)
    step = 0

    def tick():
        nonlocal step
        step += 1
        if progress:
            progress(step, total)

    # Pass 1: estimate every photo's correction, several photos at once.
    todo = []
    for it in items:
        out = done.get(it["id"])
        it["adj"] = adjs.get(it["id"], adjust.DEFAULT)
        # With "auto", whether a copy is still made the right way is judged from
        # the white balance it was written with.
        it["was"] = _was(rows.get(it["id"]))
        # Done already, and not adjusted by hand since.
        if (not force and out and (root / out).exists()
                and done_adj.get(it["id"], "") == _sig(it, it["adj"])):
            it["skip"] = True
            tick()
        else:
            todo.append(it)

    def estimated(it, found):
        it["est"], it["note"], it["base"], it["skin"] = found
        if it["est"] is None and it["note"].startswith("unreadable: "):
            it["error"] = True
        tick()

    parallel.for_each(lambda it: _estimate_safe(root, it, strength), todo, estimated)

    # Scene consistency. Skipped photos take no part; they were settled last run.
    for scene in _scenes(todo):
        _settle(scene)

    # Pass 2: write the outputs. The pictures are made on several cores at once;
    # what was written is recorded here, on this thread only. Converting a RAW
    # at full size (RawTherapee, or the built-in converter) needs much memory,
    # so those go last, as many at once as this computer's memory holds.
    for it in items:
        if it.get("skip"):
            stats["skipped"] += 1
            tick()
    for it in todo:
        if it.get("error"):
            stats["failed"] += 1
            print(f"\n  failed: {it['rel_path']} ({it['note']})")
            tick()
    ready = [it for it in todo if not it.get("error")]
    heavy = [it for it in ready if it.get("develop") or (it["kind"] == "raw" and uses_engine(it, it["adj"]))]
    heavy_ids = {it["id"] for it in heavy}
    light = [it for it in ready if it["id"] not in heavy_ids]
    made: dict[int, str] = {}

    def written(it, res):
        rel, note, kind, err = res
        if err is not None:
            stats["failed"] += 1
            print(f"\n  failed: {it['rel_path']} ({err})")
        else:
            from photofocus import explain
            adj, final = it["adj"], it.get("final")
            stats[kind] += 1
            code, facts = wb_reason(it, adj)
            explain.record(conn, it["id"], "wb", code, **facts)
            if it["kind"] == "raw":
                code, facts = source_reason(conn, it, adj)
                explain.record(conn, it["id"], "source", code, **facts)
            conn.execute(
                "INSERT OR REPLACE INTO fixes (file_id, out_path, gain_r, gain_b, note, "
                "fixed_at, adj) VALUES (?,?,?,?,?,?,?)",
                (it["id"], rel, math.exp(final[0]) if final else None,
                 math.exp(final[1]) if final else None, note, time.time(), _sig(it, adj)),
            )
            conn.commit()
            made[it["id"]] = rel
        tick()

    parallel.for_each(lambda it: _write_one(root, it), light, written)
    parallel.for_each(lambda it: _write_one(root, it), heavy, written, each_gb=ENGINE_GB)

    # A redo can change the output name; don't leave the old copy behind. Done
    # once everything is written, so a name another photo has just taken over
    # (photos numbered again) is never removed.
    taken = set(made.values())
    for fid, rel in made.items():
        old = done.get(fid)
        if old and old != rel and old not in taken and old.startswith(FIXED_DIRNAME + "/"):
            (root / old).unlink(missing_ok=True)

    # Videos are copied as they are, so _fixed/ holds everything worth uploading.
    # A few at once: the disk, not the processor, is what they wait for.
    def copy_video(v):
        src = root / v["rel_path"]
        dest = root / FIXED_DIRNAME / v["rel_path"]
        try:
            if dest.exists() and dest.stat().st_size == src.stat().st_size:
                return "videos_skipped", None
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src, dest)
            return "videos_copied", None
        except OSError as e:
            return "failed", e

    def copied(v, res):
        kind, err = res
        stats[kind] += 1
        if err is not None:
            print(f"\n  failed: {v['rel_path']} ({err})")
        tick()

    parallel.for_each(copy_video, videos, copied, limit=_COPIES_AT_ONCE)

    # A clip copied here by an earlier run is taken out again. Only an exact
    # copy goes, and the clip itself is still in the original folder.
    for v in clips:
        src, dest = root / v["rel_path"], root / FIXED_DIRNAME / v["rel_path"]
        try:
            if dest.is_file() and dest.stat().st_size == src.stat().st_size:
                dest.unlink()
                stats["live_removed"] += 1
        except OSError:
            pass

    # A photo that was kept when its copy was written, and has been set aside
    # since (a pick changed in the app), must not stay in the upload set. Only
    # the copy this tool wrote goes; the photo itself is untouched.
    kept = {it["id"] for it in items}
    stats["stale_removed"] = 0
    for r in conn.execute("SELECT file_id, out_path FROM fixes").fetchall():
        if r["file_id"] in kept or not r["out_path"].startswith(FIXED_DIRNAME + "/"):
            continue
        try:
            (root / r["out_path"]).unlink(missing_ok=True)
        except OSError:
            continue
        conn.execute("DELETE FROM fixes WHERE file_id=?", (r["file_id"],))
        stats["stale_removed"] += 1
    conn.commit()
    for p in _orphans(conn, root) + _stale_videos(conn, root):
        try:
            p.unlink()
            stats["stale_removed"] += 1
        except OSError:
            pass
    return stats
