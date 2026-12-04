"""Per-photo adjustments made by hand in the app, applied by `fix` on top of the
automatic white balance. Originals are never touched; these only change what is
written to _fixed/.

  amount      how much of the automatic white-balance correction to use
              (0 = none, 1 = as computed, 2 = twice as far)
  temp        cooler (-1) .. warmer (+1)
  tint        greener (-1) .. more magenta (+1)
  exposure    in stops, -2 .. +2 (brightening rolls highlights off, never clips)
  contrast    -1 .. +1
  highlights  -1 (bring bright parts down) .. +1 (brighten them); dark parts untouched
  shadows     -1 (deepen dark parts) .. +1 (lift them); bright parts untouched
  faces       0 .. 1: brighten the people in the picture (their faces and the
              rest of their bare skin), and nothing else
  saturation  -1 (black and white) .. +1 (twice as colourful)
  angle       degrees to turn the picture clockwise to level it, -10 .. +10;
              the corners left empty by the turn are trimmed away (level.py)
  turn        quarter turns clockwise, 0 .. 3, for a photo that lies on its
              side or stands on its head; done before the leveling
  flip        1 to mirror the picture left to right, after the turning (turned
              twice as well, that is mirrored top to bottom)
  crop_l, crop_t, crop_r, crop_b
              how much is cut from the left, top, right and bottom, each as a
              share (0 .. 0.9) of the picture as it is once turned, mirrored
              and leveled

The order is fixed: turn, mirror, level, crop, then exposure and contrast,
highlights, shadows and faces, and saturation last.
"""

from __future__ import annotations

import json

import numpy as np
from PIL import Image

DEFAULT = {"amount": 1.0, "temp": 0.0, "tint": 0.0,
           "exposure": 0.0, "contrast": 0.0, "highlights": 0.0, "shadows": 0.0,
           "faces": 0.0, "saturation": 0.0, "angle": 0.0, "turn": 0.0, "flip": 0.0,
           "crop_l": 0.0, "crop_t": 0.0, "crop_r": 0.0, "crop_b": 0.0}
RANGES = {"amount": (0.0, 2.0), "temp": (-1.0, 1.0), "tint": (-1.0, 1.0),
          "exposure": (-2.0, 2.0), "contrast": (-1.0, 1.0), "highlights": (-1.0, 1.0),
          "shadows": (-1.0, 1.0), "faces": (0.0, 1.0), "saturation": (-1.0, 1.0),
          "angle": (-10.0, 10.0), "turn": (0.0, 3.0), "flip": (0.0, 1.0),
          "crop_l": (0.0, 0.9), "crop_t": (0.0, 0.9), "crop_r": (0.0, 0.9), "crop_b": (0.0, 0.9)}
CROP = ("crop_l", "crop_t", "crop_r", "crop_b")
FRAME = ("turn", "flip", *CROP)   # which way up and how much of it: not a change to the picture's tone
OWN = ("angle", *FRAME)   # each photo's own, never shared with the others of its scene
_CROP_LEAST = 0.1   # at least this share of the width and of the height is always left
TEMP_SCALE = 0.30   # log gain at full warmth: red x1.35, blue /1.35
TINT_SCALE = 0.20


def normalise(raw: dict | None) -> dict:
    """A complete, clamped adjustment dict from whatever was passed in."""
    out = dict(DEFAULT)
    for key, (lo, hi) in RANGES.items():
        try:
            out[key] = round(min(hi, max(lo, float((raw or {})[key]))), 3)
        except (KeyError, TypeError, ValueError):
            pass
    try:
        out["turn"] = float(round(float((raw or {})["turn"])) % 4)   # whole quarter turns, any number of them
    except (KeyError, TypeError, ValueError, OverflowError):
        out["turn"] = 0.0
    out["flip"] = 1.0 if out["flip"] >= 0.5 else 0.0
    for a, b in (("crop_l", "crop_r"), ("crop_t", "crop_b")):
        try:   # finer steps than the rest: a thousandth of a 7000-pixel side is 7 pixels
            out[a], out[b] = (round(min(0.9, max(0.0, float((raw or {}).get(k) or 0.0))), 4) for k in (a, b))
        except (TypeError, ValueError):
            out[a] = out[b] = 0.0
        over = out[a] + out[b] - (1.0 - _CROP_LEAST)
        if over > 0:   # the two sides may not meet
            share = out[a] / (out[a] + out[b])
            out[a], out[b] = round(out[a] - over * share, 4), round(out[b] - over * (1 - share), 4)
    return out


