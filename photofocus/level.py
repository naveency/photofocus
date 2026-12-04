"""Leveling: turning a photo a few degrees so that what should be level is.

`straighten` does the turning. The picture is rotated about its centre and then
trimmed to the largest upright rectangle of the same shape that fits inside the
turned frame, so no empty corners show. A 2 degree turn of a 3:2 photo trims
about 5% from each side.

`suggest` proposes an angle. It looks for long straight edges and measures how
far they lean. What stands in the picture (curtains, door frames, walls, posts,
lamp stands) counts first: those must come out upright. A camera pointed up or
down fans such lines out, leaning one way on the left and the other on the
right, so it is their lean at the middle of the frame that is measured. Lines
lying across the picture (a horizon, a table edge) back that up, and are used
on their own when nothing stands. The people standing in the picture should
come out upright as well (stance.py). They are a rougher guide than a wall, so
they are asked when the lines do not settle it: a weaker reading of the lines
is taken when the people lean the same way, and with no lines at all a clear
lean of the people is used as it is. It answers only when the edges agree with one
another; a photo with no such lines, or with lines that disagree (a staircase, a
shot tilted on purpose), gets no suggestion rather than a wrong one. Nor does
a photo where the turn and its trim would cut into a face near the edge: a
slight tilt is better than a lost face. It is a suggestion for the user to
accept, never something applied unasked."""

from __future__ import annotations

import math

import numpy as np
from PIL import Image

MAX_ANGLE = 10.0      # degrees either way
_SEARCH = 8.0         # lines leaning further than this are not "nearly level"
_SEARCH_UPRIGHT = 15.0   # upright lines may lean further: looking up or down fans them out
_MAX_FAN = 12.0       # the most that fanning may add at the edge of the frame, in degrees
_PEOPLE_AGREE = 3.0   # people standing lean this many degrees apart and still count as agreeing
_PEOPLE_AGREE_ALONE = 2.0   # ... and this close when there are no lines to back them
_PEOPLE_ALONE = 3.0   # with no lines at all, people must lean at least this far to be believed
_AGREE_BACKED = 0.35  # the share of line length that is enough when the people say the same
_AGREE = 0.6         # this share of the line length must lean within a degree of the answer
_MIN_TURN = 0.3       # below this a photo is level enough to leave alone
# A face box from the detector runs from the brows to the chin; the head is
# larger. This much of the box's height is added above (hair), below (chin)
# and to each side (ears) before asking whether the trim would cut into it.
_HEAD_TOP, _HEAD_BOTTOM, _HEAD_SIDE = 0.35, 0.15, 0.15


def _trim(w: int, h: int, angle: float) -> tuple[int, int, int, int]:
    """(left, top, right, bottom) of what is left of a w x h picture turned by
    `angle` degrees once the empty corners are trimmed away."""
    a = math.radians(abs(angle))
    long_side, short_side = max(w, h), min(w, h)
    scale = 1.0 / (math.cos(a) + (long_side / short_side) * math.sin(a))
    cw, ch = int(w * scale) // 2 * 2, int(h * scale) // 2 * 2
    left, top = (w - cw) // 2, (h - ch) // 2
    return left, top, left + cw, top + ch


def straighten(im: Image.Image, angle: float) -> Image.Image:
    """Turn the picture `angle` degrees clockwise and trim the corners away."""
    if abs(angle) < 0.05:
        return im
    return Image.fromarray(straighten_a(np.asarray(im), angle))


def straighten_a(a: np.ndarray, angle: float) -> np.ndarray:
    """`straighten` for a picture held as an array, of 8 or 16 bits a colour.
    (Pillow's own turning took 2 seconds on a 30-megapixel picture; this takes
    a tenth of one.)"""
    if abs(angle) < 0.05:
        return a
    import cv2

    h, w = a.shape[:2]
    # About the middle of the picture, counting from pixel edges.
    m = cv2.getRotationMatrix2D(((w - 1) / 2.0, (h - 1) / 2.0), -angle, 1.0)
    turned = cv2.warpAffine(a, m, (w, h), flags=cv2.INTER_CUBIC, borderMode=cv2.BORDER_CONSTANT)
    left, top, right, bottom = _trim(w, h, angle)
    return np.ascontiguousarray(turned[top:bottom, left:right])


straighten16 = straighten_a   # its name while only 16-bit pictures were handled as arrays


