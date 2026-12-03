"""Auto adjust: exposure, contrast, highlights, shadows, faces and leveling
worked out from the picture.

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
  faces      brightened by themselves when they are still in shade after all
             of that: people small in a bright scene, whom neither exposure
             nor shadows reaches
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
_FACE_BRIGHT = 0.65  # faces darker than this are not darkened further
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
# Faces: what is left to do for them once exposure, contrast and shadows are
# set. Judged on the lightest main face, like a backlit picture: when one face
# is well lit the light is fine, and darker faces are darker skin.
_FACES_DIM = 0.36    # the lightest face darker than this, after the rest, has the faces brightened ...
_FACES_FULL = 0.30   # ... a little just below it and in full from here down (no jump between two like frames) ...
_MAX_FACES = 1.0     # ... part of the way to well lit, by this many stops at most
_FACES_CLEAR = 0.45  # a frame whose lightest face is this light takes no lift from its burst
# Backlit: every main face in shade while the picture around is clearly lighter
# (a window, a white wall, the sky or a sunny field behind). Shadows alone hardly
# reach such faces, since what surrounds them is not dark, so exposure lifts the
# lightest face part of the way to well lit and highlights hold the background.
_BACKLIT_GAP = 0.12  # the picture's middle at least this much lighter than the lightest face
_FILL_HOLD = 0.6     # highlights brought down by this much of the exposure lift
_FILL_FACE = 0.07    # the biggest face at least this wide, as a share of the long side: a photo of people, not a scene with people far off in it
_BURST = 3.0         # seconds: frames no further apart than this share their shadows
# Photos read at once by "Auto adjust all". Each reads its faces and the
# people in it with models of its own (stance.py), which spread one photo's
# work over several cores themselves, as in pick.py.
_AT_ONCE = 8


def _linear(v: float) -> float:
    return v / 12.92 if v <= 0.04045 else ((v + 0.055) / 1.055) ** 2.4


def _encoded(v: float) -> float:
    return v * 12.92 if v <= 0.0031308 else 1.055 * v ** (1 / 2.4) - 0.055


def _faces_for(top: float, ev: float, contrast: float, sh: float) -> tuple[float, float]:
    """(the faces value, how bright the lightest face is after this exposure,
    contrast and shadows) for a picture whose lightest main face is at `top`."""
    curve = adjust._tone_curve(adjust.DEFAULT | {"exposure": ev, "contrast": contrast}, 256)
    lit = float(curve[round(min(1.0, top) * 255)]) if curve is not None else top
    if sh:
        # What shadows do to a face whose surroundings are about as dark as it is.
        g = 2.0 ** float(adjust.region_stops(np.array([lit], dtype=np.float32), 0.0, sh)[0])
        a = _linear(lit)
        lit = _encoded(a * g / (1.0 + (g - 1.0) * a))
    if lit >= _FACES_DIM:
        return 0.0, lit
    stops = min(_MAX_FACES, math.log2(_linear(_FACE_LIT) / _linear(max(lit, 0.02))) * _PART)
    stops *= min(1.0, (_FACES_DIM - lit) / (_FACES_DIM - _FACES_FULL))
    v = round(stops / adjust._FACE_STOPS * 20) / 20
    return (v if v >= _LEAST_REGION else 0.0), lit


def fill_for(top: float, mid: float, size: float = 1.0) -> float:
    """The exposure lift for a backlit picture whose lightest main face is at
    `top` and whose middle is at `mid`, or 0 when it is not backlit. Judged on
    the lightest face: when any face is well lit, the light is fine and darker
    faces are darker skin."""
    if top >= _FACE_DARK or mid < _DARK or mid - top < _BACKLIT_GAP or size < _FILL_FACE:
        return 0.0
    ev = min(_MAX_UP, math.log2(_linear(_FACE_LIT) / _linear(max(top, 0.02))) * _PART)
    return round(ev * 20) / 20 if ev >= _LEAST_EV else 0.0


def hold_for(fill: float) -> float:
    """The highlights that keep a bright background where it was under this lift."""
    return -round(min(_MAX_HL, fill * _FILL_HOLD) * 20) / 20 if fill else 0.0


def tone(im: Image.Image, faces: float | None = None, why: dict | None = None,
         top: float | None = None, size: float | None = None) -> dict:
    """{"exposure", "contrast", "highlights", "shadows", "faces"} for a picture
    that is already white balanced.

    `faces` is how bright the faces in it are, when it has any (the middle
    face), and `top` how bright the lightest of them is. The faces are what
    such a photo is of: one whose faces are well lit is not darkened for a
    bright wall behind them, nor brightened for a dark one; one whose faces are
    all in shade against a lighter background is brightened for them.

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
        a, t = _linear(mid), _linear(0.55)   # along the bend darkening uses, as above
        ev = max(-_MAX_DOWN, math.log2(t * (1 - a) / (a * (1 - t))) * _PART)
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
    fill = fill_for(top, mid, size or 0.0) if faces is not None and top is not None else 0.0
    if fill and fill > ev:
        # `plain` is what the picture would have got without its faces in
        # shade: what it counts for when its scene's shared value is worked out.
        ex = {"mid": ex["mid"], "faces": ex["faces"], "top": round(top, 3), "size": round(size, 3), "plain": ev}
        ev, code = fill, "backlit"
    if code == "backlit":
        # Contrast and highlights as they would have been without the lift:
        # what this photo counts for in its scene's shared values.
        plain_why: dict = {}
        plain_contrast, plain_hl, _sh = _after(rgb, faces, ex["plain"], low, high, plain_why)
        ex |= {"plain_contrast": plain_contrast, "plain_hl": plain_hl, "plain_hl_why": list(plain_why["highlights"])}
    why["exposure"] = (code, ex)
    contrast, hl, sh = _after(rgb, faces, ev, low, high, why)
    hold = hold_for(ev if code == "backlit" else 0.0)
    if hold < hl:
        why["highlights"] = ("backlit", {"fill": ev})
        hl = hold
    fc = 0.0
    if top is None:
        why["faces"] = ("no_faces", {})
    else:
        fc, lit = _faces_for(top, ev, contrast, sh)
        why["faces"] = ("dim" if fc else "lit", {"top": round(top, 3), "face": round(lit, 3)})
    return {"exposure": ev, "contrast": contrast, "highlights": hl, "shadows": sh, "faces": fc}