def is_default(adj: dict) -> bool:
    return all(abs(adj[k] - v) < 1e-6 for k, v in DEFAULT.items())


def tone_neutral(adj: dict) -> bool:
    """True when the picture itself needs no change beyond white balance: no
    tone change, no leveling, turning, mirroring or cropping. (A photo that is
    neutral here and needs no white balance either is copied as it is, without
    being saved again.)"""
    return all(abs(adj.get(k, 0.0)) < 1e-6 for k in ("exposure", "contrast", "highlights", "shadows",
                                                  "faces", "saturation", "angle", *FRAME))


def framed_only(adj: dict) -> bool:
    """True when nothing is set but which way up the photo is, its mirroring
    and its crop: such a photo has not had its colour or tone adjusted."""
    return is_default(adj | {k: DEFAULT[k] for k in FRAME})


def cropped(adj: dict | None) -> bool:
    return any((adj or {}).get(k, 0.0) >= 1e-6 for k in CROP)


def crop_box(w: int, h: int, adj: dict | None) -> tuple[int, int, int, int] | None:
    """(left, top, right, bottom) in pixels of what the crop leaves of a
    w x h picture, or None when it is not cropped."""
    if not cropped(adj):
        return None
    left, top = round(adj.get("crop_l", 0.0) * w), round(adj.get("crop_t", 0.0) * h)
    right, bottom = w - round(adj.get("crop_r", 0.0) * w), h - round(adj.get("crop_b", 0.0) * h)
    left, top = min(left, w - 1), min(top, h - 1)
    return left, top, max(right, left + 1), max(bottom, top + 1)


def quarter(adj: dict, clockwise: bool = True) -> dict:
    """The adjustment with the picture turned a quarter turn further, as the
    user sees it: the crop goes round with the picture, and a mirrored
    picture, whose turning runs the other way underneath, turns the way asked."""
    out = dict(adj)
    step = 1 if clockwise else -1
    out["turn"] = float((int(round(adj.get("turn", 0.0))) + (-step if adj.get("flip", 0.0) >= 0.5 else step)) % 4)
    l, t, r, b = (adj.get(k, 0.0) for k in CROP)
    out["crop_l"], out["crop_t"], out["crop_r"], out["crop_b"] = (b, l, t, r) if clockwise else (t, r, b, l)
    return out


def mirrored(adj: dict) -> dict:
    """The adjustment with the picture mirrored left to right, as the user
    sees it: the crop and the leveling are mirrored with it."""
    out = dict(adj)
    out["flip"] = 0.0 if adj.get("flip", 0.0) >= 0.5 else 1.0
    out["crop_l"], out["crop_r"] = adj.get("crop_r", 0.0), adj.get("crop_l", 0.0)
    out["angle"] = -adj.get("angle", 0.0)
    return out


def sig(adj: dict) -> str:
    """Canonical text form, '' when nothing is adjusted. Stored with each fixed
    file so a later change to the adjustment is noticed."""
    changed = {k: adj[k] for k in sorted(DEFAULT) if abs(adj.get(k, DEFAULT[k]) - DEFAULT[k]) >= 1e-6}
    return json.dumps(changed, sort_keys=True) if changed else ""


def wb_offset(adj: dict) -> tuple[float, float]:
    """The hand-set warmth and tint as (log red, log blue) gains."""
    t, n = adj["temp"] * TEMP_SCALE, adj["tint"] * TINT_SCALE
    return (n + t, n - t)


