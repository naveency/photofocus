"""Does adjusting at 16 bits and cutting to 8 once leave fewer gaps than
cutting to 8 first and adjusting afterwards (as before)?"""
import json, sys
from pathlib import Path

import numpy as np
from PIL import Image

from photofocus import runtime
runtime.setup()
from photofocus import adjust, rawengine as R

S = Path(sys.argv[1])
for name, adj in (("7C2A1282", {"contrast": 0.8}), ("179A1238", {"contrast": 0.6, "saturation": 0.3}),
                  ("7C2A1305", {"contrast": -0.6})):
    src = S / "raw16" / f"{name}.CR3"
    iso = json.loads(runtime.exiftool(["-j", "-n", "-ISO", str(src)], text=True).stdout)[0]["ISO"]
    a16, _ = R.develop16(src, iso, None, 0.0)
    full = adjust.DEFAULT | adj
    new = adjust.to8(adjust.apply_tone16(a16, full))
    old = np.asarray(adjust.apply_tone(Image.fromarray(adjust.to8(a16)), full))
    line = f"{name} {adj}:"
    for label, out in (("8-bit then adjust", old), ("16-bit, cut once", new)):
        gaps = []
        for c in range(3):
            hist = np.bincount(out[..., c].ravel(), minlength=256)
            used = np.nonzero(hist)[0]
            lo, hi = used[0], used[-1]
            gaps.append(int((hist[lo:hi + 1] == 0).sum()))
        # spikes: a level holding far more or fewer pixels than its neighbours (combing)
        h = np.bincount(out[..., 1].ravel(), minlength=256).astype(np.float64)[8:248]
        comb = float(np.mean(np.abs(h[1:-1] - (h[:-2] + h[2:]) / 2) / np.maximum((h[:-2] + h[2:]) / 2, 1)))
        line += f"\n    {label:18} unused levels inside the range (R, G, B): {gaps}   unevenness between neighbouring levels: {comb:.3f}"
    print(line + f"\n    mean difference between the two: {np.abs(new.astype(int) - old.astype(int)).mean():.2f} levels")
