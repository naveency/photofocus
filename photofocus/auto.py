"""Auto adjust: exposure, contrast, highlights, shadows and leveling worked
out from the picture.

White balance is automatic already (fix.py). This does the rest of what a first
pass over a shoot usually needs, for one photo or for every kept photo:

  exposure   a picture whose middle is clearly dark is brought towards a
             normal mid-tone, part of the way and never more than 0.7 stop;
             faces that are lit well enough already stop it
  contrast   a flat picture, whose darkest and brightest parts sit close
             together, gets some
  highlights brought down when much of the picture is bright surroundings
             (a window, a white kitchen, a lit screen), more the more of it
             there is
  shadows    lifted only when the faces are still darker than well lit after
             exposure: dark clothes and dark rooms are left as dark as they are
  angle      the leveling suggestion of level.py

Warmth, tint, saturation and the white-balance amount are left as they are.

Nothing here is final: the result is an ordinary adjustment the user can change
or reset in the editor. What a photo's adjustment was before, and what auto
adjust set, is remembered in the folder, so that `undo` puts back every photo
the user has not touched since."""

from __future__ import annotations

import json
import math
import statistics
from pathlib import Path

import numpy as np
from PIL import Image

from photofocus import adjust, db, fix, imaging, level
from photofocus.db import DB_DIRNAME

OPTION = "auto_adjust"   # {file_id: {"before": adjustment or null, "applied": adjustment}}

# Brightening is held back: the camera's meter has already exposed the shot,
# and a dark middle is as often dark clothes or a dark wall as a dark picture.
_MID = 0.40          # where a picture that was too dark is brought towards, 0 black .. 1 white
_DARK, _BRIGHT = 0.30, 0.66   # a middle outside these is worth correcting
_PART = 0.6          # how much of the way to go: the scene may be meant to be dark or bright
_MAX_UP, _MAX_DOWN = 0.7, 0.5   # stops
_LEAST_EV, _LEAST_CONTRAST = 0.2, 0.1   # smaller changes are not worth saving a photo again for
_FACE_BRIGHT = 0.55  # faces darker than this are not darkened further
_FACE_DARK = 0.35    # only faces darker than this are brightened (skin of any tone, well lit, is above it)
_FACE_LIT = 0.42     # ... and never beyond this
_FLAT = 0.75         # the darkest and brightest parts are normally at least this far apart
_MAX_CONTRAST = 0.3
_BRIGHT_AREA = 0.8   # surroundings this light count as a bright area
_HL_FROM, _HL_SLOPE, _MAX_HL = 0.08, 1.6, 0.5   # highlights: share of bright area it starts at, how fast, at most
_WHITE_FROM, _WHITE_FULL = 0.90, 0.95   # how near white the brightest parts must come for highlights
_SHADOW_FACE = 0.40  # faces darker than this, after exposure, get their shadows lifted ...
_SHADOW_SLOPE, _MAX_SHADOWS = 5.0, 0.5   # ... by this much per unit they fall short, at most
_LEAST_REGION = 0.1  # smaller highlights or shadows are not worth it


def _linear(v: float) -> float:
    return v / 12.92 if v <= 0.04045 else ((v + 0.055) / 1.055) ** 2.4