def load(conn) -> dict[int, dict]:
    out = {}
    for r in conn.execute("SELECT file_id, params FROM adjust"):
        try:
            out[r["file_id"]] = normalise(json.loads(r["params"]))
        except ValueError:
            pass
    return out


def save(conn, file_ids: list[int], raw: dict | None, keep_angle: bool = False) -> dict:
    """Store one adjustment for the given photos (removing the row when it is
    back to the defaults). Returns the normalised adjustment.

    With `keep_angle` each photo keeps its own leveling, turning, mirroring
    and crop: colour and tone are shared by the photos of a scene, but how far
    each one leans, which way up it is and how it is framed is its own."""
    adj = normalise(raw)
    own = load(conn) if keep_angle else {}
    for fid in file_ids:
        mine = dict(adj, **{k: own.get(fid, DEFAULT)[k] for k in OWN}) if keep_angle else adj
        if is_default(mine):
            conn.execute("DELETE FROM adjust WHERE file_id=?", (fid,))
        else:
            conn.execute("INSERT OR REPLACE INTO adjust (file_id, params) VALUES (?,?)",
                         (fid, json.dumps(mine)))
    conn.commit()
    return adj


def _tone_curve(adj: dict, levels: int) -> np.ndarray | None:
    """Exposure and contrast as a curve from `levels` evenly spaced inputs
    (0 .. 1) to outputs 0 .. 1, or None when neither is set."""
    ev, c = adj["exposure"], adj["contrast"]
    if abs(ev) < 1e-6 and abs(c) < 1e-6:
        return None
    x = np.arange(levels, dtype=np.float64) / (levels - 1)
    if abs(ev) >= 1e-6:
        lin = np.where(x <= 0.04045, x / 12.92, ((x + 0.055) / 1.055) ** 2.4)
        g = 2.0 ** ev
        # Both ways along a bend that keeps white where it is: brightening
        # rolls off towards white and never clips, and darkening brings the
        # middle down without turning white grey (these pictures have nothing
        # above white to bring back; a RAW's blown highlights are RawTherapee's
        # to recover, fix.py).
        lin = lin * g / (1.0 + (g - 1.0) * lin)
        x = np.where(lin <= 0.0031308, lin * 12.92, 1.055 * np.power(lin, 1 / 2.4) - 0.055)
    if c > 0:
        s = x * x * (3 - 2 * x)
        s = s * s * (3 - 2 * s)          # a firm S-curve around mid-grey
        x = x + c * (s - x)
    elif c < 0:
        x = 0.5 + (x - 0.5) * (1 + 0.7 * c)
    return np.clip(x, 0, 1)


def _tone_lut(adj: dict) -> list[int] | None:
    curve = _tone_curve(adj, 256)
    return None if curve is None else np.round(curve * 255.0).astype(np.uint8).tolist()


# --- highlights and shadows ---------------------------------------------------
#
# Each pixel is made brighter or darker by how light its *surroundings* are,
# not by its own value: a sky comes down as a whole, a dark corner comes up as a
# whole, and the contrast of detail inside either is kept (a curve on the pixel
# values alone would flatten it). The surroundings are the brightness of the
# picture smoothed with an edge-aware (guided) filter on a small copy, so the
# change stops at edges such as a horizon or a face against a window instead of
# spilling over as a halo. The change is a gain on all three colours in linear
# light, so hues stay, bent so that black stays black and white stays white
# (lin * g / (1 + (g - 1) * lin), the shoulder exposure uses): bringing a
# bright area down separates the tones just under white instead of turning
# white into grey, which would make a bright picture look hazy.

_REGION_STOPS = 1.5    # stops of change at full strength, where an area is fully dark or bright
_REGION_EDGE = 640     # long side of the small copy the surroundings are worked out on
_REGION_RADIUS = 1 / 32   # smoothing radius, as a share of that long side
_REGION_EPS = 0.02     # edge-awareness of the guided filter: smaller keeps edges harder
_LIN_IN = {8: None, 16: None}   # encoded level -> linear light, per bit depth
_ENC_OUT = None                 # sqrt(linear) on 16 bits -> encoded value 0 .. 1


