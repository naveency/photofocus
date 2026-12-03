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
  faces       0 .. 1: brighten the faces in the picture, and nothing else
  saturation  -1 (black and white) .. +1 (twice as colourful)
  angle       degrees to turn the picture clockwise to level it, -10 .. +10;
              the corners left empty by the turn are trimmed away (level.py)
  turn        quarter turns clockwise, 0 .. 3, for a photo that lies on its
              side or stands on its head; done before the leveling
"""

from __future__ import annotations

import json

import numpy as np
from PIL import Image, ImageEnhance

DEFAULT = {"amount": 1.0, "temp": 0.0, "tint": 0.0,
           "exposure": 0.0, "contrast": 0.0, "highlights": 0.0, "shadows": 0.0,
           "faces": 0.0, "saturation": 0.0, "angle": 0.0, "turn": 0.0}
RANGES = {"amount": (0.0, 2.0), "temp": (-1.0, 1.0), "tint": (-1.0, 1.0),
          "exposure": (-2.0, 2.0), "contrast": (-1.0, 1.0), "highlights": (-1.0, 1.0),
          "shadows": (-1.0, 1.0), "faces": (0.0, 1.0), "saturation": (-1.0, 1.0),
          "angle": (-10.0, 10.0), "turn": (0.0, 3.0)}
OWN = ("angle", "turn")   # each photo's own, never shared with the others of its scene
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
    return out


def is_default(adj: dict) -> bool:
    return all(abs(adj[k] - v) < 1e-6 for k, v in DEFAULT.items())


def tone_neutral(adj: dict) -> bool:
    """True when the picture itself needs no change beyond white balance: no
    tone change, no leveling and no turning. (A photo that is neutral here and needs no
    white balance either is copied as it is, without being saved again.)"""
    return all(abs(adj.get(k, 0.0)) < 1e-6 for k in ("exposure", "contrast", "highlights", "shadows",
                                                  "faces", "saturation", "angle", "turn"))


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

    With `keep_angle` each photo keeps its own leveling and turning: colour
    and tone are shared by the photos of a scene, but how far each one leans,
    and which way up it is, is its own."""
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
# Brightening faces only: for people in shade whose surroundings are not dark
# (a sunny field, a bright room), where Shadows does not reach them and
# Exposure would wash out everything else. Each main face found in the picture
# gets the same lift, so the faces keep their tones against each other; it
# fades out past the edge of the face and is fitted to the picture's edges like
# highlights and shadows, so a bright background beside a cheek is not lifted
# with it.

_FACE_STOPS = 1.5      # stops of lift at full strength
_FACE_EDGE = 1024      # faces are looked for on a copy this long, whatever the picture's size
_FACE_RX, _FACE_RY = 0.62, 0.80   # the oval of a face, as shares of its box
_FACE_DOWN = 0.08      # ... centred this much of the box below its middle (the chin and neck, not the hair)
_FACE_FADE = (0.85, 1.7)   # full inside this share of the oval, nothing beyond that


def face_boxes(a: np.ndarray) -> list[tuple[float, float, float, float]]:
    """(x, y, w, h) of each main face of an upright RGB array of 8 or 16 bits,
    as shares of its width and height; empty when there are none or the face
    model cannot be used."""
    import cv2

    h, w = a.shape[:2]
    k = min(1.0, _FACE_EDGE / max(h, w))
    small = a if k == 1.0 else cv2.resize(a, (max(1, round(w * k)), max(1, round(h * k))),
                                          interpolation=cv2.INTER_AREA)
    small = np.ascontiguousarray(to8(small))
    try:
        from photofocus import faces
        found = faces.main_boxes(small)
    except Exception:  # noqa: BLE001 - no model: the picture is left as it is
        return []
    sh, sw = small.shape[:2]
    return [(x / sw, y / sh, bw / sw, bh / sh) for x, y, bw, bh in found]


