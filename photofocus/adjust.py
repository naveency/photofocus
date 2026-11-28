"""Per-photo adjustments made by hand in the app, applied by `fix` on top of the
automatic white balance. Originals are never touched; these only change what is
written to _fixed/.

  amount      how much of the automatic white-balance correction to use
              (0 = none, 1 = as computed, 2 = twice as far)
  temp        cooler (-1) .. warmer (+1)
  tint        greener (-1) .. more magenta (+1)
  exposure    in stops, -2 .. +2 (brightening rolls highlights off, never clips)
  contrast    -1 .. +1
  saturation  -1 (black and white) .. +1 (twice as colourful)
"""

from __future__ import annotations

import json

import numpy as np
from PIL import Image, ImageEnhance

DEFAULT = {"amount": 1.0, "temp": 0.0, "tint": 0.0,
           "exposure": 0.0, "contrast": 0.0, "saturation": 0.0}
RANGES = {"amount": (0.0, 2.0), "temp": (-1.0, 1.0), "tint": (-1.0, 1.0),
          "exposure": (-2.0, 2.0), "contrast": (-1.0, 1.0), "saturation": (-1.0, 1.0)}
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
    return out


def is_default(adj: dict) -> bool:
    return all(abs(adj[k] - v) < 1e-6 for k, v in DEFAULT.items())


def tone_neutral(adj: dict) -> bool:
    return all(abs(adj[k]) < 1e-6 for k in ("exposure", "contrast", "saturation"))


def sig(adj: dict) -> str:
    """Canonical text form, '' when nothing is adjusted. Stored with each fixed
    file so a later change to the adjustment is noticed."""
    changed = {k: adj[k] for k in sorted(DEFAULT) if abs(adj[k] - DEFAULT[k]) >= 1e-6}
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


def save(conn, file_ids: list[int], raw: dict | None) -> dict:
    """Store one adjustment for the given photos (removing the row when it is
    back to the defaults). Returns the normalised adjustment."""
    adj = normalise(raw)
    for fid in file_ids:
        if is_default(adj):
            conn.execute("DELETE FROM adjust WHERE file_id=?", (fid,))
        else:
            conn.execute("INSERT OR REPLACE INTO adjust (file_id, params) VALUES (?,?)",
                         (fid, json.dumps(adj)))
    conn.commit()
    return adj


def _tone_lut(adj: dict) -> list[int] | None:
    ev, c = adj["exposure"], adj["contrast"]
    if abs(ev) < 1e-6 and abs(c) < 1e-6:
        return None
    x = np.arange(256, dtype=np.float64) / 255.0
    if abs(ev) >= 1e-6:
        lin = np.where(x <= 0.04045, x / 12.92, ((x + 0.055) / 1.055) ** 2.4)
        g = 2.0 ** ev
        # Brightening follows a shoulder so white stays white and nothing clips.
        lin = lin * g / (1.0 + (g - 1.0) * lin) if g > 1 else lin * g
        x = np.where(lin <= 0.0031308, lin * 12.92, 1.055 * np.power(lin, 1 / 2.4) - 0.055)
    if c > 0:
        s = x * x * (3 - 2 * x)
        s = s * s * (3 - 2 * s)          # a firm S-curve around mid-grey
        x = x + c * (s - x)
    elif c < 0:
        x = 0.5 + (x - 0.5) * (1 + 0.7 * c)
    return np.round(np.clip(x, 0, 1) * 255.0).astype(np.uint8).tolist()


def apply_tone(im: Image.Image, adj: dict | None) -> Image.Image:
    """Exposure, contrast and saturation on an RGB image."""
    if not adj or tone_neutral(adj):
        return im
    lut = _tone_lut(adj)
    if lut is not None:
        im = im.point(lut * 3)
    if abs(adj["saturation"]) >= 1e-6:
        im = ImageEnhance.Color(im).enhance(1.0 + adj["saturation"])
    return im