def tone(im: Image.Image, faces: float | None = None) -> dict:
    """{"exposure", "contrast", "highlights", "shadows"} for a picture that is
    already white balanced.

    `faces` is how bright the faces in it are, when it has any. The faces are
    what such a photo is of: one whose faces are well lit is not darkened for
    a bright wall behind them, nor brightened for a dark one."""
    rgb = im.convert("RGB")
    rgb.thumbnail((256, 256))
    small = rgb.convert("L")
    lum = np.asarray(small, dtype=np.float64) / 255.0
    low, mid, high = (float(v) for v in np.percentile(lum, (1, 50, 99)))
    ev = 0.0
    if mid < _DARK and mid > 0.01:
        # The gain that, through the shoulder exposure uses, lands the middle on the mark.
        a, t = _linear(mid), _linear(_MID)
        ev = math.log2(t * (1 - a) / (a * (1 - t))) * _PART
        if high > 0.95:
            ev *= 0.5      # bright parts already at the top: a dark scene with lights in it
        ev = min(_MAX_UP, ev)
    elif mid > _BRIGHT and float((lum > 0.97).mean()) > 0.05:
        ev = max(-_MAX_DOWN, math.log2(_linear(0.55) / _linear(mid)) * _PART)
    if faces is not None and ev < 0 and faces < _FACE_BRIGHT:
        ev = 0.0
    if faces is not None and ev > 0:
        ev = 0.0 if faces >= _FACE_DARK else min(ev, math.log2(_linear(_FACE_LIT) / _linear(max(faces, 0.02))))
    ev = round(ev * 20) / 20 if abs(ev) >= _LEAST_EV else 0.0
    if ev:
        lut = np.array(adjust._tone_lut(adjust.DEFAULT | {"exposure": ev})) / 255.0
        low, high = float(lut[round(low * 255)]), float(lut[round(high * 255)])
    span = high - low
    contrast = min(_MAX_CONTRAST, _FLAT - span) if span <= _FLAT - _LEAST_CONTRAST else 0.0
    contrast = round(contrast * 50) / 50
    hl, sh = _regions(rgb, faces, ev, contrast)
    return {"exposure": ev, "contrast": contrast, "highlights": hl, "shadows": sh}


def _regions(rgb: Image.Image, faces: float | None, ev: float, contrast: float) -> tuple[float, float]:
    """Highlights and shadows for a small picture, judged as it will look
    after the exposure and contrast found for it."""
    curve = adjust._tone_curve(adjust.DEFAULT | {"exposure": ev, "contrast": contrast}, 256)
    a = np.asarray(rgb)
    if curve is not None:
        a = np.round(curve * 255.0).astype(np.uint8)[a]
    bright = float((adjust._surroundings(a, 255.0) > _BRIGHT_AREA).mean())
    hl = -min(_MAX_HL, max(0.0, (bright - _HL_FROM) * _HL_SLOPE))
    # Only bright parts that reach white have anything to bring back. A light
    # picture whose brightest parts stop short of it (a faded print, a soft
    # phone shot) would only turn grey.
    top = float(np.percentile(a.mean(axis=2), 99)) / 255.0
    hl *= min(1.0, max(0.0, (top - _WHITE_FROM) / (_WHITE_FULL - _WHITE_FROM)))
    sh = 0.0
    if faces is not None:
        lit = float(curve[round(min(1.0, faces) * 255)]) if curve is not None else faces
        sh = min(_MAX_SHADOWS, max(0.0, (_SHADOW_FACE - lit) * _SHADOW_SLOPE))
    def keep(v):
        return round(v * 20) / 20 if abs(v) >= _LEAST_REGION else 0.0
    return keep(hl), keep(sh)


def angle(conn, root: Path, file_id: int) -> float | None:
    """The leveling suggestion for one photo, from the picture as shot, turned
    the way the user has turned it: what stands upright is judged that way up."""
    row = conn.execute(
        "SELECT f.id, f.rel_path, f.kind, s.orientation FROM files f "
        "LEFT JOIN settings s ON s.file_id=f.id WHERE f.id=?", (file_id,)).fetchone()
    if row is None or row["kind"] == "video":
        return None
    rel = imaging.thumb_rel(root, row["id"], row["rel_path"], row["kind"], row["orientation"],
                            edge=2048, folder="view")
    if rel is None:
        return None
    with Image.open(root / DB_DIRNAME / rel) as im:
        return level.suggest(adjust.turned(im, adjust.load(conn).get(file_id)))


def _tone_of(conn, root: Path, file_id: int, current: dict) -> dict | None:
    """Tone for one kept photo, read from it as it looks with its white balance
    (and the user's warmth and tint) but no tone change yet."""
    base = current | {"exposure": 0.0, "contrast": 0.0, "highlights": 0.0, "shadows": 0.0, "angle": 0.0}
    res = fix.render(conn, root, file_id, base, edge=1024)
    if res is None:
        return None
    try:
        from photofocus import stance
        faces = stance.face_light(res[0])
    except Exception:  # noqa: BLE001 - no face model: the whole picture is judged
        faces = None
    return tone(res[0], faces)