def face_map(lum: np.ndarray, boxes: list[tuple[float, float, float, float]]) -> np.ndarray | None:
    """How much of the faces' lift each pixel of the small picture `lum`
    (brightness 0 .. 1) gets, 0 .. 1; None when there are no faces."""
    if not boxes:
        return None
    import cv2

    h, w = lum.shape[:2]
    ys, xs = np.mgrid[0:h, 0:w].astype(np.float32)
    m = np.zeros((h, w), dtype=np.float32)
    widths = []
    for x, y, bw, bh in boxes:
        cx, cy = (x + bw / 2) * w, (y + bh / 2 + _FACE_DOWN * bh) * h
        rx, ry = max(1.0, _FACE_RX * bw * w), max(1.0, _FACE_RY * bh * h)
        d = np.sqrt(((xs - cx) / rx) ** 2 + ((ys - cy) / ry) ** 2)
        t = np.clip((d - _FACE_FADE[0]) / (_FACE_FADE[1] - _FACE_FADE[0]), 0.0, 1.0)
        m = np.maximum(m, 1.0 - t * t * (3.0 - 2.0 * t))
        widths.append(bw * w)
    r = int(min(max(2, round(0.5 * min(widths))), max(2, round(max(h, w) * _REGION_RADIUS))))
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
    as (lowest stops, step, flat table), so the change is one lookup a pixel."""
    lo, hi = float(stops.min()), float(stops.max())
    step = max((hi - lo) / (_TABLE_STEPS - 1), 1e-6)
    g = np.exp2(lo + step * np.arange(_TABLE_STEPS, dtype=np.float64))[:, None]
    lin = _lin_in(8).astype(np.float64)[None, :]
    lin = lin * g / (1.0 + (g - 1.0) * lin)
    enc = np.where(lin <= 0.0031308, lin * 12.92, 1.055 * np.power(lin, 1 / 2.4) - 0.055)
    return lo, step, np.rint(np.clip(enc, 0, 1) * 255.0).astype(np.uint8).ravel()


def apply_regions(a: np.ndarray, highlights: float, shadows: float, faces: float = 0.0,
                  boxes: list | None = None) -> np.ndarray:
    """Highlights, shadows and the faces' lift on an upright RGB array of 8 or
    16 bits a colour; the same type comes back. `boxes` are the faces to lift
    (face_boxes), looked for here when not given."""
    regions = abs(highlights) >= 1e-6 or abs(shadows) >= 1e-6
    if not regions and faces < 1e-6:
        return a
    import cv2

    bits = 16 if a.dtype == np.uint16 else 8
    top = float((1 << bits) - 1)
    lum = _small_lum(a, top)
    lit = face_map(lum, face_boxes(a) if boxes is None else boxes) if faces >= 1e-6 else None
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
            lo, step, t = table
            i = np.rint((m - lo) / step).astype(np.int32)[..., None] * 256
            out[y:y + rows] = t[i + part]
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
    """The picture after the adjustment's quarter turns (clockwise)."""
    how = _TURNS.get(int(round((adj or {}).get("turn", 0.0))) % 4)
    return im.transpose(how) if how else im


def apply_tone(im: Image.Image, adj: dict | None) -> Image.Image:
    """Turning, leveling, exposure, contrast, highlights, shadows, the faces'
    lift and saturation on an RGB image."""
    if not adj or tone_neutral(adj):
        return im
    im = turned(im, adj)
    if abs(adj.get("angle", 0.0)) >= 1e-6:
        from photofocus import level

        im = level.straighten(im, adj["angle"])
    lut = _tone_lut(adj)
    if lut is not None:
        im = im.point(lut * 3)
    if any(abs(adj.get(k, 0.0)) >= 1e-6 for k in ("highlights", "shadows", "faces")):
        im = Image.fromarray(apply_regions(np.asarray(im.convert("RGB")), adj["highlights"], adj["shadows"],
                                           adj.get("faces", 0.0)))
    if abs(adj["saturation"]) >= 1e-6:
        im = ImageEnhance.Color(im).enhance(1.0 + adj["saturation"])
    return im


# --- the same, at 16 bits a colour ---------------------------------------------
#
# A RAW converted from its sensor data arrives with 65,536 levels a colour. The
# adjustments below are made on those, and the picture is cut to the 256 of a
# JPEG once, at the end (to8): cutting first and adjusting afterwards leaves
# steps in skies and plain walls when contrast is raised.

_TO8 = np.round(np.arange(65536, dtype=np.float64) / 257.0).astype(np.uint8)
_ROWS = 512   # rows worked on at a time, to keep memory down on 45-megapixel pictures


def to8(a: np.ndarray) -> np.ndarray:
    """A 16-bit picture rounded to 8 bits."""
    return _TO8[a] if a.dtype == np.uint16 else a


def apply_tone16(a: np.ndarray, adj: dict | None) -> np.ndarray:
    """`apply_tone` for an upright RGB picture held as a 16-bit array: turning,
    leveling, exposure, contrast, highlights, shadows and faces, and
    saturation, in that order."""
    if not adj or tone_neutral(adj):
        return a
    k = int(round(adj.get("turn", 0.0))) % 4
    if k:
        a = np.ascontiguousarray(np.rot90(a, k=-k))   # clockwise
    if abs(adj.get("angle", 0.0)) >= 1e-6:
        from photofocus import level

        a = level.straighten16(a, adj["angle"])
    curve = _tone_curve(adj, 65536)
    if curve is not None:
        a = np.round(curve * 65535.0).astype(np.uint16)[a]
    a = apply_regions(a, adj.get("highlights", 0.0), adj.get("shadows", 0.0), adj.get("faces", 0.0))
    if abs(adj["saturation"]) >= 1e-6:
        # As Pillow's colour control does it: away from (or towards) the grey of each pixel.
        f = np.float32(1.0 + adj["saturation"])
        grey = np.array([0.299, 0.587, 0.114], dtype=np.float32)
        out = np.empty_like(a)
        for y in range(0, a.shape[0], _ROWS):
            part = a[y:y + _ROWS].astype(np.float32)
            g = (part @ grey)[..., None]
            out[y:y + _ROWS] = np.clip(np.rint(g + f * (part - g)), 0, 65535).astype(np.uint16)
        a = out
    return a
