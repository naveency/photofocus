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
import threading
from pathlib import Path

import numpy as np
from PIL import Image

from photofocus import adjust, db, fix, imaging, level, parallel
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
_BURST = 3.0         # seconds: frames no further apart than this share their shadows
# Photos read at once by "Auto adjust all". Each reads its faces and the
# people in it with models of its own (stance.py), which spread one photo's
# work over several cores themselves, as in pick.py.
_AT_ONCE = 8


def _linear(v: float) -> float:
    return v / 12.92 if v <= 0.04045 else ((v + 0.055) / 1.055) ** 2.4


def tone(im: Image.Image, faces: float | None = None, why: dict | None = None) -> dict:
    """{"exposure", "contrast", "highlights", "shadows"} for a picture that is
    already white balanced.

    `faces` is how bright the faces in it are, when it has any. The faces are
    what such a photo is of: one whose faces are well lit is not darkened for
    a bright wall behind them, nor brightened for a dark one.

    `why`, when given, is filled with {topic: (code, figures)}: what each value
    was decided on, for explain.py."""
    why = {} if why is None else why
    rgb = im.convert("RGB")
    rgb.thumbnail((256, 256))
    small = rgb.convert("L")
    lum = np.asarray(small, dtype=np.float64) / 255.0
    low, mid, high = (float(v) for v in np.percentile(lum, (1, 50, 99)))
    ev = 0.0
    ex = {"mid": round(mid, 3), "faces": None if faces is None else round(faces, 3)}
    code = "normal"
    if mid < _DARK and mid > 0.01:
        code = "dark"
        # The gain that, through the shoulder exposure uses, lands the middle on the mark.
        a, t = _linear(mid), _linear(_MID)
        ev = math.log2(t * (1 - a) / (a * (1 - t))) * _PART
        if high > 0.95:
            ev *= 0.5      # bright parts already at the top: a dark scene with lights in it
            ex["halved"] = True
        if ev > _MAX_UP:
            ex["capped"] = True
        ev = min(_MAX_UP, ev)
    elif mid > _BRIGHT and float((lum > 0.97).mean()) > 0.05:
        code = "bright"
        ev = max(-_MAX_DOWN, math.log2(_linear(0.55) / _linear(mid)) * _PART)
    if faces is not None and ev < 0 and faces < _FACE_BRIGHT:
        ev, code = 0.0, "bright_faces"
    if faces is not None and ev > 0:
        if faces >= _FACE_DARK:
            ev, code = 0.0, "dark_faces_lit"
        else:
            cap = math.log2(_linear(_FACE_LIT) / _linear(max(faces, 0.02)))
            if cap < ev:
                ev, ex["faces_capped"] = cap, True
                ex.pop("capped", None)
    if abs(ev) < _LEAST_EV and code in ("dark", "bright"):
        code = "small"
    ev = round(ev * 20) / 20 if abs(ev) >= _LEAST_EV else 0.0
    why["exposure"] = (code, ex)
    if ev:
        lut = np.array(adjust._tone_lut(adjust.DEFAULT | {"exposure": ev})) / 255.0
        low, high = float(lut[round(low * 255)]), float(lut[round(high * 255)])
    span = high - low
    contrast = min(_MAX_CONTRAST, _FLAT - span) if span <= _FLAT - _LEAST_CONTRAST else 0.0
    contrast = round(contrast * 50) / 50
    why["contrast"] = ("flat" if contrast else "normal", {"low": round(low, 3), "high": round(high, 3)})
    hl, sh = _regions(rgb, faces, ev, contrast, why)
    return {"exposure": ev, "contrast": contrast, "highlights": hl, "shadows": sh}


def _regions(rgb: Image.Image, faces: float | None, ev: float, contrast: float,
             why: dict | None = None) -> tuple[float, float]:
    """Highlights and shadows for a small picture, judged as it will look
    after the exposure and contrast found for it."""
    why = {} if why is None else why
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
    whole = hl
    hl *= min(1.0, max(0.0, (top - _WHITE_FROM) / (_WHITE_FULL - _WHITE_FROM)))
    sh = 0.0
    lit = None
    if faces is not None:
        lit = float(curve[round(min(1.0, faces) * 255)]) if curve is not None else faces
        sh = min(_MAX_SHADOWS, max(0.0, (_SHADOW_FACE - lit) * _SHADOW_SLOPE))
    def keep(v):
        return round(v * 20) / 20 if abs(v) >= _LEAST_REGION else 0.0
    hl, sh = keep(hl), keep(sh)
    why["highlights"] = ("bright_area" if hl else "not_white" if keep(whole) else "little",
                         {"share": round(bright, 3), "top": round(top, 3)})
    why["shadows"] = ("dim_faces" if sh else "no_faces" if lit is None else "faces_lit",
                      {} if lit is None else {"face": round(lit, 3)})
    return hl, sh


def angle(conn, root: Path, file_id: int) -> float | None:
    """The leveling suggestion for one photo, from the picture as shot, turned
    the way the user has turned it: what stands upright is judged that way up."""
    return angle_why(conn, root, file_id)[0]


