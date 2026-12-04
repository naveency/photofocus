"""Checks of the adjustment code on made-up pictures (no photos needed):

  * turning, mirroring and cropping: `quarter` and `mirrored` give the picture
    the user would see turned or mirrored, crop and leveling included;
  * 8-bit and 16-bit pictures go the same way (to within a level);
  * a written JPEG keeps the EXIF block and colour profile it is given;
  * a kept-open exiftool gives what a fresh one gives.

    adjust_check.py [<scratch folder>]

Prints one line a check and ends with the number that failed."""
import io
import sys
import tempfile
from pathlib import Path

import numpy as np
from PIL import Image

from photofocus import adjust, fix, level, runtime

runtime.setup()
failed = 0


def check(name, ok, detail=""):
    global failed
    failed += 0 if ok else 1
    print(f"{'ok  ' if ok else 'FAIL'} {name}{' ' + detail if detail else ''}")


rng = np.random.default_rng(3)
h, w = 400, 600
ys, xs = np.mgrid[0:h, 0:w]
a = np.stack([xs * 255 // w, ys * 255 // h, (xs + ys) % 256], axis=2).astype(np.uint8)
a[40:90, 60:160] = (250, 20, 20)       # a red block top left, so every turn and mirror shows
a[300:330, 500:560] = (20, 20, 250)    # and a blue one bottom right
im = Image.fromarray(a)
N = adjust.normalise

# --- the frame: turn, mirror, crop -------------------------------------------------
adj = N({"crop_l": 0.1, "crop_t": 0.2, "crop_r": 0.05, "crop_b": 0.15, "exposure": 0.3})
seen = adjust.apply_tone_a(a, adj)
for name, turn, np_turn in (("quarter turn clockwise", True, -1), ("quarter turn anticlockwise", False, 1)):
    for flip in (0.0, 1.0):
        start = N(adj | {"flip": flip})
        before = adjust.apply_tone_a(a, start)
        after = adjust.apply_tone_a(a, N(adjust.quarter(start, turn)))
        check(f"{name}{', mirrored' if flip else ''}", np.array_equal(after, np.rot90(before, np_turn)))
    four = adj
    for _ in range(4):
        four = N(adjust.quarter(four, turn))
    check(f"four times a {name} is none", adjust.sig(four) == adjust.sig(adj))
for turn in (0.0, 1.0, 2.0, 3.0):
    start = N(adj | {"turn": turn})
    check(f"mirror at turn {turn:.0f}", np.array_equal(adjust.apply_tone_a(a, N(adjust.mirrored(start))),
                                                        adjust.apply_tone_a(a, start)[:, ::-1]))
tilted = N(adj | {"angle": 3.0})
got = adjust.apply_tone_a(a, N(adjust.mirrored(tilted))).astype(int)
want = adjust.apply_tone_a(a, tilted)[:, ::-1].astype(int)
check("mirror of a leveled picture", got.shape == want.shape and np.abs(got - want).mean() < 1.0,
      f"(mean difference {np.abs(got - want).mean():.2f} levels)" if got.shape == want.shape else "(sizes differ)")
check("crop size", seen.shape[:2] == (round(h * 0.65), round(w * 0.85)), str(seen.shape[:2]))
check("crop sides may not meet", N({"crop_l": 0.7, "crop_r": 0.7})["crop_l"] + N({"crop_l": 0.7, "crop_r": 0.7})["crop_r"] <= 0.9001)
check("only the frame set counts as not adjusted", adjust.framed_only(N({"turn": 1, "flip": 1, "crop_l": 0.2}))
      and not adjust.framed_only(N({"turn": 1, "exposure": 0.2})) and not adjust.framed_only(N({"angle": 1.0})))
check("the Pillow way gives the same", np.array_equal(np.asarray(adjust.apply_tone(im, adj)), seen))
check("turned() is the way up the array path uses",
      np.array_equal(np.asarray(adjust.turned(im, N({"turn": 1, "flip": 1}))),
                     adjust.apply_tone_a(a, N({"turn": 1, "flip": 1}))))

# --- 8 and 16 bits agree --------------------------------------------------------
full = N({"exposure": 0.4, "contrast": 0.3, "highlights": -0.4, "shadows": 0.3, "saturation": 0.25, "angle": -2.0,
          "turn": 1, "flip": 1, "crop_l": 0.1, "crop_b": 0.1})
a16 = a.astype(np.uint16) * 257
out8 = adjust.apply_tone_a(a, full).astype(int)
out16 = adjust.to8(adjust.apply_tone_a(a16, full)).astype(int)
d = np.abs(out8 - out16)
check("8 and 16 bits agree", out8.shape == out16.shape and d.mean() < 0.6 and np.percentile(d, 99.9) <= 3,
      f"(mean {d.mean():.2f}, worst {d.max()} levels)")
big = rng.integers(0, 65536, (64, 64, 3), dtype=np.uint16)
check("to8 rounds as its table does", np.array_equal(adjust.to8(big), adjust._TO8[big]))
check("leveling trims as planned", level.straighten_a(a, 2.0).shape[:2] ==
      (level._trim(w, h, 2.0)[3] - level._trim(w, h, 2.0)[1], level._trim(w, h, 2.0)[2] - level._trim(w, h, 2.0)[0]))

# --- a written JPEG ---------------------------------------------------------------
scratch = Path(sys.argv[1]) if len(sys.argv) > 1 else Path(tempfile.mkdtemp(prefix="photofocus-check-"))
scratch.mkdir(parents=True, exist_ok=True)
exif = Image.Exif()
exif[0x010F], exif[0x0112] = "A camera maker", 6
buf = io.BytesIO()
profile = bytes(range(256)) * 600   # 153,600 bytes: three blocks
im.save(buf, "JPEG", exif=exif.tobytes(), icc_profile=profile)
with Image.open(io.BytesIO(buf.getvalue())) as back:
    held_exif, held_icc = back.info["exif"], back.info["icc_profile"]
dest = scratch / "check.jpg"
fix._save_jpeg(a, dest, held_exif, held_icc)
with Image.open(dest) as back:
    d = np.abs(np.asarray(back.convert("RGB")).astype(int) - a)
    check("written JPEG is the picture", back.size == (w, h) and d.mean() < 2.0, f"(mean error {d.mean():.2f} levels)")
    check("written JPEG keeps its EXIF", back.getexif().get(0x010F) == "A camera maker")
    check("written JPEG keeps its colour profile", back.info.get("icc_profile") == profile)
fix._save_jpeg(a, dest)
with Image.open(dest) as back:
    check("written JPEG without either opens", back.size == (w, h) and "icc_profile" not in back.info)

# A JPEG that lies on its side by its EXIF is written upright.
src = scratch / "side.jpg"
im.save(src, "JPEG", exif=exif.tobytes(), quality=95)
fix._correct_image(src, dest, None, N({"crop_t": 0.5}))
with Image.open(dest) as back:
    check("a JPEG on its side is cropped as it is seen", back.size == (h, w // 2) and back.getexif().get(0x0112) in (None, 1),
          f"{back.size}, orientation {back.getexif().get(0x0112)}")

# --- exiftool kept open -------------------------------------------------------------
try:
    plain = runtime.exiftool(["-s3", "-Make", str(src)]).stdout
    kept = [runtime.exiftool_kept(["-s3", "-Make", str(src)]) for _ in range(3)]
    check("kept-open exiftool answers as a fresh one", all(k == plain for k in kept) and b"camera maker" in plain,
          repr(plain))
    odd = scratch / "name with é and 写真.jpg"
    odd.write_bytes(src.read_bytes())
    check("kept-open exiftool finds a name outside the code page",
          b"camera maker" in runtime.exiftool_kept(["-s3", "-Make", str(odd)]))
    check("a wrong request does not hang it", runtime.exiftool_kept(["-s3", "-Make", str(scratch / "none.jpg")]) == b""
          and b"camera maker" in runtime.exiftool_kept(["-s3", "-Make", str(src)]))
finally:
    runtime.exiftool_release()
print(f"{failed} failed")
sys.exit(1 if failed else 0)