def _lin_in(bits: int) -> np.ndarray:
    if _LIN_IN[bits] is None:
        x = np.arange(1 << bits, dtype=np.float64) / ((1 << bits) - 1)
        _LIN_IN[bits] = np.where(x <= 0.04045, x / 12.92, ((x + 0.055) / 1.055) ** 2.4).astype(np.float32)
    return _LIN_IN[bits]


def _enc_out() -> np.ndarray:
    # Indexed by sqrt(linear): fine steps near black, where the eye needs them.
    global _ENC_OUT
    if _ENC_OUT is None:
        lin = (np.arange(65536, dtype=np.float64) / 65535.0) ** 2
        _ENC_OUT = np.where(lin <= 0.0031308, lin * 12.92, 1.055 * np.power(lin, 1 / 2.4) - 0.055)
    return _ENC_OUT


def _small_lum(a: np.ndarray, top: float) -> np.ndarray:
    """The brightness of the picture, 0 .. 1, as a small picture."""
    import cv2

    h, w = a.shape[:2]
    k = min(1.0, _REGION_EDGE / max(h, w))
    small = cv2.resize(a, (max(1, round(w * k)), max(1, round(h * k))), interpolation=cv2.INTER_AREA)
    return (small.astype(np.float32) / top) @ np.array([0.2126, 0.7152, 0.0722], dtype=np.float32)


def _surroundings(a: np.ndarray, top: float, lum: np.ndarray | None = None) -> np.ndarray:
    """How light the surroundings of each pixel are, 0 .. 1, as a small picture."""
    import cv2

    lum = _small_lum(a, top) if lum is None else lum
    r = max(2, round(max(lum.shape[:2]) * _REGION_RADIUS))
    return np.clip(cv2.ximgproc.guidedFilter(lum, lum, r, _REGION_EPS), 0.0, 1.0)


# --- faces ---------------------------------------------------------------------
#
# Brightening people only: for people in shade whose surroundings are not dark
# (a sunny field, a bright room), where Shadows does not reach them and
# Exposure would wash out everything else. Each main face found in the picture
# gets the same lift, so the faces keep their tones against each other, and
# with the face the rest of that person's bare skin: neck, arms, hands (a face
# lifted alone sits oddly on a neck and arms left in shade). The skin is
# marked by a model (faces.skin); clothes and hair are left as they are, as
# dark clothes are meant to stay dark. The lift is fitted to the picture's
# edges like highlights and shadows, so a bright background beside a cheek is
# not lifted with it. Where the model cannot be used, or finds no skin at a
# face, that face gets an oval a little larger than its box instead, as every
# face did at first.

_FACE_STOPS = 1.5      # stops of lift at full strength
_FACE_EDGE = 1024      # faces are looked for on a copy this long, whatever the picture's size
_FACE_RX, _FACE_RY = 0.62, 0.80   # the oval of a face, as shares of its box
_FACE_DOWN = 0.08      # ... centred this much of the box below its middle (the chin and neck, not the hair)
_FACE_FADE = (0.85, 1.7)   # full inside this share of the oval, nothing beyond that
_CORE = 0.7            # with the skin marked: this much of the oval is lifted in any case (eyes, glasses, lips)
_BODY = (3.5, 1.5, 8.0)   # where the rest of a person is looked for: face widths to each side, face heights above and below
_SKIN_LEAST = 0.3      # the model must see this much skin in the middle of a face to be believed there
_SKIN_MOST = 6         # faces looked at by the model in one picture, the largest first
# What the model marks as skin is checked against the face it belongs to, since
# the model is sometimes wrong (a green post beside a child was "skin" once):
_SKIN_COLOUR = (14.0, 28.0)   # it must be near the face's colour: fully within this distance (CIELAB a, b), not at all beyond
_SKIN_LIGHTER = (0.08, 0.25)  # and in the same shade: fully when no more than this much lighter than the face, not at all beyond
_SKIN_REACH = 6.0      # and no patch of it longer than this many face heights (a brown post beside a brown arm passed the other two)


