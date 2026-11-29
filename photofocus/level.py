"""Leveling: turning a photo a few degrees so that what should be level is.

`straighten` does the turning. The picture is rotated about its centre and then
trimmed to the largest upright rectangle of the same shape that fits inside the
turned frame, so no empty corners show. A 2 degree turn of a 3:2 photo trims
about 5% from each side.

`suggest` proposes an angle. It looks for long straight edges that are nearly
horizontal or nearly vertical (a horizon, a table edge, door frames, walls) and
measures how far they lean. It answers only when those edges agree with one
another; a photo with no such lines, or with lines that disagree (a staircase, a
shot tilted on purpose), gets no suggestion rather than a wrong one. It is a
suggestion for the user to accept, never something applied unasked."""

from __future__ import annotations

import math

import numpy as np
from PIL import Image

MAX_ANGLE = 10.0      # degrees either way
_SEARCH = 8.0         # lines leaning further than this are not "nearly level"
_MIN_TURN = 0.3       # below this a photo is level enough to leave alone


def straighten(im: Image.Image, angle: float) -> Image.Image:
    """Turn the picture `angle` degrees clockwise and trim the corners away."""
    if abs(angle) < 0.05:
        return im
    w, h = im.size
    turned = im.rotate(-angle, resample=Image.BICUBIC, expand=False)
    a = math.radians(abs(angle))
    long_side, short_side = max(w, h), min(w, h)
    scale = 1.0 / (math.cos(a) + (long_side / short_side) * math.sin(a))
    cw, ch = int(w * scale) // 2 * 2, int(h * scale) // 2 * 2
    left, top = (w - cw) // 2, (h - ch) // 2
    return turned.crop((left, top, left + cw, top + ch))


def suggest(im: Image.Image) -> float | None:
    """The `angle` that would level this picture, or None when there is nothing
    clear enough to go by (or it is level already)."""
    import cv2

    small = im.convert("L")
    small.thumbnail((1024, 1024))
    grey = np.asarray(small)
    edge = max(grey.shape)
    edges = cv2.Canny(cv2.GaussianBlur(grey, (5, 5), 0), 50, 150)
    lines = cv2.HoughLinesP(edges, 1, np.pi / 720, threshold=60,
                            minLineLength=edge // 6, maxLineGap=edge // 60)
    if lines is None:
        return None
    leans, weights, level_weight = [], [], 0.0
    # (N, 1, 4) in older OpenCV, (N, 4) in newer: read either.
    for x1, y1, x2, y2 in np.asarray(lines).reshape(-1, 4):
        length = math.hypot(x2 - x1, y2 - y1)
        deg = math.degrees(math.atan2(y2 - y1, x2 - x1))   # image y runs downwards
        deg = (deg + 90.0) % 180.0 - 90.0                  # -90 .. 90, 0 = level
        if abs(deg) <= _SEARCH:
            lean, weight = deg, length * 2.0     # a horizon says more than a wall does:
            level_weight += length               # upright lines also lean with perspective
        elif abs(abs(deg) - 90.0) <= _SEARCH:
            lean, weight = (deg - 90.0 if deg > 0 else deg + 90.0), length
        else:
            continue
        leans.append(lean)
        weights.append(weight)
    if not leans or sum(weights) < edge * 1.5:
        return None
    leans, weights = np.array(leans), np.array(weights)
    order = np.argsort(leans)
    cum = np.cumsum(weights[order])
    median = float(leans[order][np.searchsorted(cum, cum[-1] / 2.0)])
    # Agreement: most of the line length must lean within a degree of the answer.
    agree = float(weights[np.abs(leans - median) <= 1.0].sum() / weights.sum())
    if agree < 0.6:
        return None
    # A line that leans clockwise on screen is levelled by turning the other way.
    angle = round(-median, 1)
    if abs(angle) < _MIN_TURN or abs(angle) > MAX_ANGLE:
        return None
    return angle