def _after(rgb: Image.Image, faces: float | None, ev: float, low: float, high: float,
           why: dict) -> tuple[float, float, float]:
    """(contrast, highlights, shadows) for a small picture once this exposure
    is set; `low` and `high` are its darkest and brightest parts before it."""
    if ev:
        lut = np.array(adjust._tone_lut(adjust.DEFAULT | {"exposure": ev})) / 255.0
        low, high = float(lut[round(low * 255)]), float(lut[round(high * 255)])
    span = high - low
    contrast = min(_MAX_CONTRAST, _FLAT - span) if span <= _FLAT - _LEAST_CONTRAST else 0.0
    contrast = round(contrast * 50) / 50
    why["contrast"] = ("flat" if contrast else "normal", {"low": round(low, 3), "high": round(high, 3)})
    hl, sh = _regions(rgb, faces, ev, contrast, why)
    return contrast, hl, sh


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
    base = current | {"exposure": 0.0, "contrast": 0.0, "highlights": 0.0, "shadows": 0.0, "faces": 0.0,
                      "angle": 0.0}
    res = fix.render(conn, root, file_id, base, edge=1024)
    if res is None:
        return None
    try:
        from photofocus import stance
        levels = stance.face_levels(res[0])
    except Exception:  # noqa: BLE001 - no face model: the whole picture is judged
        levels = []
    faces = statistics.median(f[0] for f in levels) if levels else None
    return tone(res[0], faces, why, max(f[0] for f in levels) if levels else None,
                max(f[1] for f in levels) if levels else None)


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


def _bursts(scene: list[dict], found: dict[int, dict]) -> list[list[int]]:
    """The photos of a scene that were read, in bursts: frames no more than
    `_BURST` seconds apart, chained. Photos without a time are each alone."""
    out: list[list[int]] = []
    last = 0.0
    for it in sorted((it for it in scene if it["id"] in found), key=lambda it: it.get("t") or 0.0):
        if it.get("t") and out and out[-1] and last and it["t"] - last <= _BURST:
            out[-1].append(it["id"])
        else:
            out.append([it["id"]])
        last = it.get("t") or 0.0
    return out


def _record(conn, file_id: int, why: dict, own: dict, applied: dict, before: dict, scene_n: int,
            skip=()) -> None:
    """Keep why auto adjust set each of a photo's tone values (explain.py):
    the figures it went by, its own value, the value it got (the scene's
    middle one, when it is one of several), and what it was before. A value
    in `skip` is a look's, not auto adjust's, and nothing is said of it."""
    from photofocus import explain

    before = adjust.normalise(before)
    explain.forget(conn, [t for t in explain.TONE if t in skip], [file_id])
    for topic in explain.TONE:
        if topic in skip:
            continue
        code, facts = why.get(topic, ("normal", {}))
        mine, got = own.get(topic, 0.0), applied.get(topic, 0.0)
        explain.record(conn, file_id, topic, code, **facts, own=mine, value=got, before=before[topic],
                       scene_n=scene_n, from_scene=topic != "angle" and abs(mine - got) > 1e-4)