def _small_rgb(a: np.ndarray) -> np.ndarray:
    """The picture as an 8-bit copy no longer than `_FACE_EDGE`: what the
    models that look for faces and skin are given."""
    import cv2

    h, w = a.shape[:2]
    k = min(1.0, _FACE_EDGE / max(h, w))
    small = a if k == 1.0 else cv2.resize(a, (max(1, round(w * k)), max(1, round(h * k))),
                                          interpolation=cv2.INTER_AREA)
    return np.ascontiguousarray(to8(small))


def face_boxes(a: np.ndarray, small: np.ndarray | None = None) -> list[tuple[float, float, float, float]]:
    """(x, y, w, h) of each main face of an upright RGB array of 8 or 16 bits,
    as shares of its width and height; empty when there are none or the face
    model cannot be used."""
    small = _small_rgb(a) if small is None else small
    try:
        from photofocus import faces
        found = faces.main_boxes(small)
    except Exception:  # noqa: BLE001 - no model: the picture is left as it is
        return []
    sh, sw = small.shape[:2]
    return [(x / sw, y / sh, bw / sw, bh / sh) for x, y, bw, bh in found]


def _skin_of(small: np.ndarray, box: tuple[float, float, float, float], size: tuple[int, int]):
    """The bare skin of the person whose face is in `box`, 0 .. 1, as a
    picture of `size` (w, h); None when the model cannot be used or does not
    see skin where the face is. `small` is the picture the model looks at."""
    import cv2

    from photofocus import faces

    sh, sw = small.shape[:2]
    x, y, bw, bh = box
    fx, fy, fw, fh = x * sw, y * sh, bw * sw, bh * sh
    cx = fx + fw / 2
    x0, x1 = int(max(0, cx - _BODY[0] * fw)), int(min(sw, cx + _BODY[0] * fw))
    y0, y1 = int(max(0, fy - _BODY[1] * fh)), int(min(sh, fy + _BODY[2] * fh))
    if x1 - x0 < 8 or y1 - y0 < 8:
        return None
    try:
        skin, person = faces.skin(small[y0:y1, x0:x1])
    except Exception:  # noqa: BLE001 - no model: the oval stands in
        return None
    mh, mw = skin.shape
    to_x, to_y = mw / (x1 - x0), mh / (y1 - y0)
    # Only this person: the part of what the model marks that is joined to the face.
    _n, labels = cv2.connectedComponents((person > 0.5).astype(np.uint8))
    fcx, fcy = int((cx - x0) * to_x), int((fy + fh / 2 - y0) * to_y)
    label = labels[min(mh - 1, max(0, fcy)), min(mw - 1, max(0, fcx))]
    if not label:
        return None
    skin = skin * (labels == label)
    mid = (slice(int(max(0, (fy + 0.25 * fh - y0) * to_y)), int((fy + 0.75 * fh - y0) * to_y) + 1),
           slice(int(max(0, (fx + 0.25 * fw - x0) * to_x)), int((fx + 0.75 * fw - x0) * to_x) + 1))
    if not skin[mid].size or float(skin[mid].mean()) < _SKIN_LEAST:
        return None
    # Against the face: the same colour, and not in better light than it is.
    # (An arm in the sun beside a face in shade needs no lift. Nothing here
    # asks what colour skin should be: the face says what this person's is.)
    lab = cv2.cvtColor(cv2.resize(small[y0:y1, x0:x1], (mw, mh), interpolation=cv2.INTER_AREA),
                       cv2.COLOR_RGB2LAB).astype(np.float32)
    face = np.median(lab[mid].reshape(-1, 3), axis=0)
    off = np.hypot(lab[..., 1] - face[1], lab[..., 2] - face[2])
    lighter = (lab[..., 0] - face[0]) / 255.0

    def fade(v, lo, hi):
        s = np.clip((v - lo) / (hi - lo), 0.0, 1.0)
        return 1.0 - s * s * (3.0 - 2.0 * s)
    skin = skin * fade(off, *_SKIN_COLOUR) * fade(lighter, *_SKIN_LIGHTER)
    n, patches, stats, _c = cv2.connectedComponentsWithStats((skin > 0.3).astype(np.uint8))
    own = patches[min(mh - 1, max(0, fcy)), min(mw - 1, max(0, fcx))]
    for i in range(1, n):
        if i != own and max(stats[i, cv2.CC_STAT_WIDTH] / to_x, stats[i, cv2.CC_STAT_HEIGHT] / to_y) > _SKIN_REACH * fh:
            skin[cv2.dilate((patches == i).astype(np.uint8), np.ones((5, 5), np.uint8)) > 0] = 0.0
    w, h = size
    out = np.zeros((h, w), dtype=np.float32)
    tx0, tx1, ty0, ty1 = round(x0 / sw * w), round(x1 / sw * w), round(y0 / sh * h), round(y1 / sh * h)
    if tx1 > tx0 and ty1 > ty0:
        out[ty0:ty1, tx0:tx1] = cv2.resize(skin, (tx1 - tx0, ty1 - ty0), interpolation=cv2.INTER_LINEAR)
    return out