def angle_why(conn, root: Path, file_id: int) -> tuple[float | None, str]:
    """The leveling suggestion and what it was judged by (level.suggest_why)."""
    row = conn.execute(
        "SELECT f.id, f.rel_path, f.kind, s.orientation FROM files f "
        "LEFT JOIN settings s ON s.file_id=f.id WHERE f.id=?", (file_id,)).fetchone()
    if row is None or row["kind"] == "video":
        return None, "nothing"
    rel = imaging.thumb_rel(root, row["id"], row["rel_path"], row["kind"], row["orientation"],
                            edge=2048, folder="view")
    if rel is None:
        return None, "nothing"
    with Image.open(root / DB_DIRNAME / rel) as im:
        return level.suggest_why(adjust.turned(im, adjust.load(conn).get(file_id)))


def _tone_of(conn, root: Path, file_id: int, current: dict, why: dict | None = None) -> dict | None:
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
    return tone(res[0], faces, why)


def _shadows_for(faces: float, ev: float, contrast: float) -> tuple[float, float]:
    """(the shadows value, how bright the faces are after this exposure and
    contrast) for faces of the given brightness: the rule of `_regions`."""
    curve = adjust._tone_curve(adjust.DEFAULT | {"exposure": ev, "contrast": contrast}, 256)
    lit = float(curve[round(min(1.0, faces) * 255)]) if curve is not None else faces
    sh = min(_MAX_SHADOWS, max(0.0, (_SHADOW_FACE - lit) * _SHADOW_SLOPE))
    return (round(sh * 20) / 20 if sh >= _LEAST_REGION else 0.0), lit


def _for_faces(ev: float, faces: float | None, own: float) -> float:
    """The exposure a scene shares, as far as this photo's own faces allow it
    (`own` is the exposure the photo would have got by itself).

    Shots of a scene get one value so they match, but a scene is a stretch of
    time, not one subject: the rule `tone` holds a photo to (faces are not
    lifted past well lit, nor darkened when they are not bright) holds for the
    scene's value too. Flash photos of different people, taken a minute
    apart, are the case: one has a dark face, the next a face lit white."""
    if faces is None:
        return ev
    if ev > 0:
        cap = round(max(0.0, math.log2(_linear(_FACE_LIT) / _linear(max(faces, 0.02)))) * 20) / 20
        cap = max(cap, min(own, ev))   # what `tone` gave this photo itself already allows for its faces
        if cap < ev:
            return cap if cap >= _LEAST_EV else 0.0
    elif ev < 0 and faces < _FACE_BRIGHT:
        return 0.0
    return ev


def _record(conn, file_id: int, why: dict, own: dict, applied: dict, before: dict, scene_n: int) -> None:
    """Keep why auto adjust set each of a photo's tone values (explain.py):
    the figures it went by, its own value, the value it got (the scene's
    middle one, when it is one of several), and what it was before."""
    from photofocus import explain

    before = adjust.normalise(before)
    for topic in explain.TONE:
        code, facts = why.get(topic, ("normal", {}))
        mine, got = own.get(topic, 0.0), applied.get(topic, 0.0)
        explain.record(conn, file_id, topic, code, **facts, own=mine, value=got, before=before[topic],
                       scene_n=scene_n, from_scene=topic != "angle" and abs(mine - got) > 1e-4)


