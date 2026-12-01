"""Skin colour before and after the automatic white balance, photo by photo.
Scans the folder (unless --no-scan), then for every kept photo with faces
prints the main faces' skin in CIELAB (lightness L, hue angle in degrees,
chroma) as the picture is and as the automatic white balance leaves it, with
the gains applied. Writes the same rows to <folder>/../<name>-skin.csv.

Usage: skin_measure.py <folder> [--no-scan]"""
import csv
import math
import sys
from pathlib import Path

import numpy as np

from photofocus import adjust, db, fix, imaging, jobs, runtime, stance
runtime.setup()

root = Path(sys.argv[1])
conn = db.connect(root)
if "--no-scan" not in sys.argv:
    jobs._scan(jobs.Job(root, "test"), conn, root, {})

_M = np.array([[0.4124, 0.3576, 0.1805], [0.2126, 0.7152, 0.0722], [0.0193, 0.1192, 0.9505]])
_WHITE = np.array([0.95047, 1.0, 1.08883])


def lab(lin):
    """CIELAB of one linear sRGB colour."""
    xyz = _M @ lin / _WHITE
    f = np.where(xyz > 0.008856, np.cbrt(xyz), 7.787 * xyz + 16 / 116)
    return 116 * f[1] - 16, 500 * (f[0] - f[1]), 200 * (f[1] - f[2])


def skin(rgb, boxes):
    """Linear RGB of the main faces' skin, weighted by face size, or None."""
    big = max(b[2] for b in boxes)
    acc, wsum = np.zeros(3), 0.0
    for x, y, w, h, *_ in boxes:
        if w < 0.35 * big:
            continue
        part = rgb[int(max(0, y + 0.3 * h)):int(y + 0.8 * h), int(max(0, x + 0.25 * w)):int(x + 0.75 * w)]
        px = part.reshape(-1, 3).astype(np.float32) / 255.0
        luma = px @ np.array([0.2126, 0.7152, 0.0722])
        px = px[(luma > 0.08) & (luma < 0.95)]
        if len(px) < 50:
            continue
        lin = np.median(fix._srgb_to_linear(px), axis=0)
        acc += lin * w * w
        wsum += w * w
    return acc / wsum if wsum else None


def gained(lin, g):
    k = np.array([math.exp(g[0]), 1.0, math.exp(g[1])])
    k /= 0.2126 * k[0] + 0.7152 * k[1] + 0.0722 * k[2]
    return lin * k


rows = []
with stance._Lent() as reader:
    for it in fix._candidates(conn):
        found = fix.scene_item(conn, root, it["id"])
        if found is None:
            continue
        it = found[0]
        if it.get("develop"):
            continue
        im = imaging.load_upright(root, it["id"], it["rel_path"], it["kind"], it["orientation"], 2048)
        if im is None:
            continue
        rgb = np.asarray(im.convert("RGB"))
        boxes = [b for b in reader._detect(rgb) if b[2] >= 24]
        if not boxes:
            continue
        s = skin(rgb, boxes)
        if s is None:
            continue
        g = fix._gains_for(it, adjust.DEFAULT) or (0.0, 0.0)
        own = it.get("est") or (0.0, 0.0)
        out = {"file": Path(it["rel_path"]).name, "faces": len(boxes), "wb": it.get("wb_mode"),
               "scene_n": it.get("scene_n", 1), "lr": round(g[0], 3), "lb": round(g[1], 3),
               "own_lr": round(own[0], 3), "own_lb": round(own[1], 3)}
        for tag, lin in (("", s), ("_after", gained(s, g))):
            L, a, b = (float(v) for v in lab(lin))
            out |= {f"L{tag}": round(L, 1), f"hue{tag}": round(math.degrees(math.atan2(b, a)), 1),
                    f"chroma{tag}": round(math.hypot(a, b), 1),
                    f"rg{tag}": round(math.log(lin[0] / lin[1]), 3), f"bg{tag}": round(math.log(lin[2] / lin[1]), 3)}
        rows.append(out)
        print(out, flush=True)

if rows:
    dest = root.parent / f"{root.name}-skin.csv"
    with open(dest, "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0]))
        w.writeheader()
        w.writerows(rows)
    hb = np.array([r["hue"] for r in rows])
    ha = np.array([r["hue_after"] for r in rows])
    print(f"\n{len(rows)} photos with faces; hue before {np.percentile(hb, [5, 25, 50, 75, 95]).round(1)}"
          f" after {np.percentile(ha, [5, 25, 50, 75, 95]).round(1)}; moved > 5 deg: "
          f"{int((abs(ha - hb) > 5).sum())}, > 10 deg: {int((abs(ha - hb) > 10).sum())}")
conn.close()