def face_map(lum: np.ndarray, boxes: list[tuple[float, float, float, float]],
             small: np.ndarray | None = None) -> np.ndarray | None:
    """How much of the people's lift each pixel of the small picture `lum`
    (brightness 0 .. 1) gets, 0 .. 1; None when there are no faces. `small`
    is the picture itself (`_small_rgb`), for marking skin; without it every
    face gets its oval."""
    if not boxes:
        return None
    import cv2

    h, w = lum.shape[:2]
    ys, xs = np.mgrid[0:h, 0:w].astype(np.float32)
    m = np.zeros((h, w), dtype=np.float32)
    widths = []
    marked = set(sorted(range(len(boxes)), key=lambda i: -boxes[i][2])[:_SKIN_MOST]) if small is not None else set()
    for i, (x, y, bw, bh) in enumerate(boxes):
        cx, cy = (x + bw / 2) * w, (y + bh / 2 + _FACE_DOWN * bh) * h
        rx, ry = max(1.0, _FACE_RX * bw * w), max(1.0, _FACE_RY * bh * h)
        d = np.sqrt(((xs - cx) / rx) ** 2 + ((ys - cy) / ry) ** 2)
        skin = _skin_of(small, (x, y, bw, bh), (w, h)) if i in marked else None
        if skin is None:
            t = np.clip((d - _FACE_FADE[0]) / (_FACE_FADE[1] - _FACE_FADE[0]), 0.0, 1.0)
        else:
            # The skin as marked, and the middle of the face whatever is there.
            m = np.maximum(m, skin)
            t = np.clip((d - _CORE * _FACE_FADE[0]) / (_FACE_FADE[0] * (1.0 - _CORE)), 0.0, 1.0)
        m = np.maximum(m, 1.0 - t * t * (3.0 - 2.0 * t))
        widths.append(bw * w)
    # Fitted to the picture's edges: closely where skin was marked (an arm is
    # narrow), more loosely around an oval, which is only roughly a face.
    part = 0.25 if marked else 0.5
    r = int(min(max(2, round(part * min(widths))), max(2, round(max(h, w) * _REGION_RADIUS))))
    return np.clip(cv2.ximgproc.guidedFilter(lum, m, r, _REGION_EPS), 0.0, 1.0)


def region_stops(light: np.ndarray, highlights: float, shadows: float) -> np.ndarray:
    """Stops of change for surroundings this light (0 .. 1). Shadows act fully
    on black surroundings, by half at 0.3 and hardly at mid-grey; highlights
    the same way from white down to 0.7 and 0.5."""
    def smooth(lo, hi):
        t = np.clip((light - lo) / (hi - lo), 0.0, 1.0)
        return t * t * (3.0 - 2.0 * t)
    dark, bright = 1.0 - smooth(0.0, 0.6), smooth(0.4, 1.0)
    return (_REGION_STOPS * (shadows * dark + highlights * bright)).astype(np.float32)


_TABLE_STEPS = 1024   # steps of the 8-bit table across the stops in use: under 0.003 stop each