def suggest(conn, root: Path, file_id: int) -> dict | None:
    """{"exposure", "contrast", "highlights", "shadows", "angle"} for one kept photo, or None when it
    cannot be read. `angle` is 0 when there is nothing to level by.

    Why each value was chosen is kept with the photo; the panel shows it once
    the photo holds those values (the editor puts them on its sliders)."""
    current = adjust.load(conn).get(file_id, adjust.DEFAULT)
    why: dict = {}
    found = _tone_of(conn, root, file_id, current, why)
    if found is None:
        return None
    turn, basis = angle_why(conn, root, file_id)
    why["angle"] = ("tilted" if turn else "none", {"basis": basis})
    found = found | {"angle": turn or 0.0}
    _record(conn, file_id, why, found, found, current, 1)
    conn.commit()
    return found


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

    Exposure, contrast and highlights are worked out per photo and then
    evened out across each scene (the middle value of its photos), so that
    shots taken together do not come out one brighter than the next. Shadows
    are each photo's own, for its faces.
    Leveling is each photo's own."""
    held, now = _load(conn), adjust.load(conn)
    scenes = fix._scenes(fix._candidates(conn))
    todo = sum(len(s) for s in scenes)
    stats = {"photos": todo, "changed": 0, "unchanged": 0, "by_hand": 0, "failed": 0, "levelled": 0}
    n = 0

    # What to work out, and from which adjustment, is decided here; the pictures
    # are then read on several cores at once (parallel.py).
    jobs = []   # (scene number, file id, the adjustment to start from)
    for k, scene in enumerate(scenes):
        for it in scene:
            fid = it["id"]
            mine = now.get(fid)
            ours = fid in held and mine is not None and _same(mine, held[fid]["applied"])
            # Turning a photo the right way up is not an adjustment of its tone:
            # such a photo is still auto adjusted, and stays turned.
            only_turned = mine is not None and adjust.is_default(mine | {"turn": 0.0})
            if mine is not None and not ours and not only_turned:
                stats["by_hand"] += 1          # the user's own work is left alone
                n += 1
            else:
                jobs.append((k, fid, held[fid]["before"] if ours or (mine is None and fid in held) else mine))
    if progress:
        progress(n, todo)

    # A connection to the index cannot be shared between threads: each worker
    # opens its own, and only reads. Everything is written below, on this thread.
    local, opened, lock = threading.local(), [], threading.Lock()

    def reader():
        c = getattr(local, "conn", None)
        if c is None:
            c = local.conn = db.connect(root, handed_over=True)
            with lock:
                opened.append(c)
        return c

    def work(job):
        _k, fid, start = job
        try:
            c = reader()
            why: dict = {}
            t = _tone_of(c, root, fid, adjust.normalise(start), why)
            if t is None:
                return None
            turn, basis = angle_why(c, root, fid)
            why["angle"] = ("tilted" if turn else "none", {"basis": basis})
            return t | {"angle": turn or 0.0, "before": start, "why": why}
        except Exception:  # noqa: BLE001 - one unreadable photo must not stop the rest
            return None

    found_in: dict[int, dict[int, dict]] = {}

    def done(job, res):
        nonlocal n
        k, fid, _start = job
        if res is None:
            stats["failed"] += 1
        else:
            found_in.setdefault(k, {})[fid] = res
        n += 1
        if progress:
            progress(n, todo)

    try:
        parallel.for_each(work, jobs, done, limit=_AT_ONCE)
    finally:
        for c in opened:
            c.close()

    for number in range(len(scenes)):
        found = found_in.get(number, {})
        if not found:
            continue
        ev = statistics.median(f["exposure"] for f in found.values())
        contrast = statistics.median(f["contrast"] for f in found.values())
        # The middle of two values can fall below what is worth a change.
        hl = statistics.median(f["highlights"] for f in found.values())
        hl = hl if abs(hl) >= _LEAST_REGION else 0.0
        shared, contrast = round(ev * 20) / 20, round(contrast * 50) / 50
        for fid, f in found.items():
            code, facts = f["why"].get("exposure", ("normal", {}))
            mine = f["ev"] = _for_faces(shared, facts.get("faces"), f["exposure"])
            if mine != shared:   # said in the Why panel (explain.py)
                f["why"]["exposure"] = (code, facts | {"scene_value": shared})
            # Shadows are not the scene's: they are for a photo's faces, and
            # a scene is a stretch of time (22 different shots in one living
            # room), where the faces that need a lift were outvoted by those
            # that do not. They are judged at the exposure and contrast the
            # photo ends up with, the scene's.
            faces = facts.get("faces")
            if faces is not None and (mine != f["exposure"] or contrast != f["contrast"]):
                f["shadows"], lit = _shadows_for(faces, mine, contrast)
                f["why"]["shadows"] = ("dim_faces" if f["shadows"] else "faces_lit", {"face": round(lit, 3)})
            f["sh"] = f["shadows"]
        # Only frames of one burst share their shadows: the same people in the
        # same light, where a face is found in one frame and missed in the
        # next (turned away, blurred), or another face is the one measured.
        # The middle value of the frames with faces goes to all of them.
        burst: list[int] = []
        for it in sorted((it for it in scenes[number] if it["id"] in found), key=lambda it: it.get("t") or 0.0) + [None]:
            if it is not None and it.get("t") and (not burst or it["t"] - last <= _BURST):
                burst.append(it["id"])
                last = it["t"]
                continue
            faced = [found[i]["shadows"] for i in burst if found[i]["why"].get("shadows", ("",))[0] != "no_faces"]
            if len(burst) > 1 and faced:
                sh = round(statistics.median(faced) * 20) / 20
                sh = sh if sh >= _LEAST_REGION else 0.0
                for i in burst:
                    code, facts = found[i]["why"].get("shadows", ("no_faces", {}))
                    found[i]["sh"] = sh
                    found[i]["why"]["shadows"] = (code, facts | {"burst_n": len(burst)})
            burst = [it["id"]] if it is not None and it.get("t") else []
            last = it["t"] if burst else 0.0
        for fid, f in found.items():
            new = adjust.normalise(adjust.normalise(f["before"]) | {
                "exposure": f["ev"], "contrast": contrast,
                "highlights": round(hl * 20) / 20, "shadows": f["sh"], "angle": f["angle"]})
            adjust.save(conn, [fid], new)
            _record(conn, fid, f["why"], f, new, f["before"], len(found))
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
    from photofocus import explain

    held, now = _load(conn), adjust.load(conn)
    stats = {"restored": 0, "kept": 0}
    for fid, rec in held.items():
        if fid in now and _same(now[fid], rec["applied"]):
            adjust.save(conn, [fid], rec["before"])
            stats["restored"] += 1
        elif fid in now:
            stats["kept"] += 1
    # What auto adjust decided no longer holds; a photo changed by hand since
    # is explained by its own values.
    explain.forget(conn, explain.TONE)
    conn.commit()
    db.set_option(conn, OPTION, None)
    return stats