def suggest(conn, root: Path, file_id: int) -> dict | None:
    """{"exposure", "contrast", "highlights", "shadows", "angle"} for one kept photo, or None when it
    cannot be read. `angle` is 0 when there is nothing to level by."""
    current = adjust.load(conn).get(file_id, adjust.DEFAULT)
    found = _tone_of(conn, root, file_id, current)
    if found is None:
        return None
    return found | {"angle": angle(conn, root, file_id) or 0.0}


def _load(conn) -> dict[int, dict]:
    try:
        return {int(k): v for k, v in json.loads(db.get_option(conn, OPTION) or "{}").items()}
    except ValueError:
        return {}


def _same(a: dict | None, b: dict | None) -> bool:
    return adjust.sig(adjust.normalise(a)) == adjust.sig(adjust.normalise(b))


def applied(conn) -> set[int]:
    """The photos whose adjustment is still exactly what auto adjust set."""
    now = adjust.load(conn)
    return {fid for fid, rec in _load(conn).items()
            if fid in now and _same(now[fid], rec["applied"])}


def run(conn, root: Path, progress=None) -> dict:
    """Auto adjust every kept photo the user has not adjusted themselves.

    Exposure, contrast, highlights and shadows are worked out per photo and
    then evened out across each scene (the middle value of its photos), so
    that shots taken together do not come out one brighter than the next.
    Leveling is each photo's own."""
    held, now = _load(conn), adjust.load(conn)
    scenes = fix._scenes(fix._candidates(conn))
    todo = sum(len(s) for s in scenes)
    stats = {"photos": todo, "changed": 0, "unchanged": 0, "by_hand": 0, "failed": 0, "levelled": 0}
    n = 0
    for scene in scenes:
        found: dict[int, dict] = {}
        for it in scene:
            fid = it["id"]
            n += 1
            mine = now.get(fid)
            ours = fid in held and mine is not None and _same(mine, held[fid]["applied"])
            # Turning a photo the right way up is not an adjustment of its tone:
            # such a photo is still auto adjusted, and stays turned.
            only_turned = mine is not None and adjust.is_default(mine | {"turn": 0.0})
            if mine is not None and not ours and not only_turned:
                stats["by_hand"] += 1          # the user's own work is left alone
            else:
                try:
                    start = held[fid]["before"] if ours or (mine is None and fid in held) else mine
                    t = _tone_of(conn, root, fid, adjust.normalise(start))
                    if t is None:
                        stats["failed"] += 1
                    else:
                        found[fid] = t | {"angle": angle(conn, root, fid) or 0.0, "before": start}
                except Exception:  # noqa: BLE001 - one unreadable photo must not stop the rest
                    stats["failed"] += 1
            if progress:
                progress(n, todo)
        if not found:
            continue
        ev = statistics.median(f["exposure"] for f in found.values())
        contrast = statistics.median(f["contrast"] for f in found.values())
        # The middle of two values can fall below what is worth a change.
        hl, sh = (statistics.median(f[k] for f in found.values()) for k in ("highlights", "shadows"))
        hl, sh = (v if abs(v) >= _LEAST_REGION else 0.0 for v in (hl, sh))
        for fid, f in found.items():
            new = adjust.normalise(adjust.normalise(f["before"]) | {
                "exposure": round(ev * 20) / 20, "contrast": round(contrast * 50) / 50,
                "highlights": round(hl * 20) / 20, "shadows": round(sh * 20) / 20, "angle": f["angle"]})
            adjust.save(conn, [fid], new)
            if adjust.is_default(new):
                held.pop(fid, None)
                stats["unchanged"] += 1
            else:
                held[fid] = {"before": f["before"], "applied": new}
                stats["changed"] += 1
                stats["levelled"] += 1 if abs(new["angle"]) >= 1e-6 else 0
    db.set_option(conn, OPTION, json.dumps(held))
    return stats


def undo(conn) -> dict:
    """Put back the adjustment each auto-adjusted photo had before. A photo the
    user has changed since keeps what they set."""
    held, now = _load(conn), adjust.load(conn)
    stats = {"restored": 0, "kept": 0}
    for fid, rec in held.items():
        if fid in now and _same(now[fid], rec["applied"]):
            adjust.save(conn, [fid], rec["before"])
            stats["restored"] += 1
        elif fid in now:
            stats["kept"] += 1
    db.set_option(conn, OPTION, None)
    return stats