def cuts_face(size: tuple[int, int], angle: float, boxes) -> bool:
    """Whether turning a picture of `size` (w, h) by `angle` and trimming it
    (`straighten`) would cut away part of a head whose face is in one of
    `boxes` ((x, y, w, h) in the picture's pixels). What of a head was outside
    the frame already is not counted against the turn."""
    if abs(angle) < 0.05 or not boxes:
        return False
    w, h = size
    left, top, right, bottom = _trim(w, h, angle)
    a = math.radians(angle)
    cos, sin = math.cos(a), math.sin(a)
    cx, cy = w / 2.0, h / 2.0
    t = np.linspace(0.0, 1.0, 9)
    for x, y, fw, fh in boxes:
        x0, x1 = x - _HEAD_SIDE * fh, x + fw + _HEAD_SIDE * fh
        y0, y1 = y - _HEAD_TOP * fh, y + fh + _HEAD_BOTTOM * fh
        # Points around the edge of the head, those in the picture as shot.
        px = np.concatenate([x0 + (x1 - x0) * t, x0 + (x1 - x0) * t, np.full(9, x0), np.full(9, x1)])
        py = np.concatenate([np.full(9, y0), np.full(9, y1), y0 + (y1 - y0) * t, y0 + (y1 - y0) * t])
        seen = (px >= 0) & (px <= w) & (py >= 0) & (py <= h)
        px, py = px[seen] - cx, py[seen] - cy
        # Where they land once turned clockwise on screen (image y runs downwards).
        tx, ty = cx + px * cos - py * sin, cy + px * sin + py * cos
        if np.any((tx < left) | (tx > right) | (ty < top) | (ty > bottom)):
            return True
    return False


def _faces(im: Image.Image) -> list[tuple[float, float, float, float]]:
    """Face boxes of the picture (stance.py); none when there is no model."""
    try:
        from photofocus import stance
        return stance.face_boxes(im)
    except Exception:  # noqa: BLE001 - no face model: nothing to protect
        return []