def _table8(stops: np.ndarray):
    """For 8-bit pictures: every output level for every (stops, input level),
    as (lowest stops, step, table with a row for each step), so the change is
    one lookup a pixel."""
    lo, hi = float(stops.min()), float(stops.max())
    step = max((hi - lo) / (_TABLE_STEPS - 1), 1e-6)
    g = np.exp2(lo + step * np.arange(_TABLE_STEPS, dtype=np.float64))[:, None]
    lin = _lin_in(8).astype(np.float64)[None, :]
    lin = lin * g / (1.0 + (g - 1.0) * lin)
    enc = np.where(lin <= 0.0031308, lin * 12.92, 1.055 * np.power(lin, 1 / 2.4) - 0.055)
    return lo, step, np.rint(np.clip(enc, 0, 1) * 255.0).astype(np.uint8)


def apply_regions(a: np.ndarray, highlights: float, shadows: float, faces: float = 0.0,
                  boxes: list | None = None) -> np.ndarray:
    """Highlights, shadows and the people's lift on an upright RGB array of 8
    or 16 bits a colour; the same type comes back. `boxes` are the faces of
    the people to lift (face_boxes), looked for here when not given."""
    regions = abs(highlights) >= 1e-6 or abs(shadows) >= 1e-6
    if not regions and faces < 1e-6:
        return a
    import cv2

    bits = 16 if a.dtype == np.uint16 else 8
    top = float((1 << bits) - 1)
    lum = _small_lum(a, top)
    lit = None
    if faces >= 1e-6:
        small = _small_rgb(a)
        lit = face_map(lum, face_boxes(a, small) if boxes is None else boxes, small)
    if lit is None and not regions:
        return a
    stops = (region_stops(_surroundings(a, top, lum), highlights, shadows) if regions
             else np.zeros(lum.shape, dtype=np.float32))
    if lit is not None:
        stops = stops + np.float32(faces * _FACE_STOPS) * lit
    h, w = a.shape[:2]
    lin_in = _lin_in(bits)
    enc = np.rint(_enc_out() * top).astype(a.dtype)   # straight to output levels
    sy = stops.shape[0] / h
    xs = (np.arange(w, dtype=np.float32) + 0.5) * stops.shape[1] / w - 0.5
    out = np.empty_like(a)
    table = _table8(stops) if bits == 8 else None
    for y in range(0, h, _ROWS):
        part = a[y:y + _ROWS]
        rows = part.shape[0]
        # The small map of stops, enlarged to just these rows.
        my, mx = np.meshgrid((np.arange(y, y + rows, dtype=np.float32) + 0.5) * sy - 0.5, xs, indexing="ij")
        m = cv2.remap(stops, mx, my, interpolation=cv2.INTER_LINEAR, borderMode=cv2.BORDER_REPLICATE)
        if table is not None:
            # The lookup is done by OpenCV, a colour at a time: looked up with
            # NumPy it holds Python's lock, and photos written on several
            # cores at once then wait for one another.
            lo, step, t = table
            i = np.rint((m - lo) / step)
            out[y:y + rows] = cv2.merge([cv2.remap(t, c.astype(np.float32), i, cv2.INTER_NEAREST)
                                         for c in cv2.split(part)])
            continue
        g = np.exp2(m)[..., None]
        lin = lin_in[part]
        lin = lin * g / (1.0 + (g - 1.0) * lin)
        np.sqrt(lin, out=lin)
        lin *= 65535.0
        lin += 0.5
        out[y:y + rows] = enc[np.minimum(lin.astype(np.int32), 65535)]
    return out


_TURNS = {1: Image.Transpose.ROTATE_270, 2: Image.Transpose.ROTATE_180, 3: Image.Transpose.ROTATE_90}


def turned(im: Image.Image, adj: dict | None) -> Image.Image:
    """The picture after the adjustment's quarter turns (clockwise) and its
    mirroring: the way up the user sees it, before leveling and crop."""
    how = _TURNS.get(int(round((adj or {}).get("turn", 0.0))) % 4)
    im = im.transpose(how) if how else im
    return im.transpose(Image.Transpose.FLIP_LEFT_RIGHT) if (adj or {}).get("flip", 0.0) >= 0.5 else im