def suggest(conn, root: Path, file_id: int) -> dict | None:
    """{"exposure", "contrast", "highlights", "shadows", "faces", "angle"} for one kept photo, or None when it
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
    and the faces' own lift are each photo's own, shared only within a burst.
    Leveling is each photo's own.

    A photo that has only a look on it (looks.py) is not the user's own work
    on that photo: it is adjusted too, and what the look set stays."""
    from photofocus import looks

    held, now = _load(conn), adjust.load(conn)
    look_only, look_set = looks.only(conn, now), looks.holding(conn, now)
    look_undo = looks.undoable(conn)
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
            if mine is not None and not ours and not only_turned and fid not in look_only:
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
        # The scene shares what its photos would have got without a backlit
        # lift and its hold: those are each photo's own (below).
        for f in found.values():
            ex_code, ex_facts = f["why"].get("exposure", ("", {}))
            lifted = ex_code == "backlit"
            f["plain_ev"] = ex_facts["plain"] if lifted else f["exposure"]
            f["plain_hl"] = ex_facts["plain_hl"] if lifted else f["highlights"]
            f["plain_contrast"] = ex_facts["plain_contrast"] if lifted else f["contrast"]
        ev = statistics.median(f["plain_ev"] for f in found.values())
        contrast = statistics.median(f["plain_contrast"] for f in found.values())
        # The middle of two values can fall below what is worth a change.
        hl = statistics.median(f["plain_hl"] for f in found.values())
        hl = hl if abs(hl) >= _LEAST_REGION else 0.0
        shared, contrast = round(ev * 20) / 20, round(contrast * 50) / 50
        bursts = _bursts(scenes[number], found)
        # A backlit photo's lift is for its own faces, as shadows are: not the
        # scene's, but shared by the frames of a burst (a face found in one
        # frame and missed in the next must not make them differ).
        for f in found.values():
            f["fill"] = f["exposure"] if f["why"].get("exposure", ("",))[0] == "backlit" else 0.0
        for burst in bursts:
            faced = [found[i]["fill"] for i in burst if found[i]["why"].get("exposure", ("", {}))[1].get("faces") is not None]
            if len(burst) > 1 and faced:
                fill = round(statistics.median(faced) * 20) / 20
                fill = fill if fill >= _LEAST_EV else 0.0
                for i in burst:
                    if fill != found[i]["fill"] or fill:
                        code, facts = found[i]["why"].get("exposure", ("normal", {}))
                        found[i]["why"]["exposure"] = (code, facts | {"burst_n": len(burst)})
                    found[i]["fill"] = fill
        for fid, f in found.items():
            code, facts = f["why"].get("exposure", ("normal", {}))
            mine = f["ev"] = _for_faces(shared, facts.get("faces"), f["plain_ev"])
            lifted = code == "backlit"
            if lifted:
                # Its own highlights and contrast, as said in the Why panel and
                # set against the scene's, are those without the lift.
                f["why"]["highlights"] = tuple(facts["plain_hl_why"])
                f["highlights"], f["contrast"] = f["plain_hl"], f["plain_contrast"]
            if f["fill"] and f["fill"] > mine:
                mine = f["ev"] = f["fill"]
                if not lifted:
                    f["why"]["exposure"] = ("backlit", facts)
                f["hl"] = min(hl, hold_for(f["fill"]))
                if f["hl"] < hl:
                    f["why"]["highlights"] = ("backlit", {"fill": f["fill"]})
                    f["highlights"] = f["hl"]
            else:
                f["hl"] = hl
                if lifted:   # its burst outvoted it: an ordinary photo of its scene
                    f["why"]["exposure"] = ("normal", {k: v for k, v in facts.items()
                                                       if k in ("mid", "faces", "burst_n")})
                if mine != shared:   # said in the Why panel (explain.py)
                    f["why"]["exposure"] = (f["why"]["exposure"][0], f["why"]["exposure"][1] | {"scene_value": shared})
            # Shadows are not the scene's: they are for a photo's faces, and
            # a scene is a stretch of time (22 different shots in one living
            # room), where the faces that need a lift were outvoted by those
            # that do not. They are judged at the exposure and contrast the
            # photo ends up with, the scene's.
            faces = facts.get("faces")
            if faces is not None and (lifted or mine != f["exposure"] or contrast != f["contrast"]):
                f["shadows"], lit = _shadows_for(faces, mine, contrast)
                f["why"]["shadows"] = ("dim_faces" if f["shadows"] else "faces_lit", {"face": round(lit, 3)})
            f["sh"] = f["shadows"]
        # Only frames of one burst share their shadows: the same people in the
        # same light, where a face is found in one frame and missed in the
        # next (turned away, blurred), or another face is the one measured.
        # The middle value of the frames with faces goes to all of them.
        for burst in bursts:
            faced = [found[i]["shadows"] for i in burst if found[i]["why"].get("shadows", ("",))[0] != "no_faces"]
            if len(burst) > 1 and faced:
                sh = round(statistics.median(faced) * 20) / 20
                sh = sh if sh >= _LEAST_REGION else 0.0
                for i in burst:
                    code, facts = found[i]["why"].get("shadows", ("no_faces", {}))
                    found[i]["sh"] = sh
                    found[i]["why"]["shadows"] = (code, facts | {"burst_n": len(burst)})
        # The faces' own lift: what is still missing once the photo has the
        # exposure, contrast and shadows it ends up with. Shared within a
        # burst like shadows, for the same reason.
        for fid, f in found.items():
            code, facts = f["why"].get("faces", ("no_faces", {}))
            if facts.get("top") is not None:
                f["faces"], lit = _faces_for(facts["top"], f["ev"], contrast, f["sh"])
                f["why"]["faces"] = ("dim" if f["faces"] else "lit", facts | {"face": round(lit, 3)})
            f["fc"] = f["faces"]
        for burst in bursts:
            # A frame with a face clearly lit is of someone else, or of the
            # same people in other light: it neither takes nor gives.
            clear = {i for i in burst if found[i]["why"].get("faces", ("", {}))[1].get("face", 0.0) >= _FACES_CLEAR}
            faced = [found[i]["faces"] for i in burst if i not in clear
                     and found[i]["why"].get("faces", ("no_faces",))[0] != "no_faces"]
            if len(burst) > 1 and faced:
                fc = round(statistics.median(faced) * 20) / 20
                fc = fc if fc >= _LEAST_REGION else 0.0
                for i in burst:
                    if i in clear:
                        continue
                    code, facts = found[i]["why"].get("faces", ("no_faces", {}))
                    found[i]["fc"] = fc
                    found[i]["why"]["faces"] = (code, facts | {"burst_n": len(burst)})
        for fid, f in found.items():
            new = adjust.normalise(adjust.normalise(f["before"]) | {
                "exposure": f["ev"], "contrast": contrast,
                "highlights": round(f["hl"] * 20) / 20, "shadows": f["sh"], "faces": f["fc"],
                "angle": f["angle"]}
                | look_set.get(fid, {}))
            adjust.save(conn, [fid], new)
            looks.carry_all(look_undo, fid, now.get(fid), new)
            _record(conn, fid, f["why"], f, new, f["before"], len(found), skip=look_set.get(fid, ()))
            if adjust.is_default(new) or _same(new, f["before"]):
                held.pop(fid, None)   # nothing to undo: it is as it was (with its look, or turned)
                stats["unchanged"] += 1
            else:
                held[fid] = {"before": f["before"], "applied": new}
                stats["changed"] += 1
                stats["levelled"] += 1 if abs(new["angle"]) >= 1e-6 else 0
    db.set_option(conn, OPTION, json.dumps(held))
    looks.keep_undo(conn, look_undo)
    return stats


def undo(conn) -> dict:
    """Put back the adjustment each auto-adjusted photo had before. A photo the
    user has changed since keeps what they set."""
    from photofocus import explain, looks

    held, now = _load(conn), adjust.load(conn)
    look_undo = looks.undoable(conn)
    stats = {"restored": 0, "kept": 0}
    for fid, rec in held.items():
        if fid in now and _same(now[fid], rec["applied"]):
            adjust.save(conn, [fid], rec["before"])
            looks.carry_all(look_undo, fid, now[fid], rec["before"])
            stats["restored"] += 1
        elif fid in now:
            stats["kept"] += 1
    # What auto adjust decided no longer holds; a photo changed by hand since
    # is explained by its own values.
    explain.forget(conn, explain.TONE)
    conn.commit()
    db.set_option(conn, OPTION, None)
    looks.keep_undo(conn, look_undo)
    return stats