def _lines(im: Image.Image):
    """Long straight edges of the picture as (x1, y1, x2, y2) rows, with the
    longer side of the reduced picture they were found in and its width."""
    import cv2

    small = im.convert("L")
    small.thumbnail((1024, 1024))
    grey = np.asarray(small)
    edge = max(grey.shape)
    edges = cv2.Canny(cv2.GaussianBlur(grey, (5, 5), 0), 50, 150)
    lines = cv2.HoughLinesP(edges, 1, np.pi / 720, threshold=60,
                            minLineLength=edge // 6, maxLineGap=edge // 60)
    # (N, 1, 4) in older OpenCV, (N, 4) in newer: read either.
    rows = np.zeros((0, 4)) if lines is None else np.asarray(lines).reshape(-1, 4).astype(float)
    return rows, edge, grey.shape[1]


def _upright_lean(leans: np.ndarray, weights: np.ndarray, across: np.ndarray, edge: int,
                  agree: float = 0.6, least: float = 1.5) -> float | None:
    """How far the things standing in the picture lean, in degrees, at the
    middle of the frame; None when they do not tell one story.

    `across` is where each line is, -1 at the left edge to 1 at the right. A
    camera pointed up or down fans upright lines out, so their lean changes
    steadily across the frame; only a turned camera makes them lean in the
    middle. So a straight line is fitted through lean against position, and
    its value at the middle is the answer.

    `agree` is the share of the line length that must fit, and `least` how
    much of it there must be, in picture edges."""
    if len(leans) < 3 or weights.sum() < edge * least:
        return None
    keep = np.argsort(-weights)[:80]
    l, w, u = leans[keep], weights[keep], across[keep]
    # Candidate fits: every line taken as "no fanning", and every pair of
    # lines far enough apart to show a fan. The one most line length agrees
    # with wins.
    i, j = np.triu_indices(len(l), 1)
    apart = np.abs(u[i] - u[j]) >= 0.3
    i, j = i[apart], j[apart]
    slope = np.concatenate([np.zeros(len(l)), (l[i] - l[j]) / (u[i] - u[j])])
    centre = np.concatenate([l, l[i] - slope[len(l):] * u[i]])
    ok = np.abs(slope) <= _MAX_FAN
    slope, centre = slope[ok], centre[ok]
    inside = np.abs(centre[:, None] + slope[:, None] * u[None, :] - l[None, :]) <= 1.0
    # A fan is trusted when lines on both sides of the middle show it. Seen on
    # one side only, the middle is a guess beyond the lines, and counts half.
    left, right = inside[:, u < 0] @ w[u < 0], inside[:, u >= 0] @ w[u >= 0]
    both = np.minimum(left, right) >= 0.1 * (left + right)
    best = int(np.argmax((left + right) * np.where((slope == 0) | both, 1.0, 0.5)))
    inl = inside[best]
    if w[inl].sum() < edge * least or w[inl].sum() < agree * w.sum():
        return None
    spread = float(u[inl].max() - u[inl].min())
    if spread < 0.4:
        # Lines bunched together cannot show a fan. In the middle they need
        # none; out at one side their lean may be all fan, so they say nothing.
        if abs(float(np.average(u[inl], weights=w[inl]))) > 0.4:
            return None
        return float(np.average(l[inl], weights=w[inl]))
    a, b = np.polyfit(u[inl], l[inl], 1, w=np.sqrt(w[inl]))
    return float(b) if abs(a) <= _MAX_FAN else None


def _level_lean(leans: np.ndarray, weights: np.ndarray, edge: int) -> float | None:
    """How far the lines lying across the picture lean, or None when they
    disagree or there are too few."""
    if not len(leans) or weights.sum() < edge * 1.5:
        return None
    order = np.argsort(leans)
    cum = np.cumsum(weights[order])
    median = float(leans[order][np.searchsorted(cum, cum[-1] / 2.0)])
    near = np.abs(leans - median) <= 1.0
    if weights[near].sum() < _AGREE * weights.sum():
        return None
    return float(np.average(leans[near], weights=weights[near]))


def _people(im: Image.Image) -> tuple[np.ndarray, np.ndarray]:
    """(leans, weights) of the people standing in the picture (stance.py)."""
    try:
        from photofocus import stance
        people = stance.leans(im)
    except Exception:  # noqa: BLE001 - no model, no people: there is simply no suggestion from them
        people = []
    return np.array([p[0] for p in people]), np.array([p[1] for p in people])


def _people_lean(leans: np.ndarray, weights: np.ndarray, within: float) -> float | None:
    """Roughly how far the people standing in the picture lean, or None when
    there are fewer than two or they are not `within` that many degrees of
    one another.

    Rough is the word: right about which way, a few degrees out about how
    far, and a level photo of people at ease can read as 2 or 3 degrees off."""
    if len(leans) < 2:
        return None
    order = np.argsort(leans)
    cum = np.cumsum(weights[order])
    median = float(leans[order][np.searchsorted(cum, cum[-1] / 2.0)])
    near = np.abs(leans - median) <= within
    if near.sum() < 2 or weights[near].sum() < _AGREE * weights.sum():
        return None
    return float(np.average(leans[near], weights=weights[near]))


def suggest(im: Image.Image) -> float | None:
    """The `angle` that would level this picture, or None when there is nothing
    clear enough to go by (or it is level already)."""
    return suggest_why(im)[0]


def suggest_why(im: Image.Image) -> tuple[float | None, str]:
    """(`angle` or None, what it was judged by): "upright" (lines that stand,
    such as walls and door frames), "level" (lines that lie across, such as a
    horizon or a table edge), "both", "people" (the people standing in it,
    alone or backing a weak reading of the lines), or, with no angle, "level_already" (it
    leans by less than is worth turning), "faces" (turning it would cut into a
    face near the edge) or "nothing" (nothing clear enough)."""
    rows, edge, width = _lines(im)
    if not len(rows):
        return None, "nothing"
    dx, dy = rows[:, 2] - rows[:, 0], rows[:, 3] - rows[:, 1]
    length = np.hypot(dx, dy)
    deg = (np.degrees(np.arctan2(dy, dx)) + 90.0) % 180.0 - 90.0   # -90 .. 90, 0 = level; image y runs downwards
    flat = np.abs(deg) <= _SEARCH
    tall = np.abs(np.abs(deg) - 90.0) <= _SEARCH_UPRIGHT
    upright_lean = np.where(deg > 0, deg - 90.0, deg + 90.0)[tall]
    across = ((rows[:, 0] + rows[:, 2]) / 2.0 / width * 2.0 - 1.0)[tall]

    standing = _upright_lean(upright_lean, length[tall], across, edge)
    lying = _level_lean(deg[flat], length[flat], edge)
    if standing is not None and lying is not None and abs(standing - lying) <= 1.0:
        lean = (standing * length[tall].sum() + lying * length[flat].sum()) / (length[tall].sum() + length[flat].sum())
        basis = "both"
    elif standing is not None:
        # Where the two disagree, what stands is believed: a line lying across
        # the picture also leans whenever it is seen from one side.
        lean = standing
        basis = "upright"
    else:
        # The lines alone do not settle it. The people standing in the picture
        # should come out upright too, and they are asked next: a reading of
        # the lines too weak to stand alone is taken when the people back it.
        who = _people(im)
        people = _people_lean(*who, _PEOPLE_AGREE)
        alone = _people_lean(*who, _PEOPLE_AGREE_ALONE)
        weak = _upright_lean(upright_lean, length[tall], across, edge, agree=_AGREE_BACKED, least=1.0)
        backed = lambda v: v is not None and people is not None and abs(v - people) <= _PEOPLE_AGREE
        if backed(weak):
            lean, basis = weak, "people"
        elif backed(lying):
            lean, basis = lying, "people"
        elif alone is not None and weak is None and lying is None and abs(alone) >= _PEOPLE_ALONE:
            lean, basis = round(alone * 2.0) / 2.0, "people"      # nothing but the people to go by
        elif people is None and lying is not None and length[flat].sum() >= length[tall].sum():
            lean, basis = lying, "level"
        else:
            return None, "nothing"
    # A line that leans clockwise on screen is levelled by turning the other way.
    angle = round(-lean, 1)
    if abs(angle) < _MIN_TURN:
        return None, "level_already"
    if abs(angle) > MAX_ANGLE:
        return None, "nothing"
    if cuts_face(im.size, angle, _faces(im)):
        return None, "faces"
    return angle, basis