def apply_tone(im: Image.Image, adj: dict | None) -> Image.Image:
    """Turning, mirroring, leveling, crop, exposure, contrast, highlights,
    shadows, the faces' lift and saturation on an RGB image."""
    if not adj or tone_neutral(adj):
        return im
    return Image.fromarray(apply_tone_a(np.asarray(im.convert("RGB")), adj))


# --- the same, on the picture as an array --------------------------------------
#
# This is where the work is done, for pictures of 8 bits a colour and of 16. A
# RAW converted from its sensor data arrives with 65,536 levels a colour. The
# adjustments are made on those, and the picture is cut to the 256 of a JPEG
# once, at the end (to8): cutting first and adjusting afterwards leaves steps
# in skies and plain walls when contrast is raised.
#
# The steps are OpenCV's wherever a whole picture is gone through. Pillow and
# NumPy hold Python's lock for some of them (a lookup, a colour change, saving
# a JPEG), and photos written on several cores at once then wait in a queue:
# 111 photos took as long on 6 cores as on 21.

_TO8 = np.round(np.arange(65536, dtype=np.float64) / 257.0).astype(np.uint8)
_ROWS = 512   # rows worked on at a time, to keep memory down on 45-megapixel pictures


def to8(a: np.ndarray) -> np.ndarray:
    """A 16-bit picture rounded to 8 bits."""
    if a.dtype != np.uint16:
        return a
    if a.ndim != 3:
        return _TO8[a]
    import cv2

    out = np.empty(a.shape, dtype=np.uint8)
    for y in range(0, a.shape[0], _ROWS):   # a / 257, rounded: as the table has it
        cv2.convertScaleAbs(a[y:y + _ROWS], dst=out[y:y + _ROWS], alpha=1.0 / 257.0)
    return out


def apply_tone_a(a: np.ndarray, adj: dict | None) -> np.ndarray:
    """`apply_tone` for an upright RGB picture held as an array of 8 or 16
    bits a colour: turning, mirroring, leveling, crop, exposure, contrast,
    highlights, shadows and faces, and saturation, in that order."""
    if not adj or tone_neutral(adj):
        return a
    import cv2

    k = int(round(adj.get("turn", 0.0))) % 4
    if k:
        a = np.rot90(a, k=-k)   # clockwise
    if adj.get("flip", 0.0) >= 0.5:
        a = a[:, ::-1]
    if abs(adj.get("angle", 0.0)) >= 1e-6:
        from photofocus import level

        a = level.straighten_a(np.ascontiguousarray(a), adj["angle"])
    box = crop_box(a.shape[1], a.shape[0], adj)
    if box is not None:
        a = a[box[1]:box[3], box[0]:box[2]]
    a = np.ascontiguousarray(a)
    bits = 16 if a.dtype == np.uint16 else 8
    curve = _tone_curve(adj, 1 << bits)
    if curve is not None and bits == 8:
        a = cv2.LUT(a, np.round(curve * 255.0).astype(np.uint8))
    elif curve is not None:
        a = np.round(curve * 65535.0).astype(np.uint16)[a]
    a = apply_regions(a, adj.get("highlights", 0.0), adj.get("shadows", 0.0), adj.get("faces", 0.0))
    if abs(adj["saturation"]) >= 1e-6:
        # Away from (or towards) the grey of each pixel.
        f = 1.0 + adj["saturation"]
        out = np.empty_like(a)
        for y in range(0, a.shape[0], _ROWS):
            part = a[y:y + _ROWS]
            g = cv2.cvtColor(part, cv2.COLOR_RGB2GRAY)
            out[y:y + _ROWS] = cv2.addWeighted(part, f, cv2.merge([g, g, g]), 1.0 - f, 0.0)
        a = out
    return a


apply_tone16 = apply_tone_a   # its name while only 16-bit pictures were handled as arrays
