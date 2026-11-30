"""The conversion as photofocus now runs it, on the 16 photos, against the camera's JPEG."""
import io, json, sys, time
from pathlib import Path

import cv2
import numpy as np
from PIL import Image

from photofocus import runtime
runtime.setup()
from photofocus import adjust, rawengine as R

S = Path(sys.argv[1])
OUT = S / "final"
OUT.mkdir(exist_ok=True)
W = np.array([0.2126, 0.7152, 0.0722], dtype=np.float32)


def flat_noise(y):
    h, w = y.shape
    y = y[h // 4: 3 * h // 4, w // 4: 3 * w // 4]
    h, w = (y.shape[0] // 32) * 32, (y.shape[1] // 32) * 32
    b = y[:h, :w].reshape(h // 32, 32, w // 32, 32).swapaxes(1, 2).reshape(-1, 1024)
    sd = np.sort(b.std(axis=1))
    return float(np.median(sd[: max(1, len(sd) // 10)]))


def edges(y):
    h, w = y.shape
    y = y[h // 4: 3 * h // 4, w // 4: 3 * w // 4]
    small = cv2.resize(y, (y.shape[1] // 4, y.shape[0] // 4), interpolation=cv2.INTER_AREA)
    g = np.hypot(cv2.Sobel(small, cv2.CV_32F, 1, 0), cv2.Sobel(small, cv2.CV_32F, 0, 1))
    mask = cv2.resize((g >= np.percentile(g, 90)).astype(np.uint8), (y.shape[1], y.shape[0]),
                      interpolation=cv2.INTER_NEAREST).astype(bool)
    full = np.hypot(cv2.Sobel(y, cv2.CV_32F, 1, 0, ksize=3), cv2.Sobel(y, cv2.CV_32F, 0, 1, ksize=3))
    return float(full[mask].mean())


def rings(cam, eng):
    c, e = R._small_luma(cam), R._small_luma(eng)
    if c.shape != e.shape:
        e = cv2.resize(e, (c.shape[1], c.shape[0]), interpolation=cv2.INTER_AREA)
    x = R._x_of(*c.shape)
    ok = (c > 20) & (c < 235) & (e > 20) & (e < 235)
    out = []
    for lo, hi in ((0, 0.12), (0.6, 1.01)):
        m = ok & (x >= lo) & (x < hi)
        out.append(float(np.median((c - e)[m])) if m.sum() > 100 else float("nan"))
    return out


print(f"{'photo':9} {'camera':16} {'ISO':>5} | whole frame | centre corner | noise x | edges x | corners fitted | s")
for src in sorted((S / "raw16").glob("*.CR3")):
    rec = json.loads(runtime.exiftool(["-j", "-n", "-ISO", "-Model", "-Orientation", str(src)], text=True).stdout)[0]
    data = runtime.exiftool(["-b", "-JpgFromRaw", str(src)]).stdout
    cam = Image.open(io.BytesIO(data)).convert("RGB")
    t = {3: Image.Transpose.ROTATE_180, 6: Image.Transpose.ROTATE_270, 8: Image.Transpose.ROTATE_90}.get(rec.get("Orientation"))
    cam = cam.transpose(t) if t else cam
    like = cam.copy()
    like.thumbnail((512, 512))
    t0 = time.perf_counter()
    a16, _ = R.develop16(src, rec.get("ISO"), None, 0.0, like=None)
    fit = R.corner_fit(like, a16)
    if fit:
        a16 = R.match_corners(a16, fit)
    secs = time.perf_counter() - t0
    a = adjust.to8(a16)
    cam = np.asarray(cam)
    yc, ye = cam.astype(np.float32) @ W, a.astype(np.float32) @ W
    r = rings(cam, a)
    print(f"{src.stem:9} {rec['Model'].replace('Canon ', ''):16} {rec['ISO']:>5} | {float(a.mean() - cam.mean()):+6.1f}      | {-r[0]:+5.1f} {-r[1]:+5.1f}   | "
          f"{flat_noise(ye) / max(flat_noise(yc), 0.01):5.1f}   | {edges(ye) / edges(yc):5.2f}   | "
          + (f"x{1 + fit[0] + fit[1]:.2f} at the corner" if fit else "left alone       ") + f" | {secs:.1f}")
    Image.fromarray(a).save(OUT / f"{src.stem}-new.jpg", quality=95)
