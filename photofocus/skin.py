"""Skin as a check on the automatic white balance.

When the camera chose its own white balance and the faces in its picture look
like ordinary skin, the camera most likely got the light right. A large
correction then usually means the estimate was fooled by the scene, such as a
wall of warm-coloured cloth behind the people, and it would pull the faces
grey or cold. So the correction is shortened, along its own direction, until
the faces' colour moves no more than CAP. Skin never pushes a correction: it
can only hold one back, and only for a camera on auto white balance, since a
preset (Shade in sunshine, say) may be the very thing that is wrong.

Measured 2026-12-01 on six shoots (see PLAN.md, item 6): the skin of about
1,140 photos' faces, under the camera's own colour, has a hue of 47-50 degrees
(CIELAB) in every shoot."""

from __future__ import annotations

import math

import numpy as np

CAP = 6.0                 # largest move of the faces' colour (CIELAB a*, b*)
_HUE = (35.0, 62.0)       # ordinary skin's hue, degrees
_SAT = (0.30, 0.90)       # ... its chroma against its lightness
_LIGHT = (20.0, 80.0)     # faces darker or lighter than this are not read
_LEAST_CHROMA = 8.0       # less colour than this is no reading (black and white, grey light)
_STEPS = 40               # the correction is tried in steps of 1/40

_M = np.array([[0.4124, 0.3576, 0.1805], [0.2126, 0.7152, 0.0722], [0.0193, 0.1192, 0.9505]])
_WHITE = np.array([0.95047, 1.0, 1.08883])


def _lab(lin: np.ndarray) -> tuple[float, float, float]:
    """CIELAB (D65) of one colour in linear sRGB."""
    xyz = _M @ lin / _WHITE
    f = np.where(xyz > 0.008856, np.cbrt(xyz), 7.787 * xyz + 16 / 116)
    return float(116 * f[1] - 16), float(500 * (f[0] - f[1])), float(200 * (f[1] - f[2]))


def _linear(u: np.ndarray) -> np.ndarray:
    return np.where(u <= 0.04045, u / 12.92, ((u + 0.055) / 1.055) ** 2.4)


def reading(im) -> np.ndarray | None:
    """The colour of the main faces' skin in an upright picture, in linear
    sRGB, the larger faces counting for more; None when it has none. Background
    faces are left out, as everywhere else. The middle of each face is read
    (cheeks and nose), without the darkest and lightest pixels (eyes, teeth,
    shine)."""
    from photofocus import faces, stance

    rgb = np.asarray(im.convert("RGB"))
    least = faces._MIN_FACE_PX * max(rgb.shape[:2]) / faces.ANALYSIS_EDGE
    try:
        with stance._Lent() as reader:
            boxes = [b for b in reader._detect(rgb) if b[2] >= least]
    except Exception:  # noqa: BLE001 - no face model: no reading
        return None
    if not boxes:
        return None
    biggest = max(b[2] for b in boxes)
    total, weight = np.zeros(3), 0.0
    for x, y, w, h, _score in boxes:
        if w < faces._BACKGROUND_RATIO * biggest:
            continue
        part = rgb[int(max(0, y + 0.3 * h)):int(max(0, y + 0.8 * h)),
                   int(max(0, x + 0.25 * w)):int(max(0, x + 0.75 * w))]
        px = part.reshape(-1, 3).astype(np.float32) / 255.0
        luma = px @ np.array([0.2126, 0.7152, 0.0722], dtype=np.float32)
        px = px[(luma > 0.08) & (luma < 0.95)]
        if len(px) < 50:
            continue
        total += np.median(_linear(px), axis=0) * w * w
        weight += w * w
    return total / weight if weight else None


def typical(lin: np.ndarray | None) -> bool:
    """Whether a reading looks like ordinary skin in ordinary light."""
    if lin is None:
        return False
    L, a, b = _lab(lin)
    c = math.hypot(a, b)
    if not (_LIGHT[0] <= L <= _LIGHT[1]) or c < _LEAST_CHROMA:
        return False
    hue = math.degrees(math.atan2(b, a))
    return _HUE[0] <= hue <= _HUE[1] and _SAT[0] <= c / L <= _SAT[1]


def _corrected(lin: np.ndarray, gains: tuple[float, float]) -> np.ndarray:
    """A colour with (log red, log blue) gains applied as fix._apply_gains does,
    overall brightness kept."""
    k = np.array([math.exp(gains[0]), 1.0, math.exp(gains[1])])
    return lin * k / (0.2126 * k[0] + 0.7152 * k[1] + 0.0722 * k[2])


def moved(lin: np.ndarray, gains: tuple[float, float]) -> float:
    """How far a correction moves this colour (CIELAB a*, b*)."""
    _, a0, b0 = _lab(lin)
    _, a1, b1 = _lab(_corrected(lin, gains))
    return math.hypot(a1 - a0, b1 - b0)


def hold(lin: np.ndarray | None, gains: tuple[float, float] | None) -> float | None:
    """The share of the correction (0-1) that keeps typical skin within CAP of
    where the camera put it; 1 when the whole of it does; None when the skin
    gives no reading to judge by."""
    if gains is None or not typical(lin):
        return None
    for i in range(_STEPS, -1, -1):
        t = i / _STEPS
        if moved(lin, (t * gains[0], t * gains[1])) <= CAP:
            return t
    return 0.0
