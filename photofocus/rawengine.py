"""RAW conversion by RawTherapee, used when `fix` is told `--raw engine`.

RawTherapee is a separate program (GPLv3) that photofocus only runs through its
command line; it is optional, and without it a RAW's picture comes from the
JPEG the camera stored inside it. What it adds over that JPEG: white balance and
exposure are applied to the sensor data, so large corrections stay clean; clipped
highlights are reconstructed; lens distortion is corrected from its lens database; and the tone curve is
matched to the camera's own rendering, so the result looks like the camera's
JPEG to begin with.

RawTherapee's own vignetting correction is off. Its database removes
vignetting in full, where the camera removes only part, and its tone matching
looks at the picture before any lens correction. With it on, ten test photos
from two cameras came out 4 to 14 levels of 255 brighter than the camera's JPEG
overall and 15 to 40 brighter in the corners; with it off, 0 to 6 overall, the
corners 2 to 12 darker than the camera's. The corners are lightened here
instead, as far as the camera lightened its own (see "the corners" below).

Sharpening is an unsharp mask that leaves flat areas alone (RawTherapee's
"contrast threshold"), so it sharpens edges and not noise. Without any, edges
were 0.76 to 1.07 times as steep as in the camera's JPEG (16 photos, ISO 100 to
12800, two cameras); with it, 0.84 to 1.11. The threshold rises with the ISO
(_SHARP): at 40 a photo at ISO 12800 gained a fifth more noise, at 70 none.
RawTherapee's "capture sharpening" was tried too: it did as much for edges at
low ISO, little at ISO 6400, and nearly doubled the noise of one photo at ISO
8000.

Noise reduction is set from the ISO and kept lighter than RawTherapee's bundled
high-ISO profile, which was found to smooth faces more than the camera does.
Two settings decide it: the luminance strength (the _LUMA table) and "detail
recovery", which protects fine texture, noise included. At 82, as first used,
detail recovery left the luminance strength with almost no effect and copies
carried 2.5 to 5 times the camera's noise in flat areas (96 photos measured).
At 50, with the strengths below, it is 1 to 2.3 times, and faces still show at
least the detail of the camera's JPEG; at 20 and below skin turns waxy.

Highlights. RawTherapee rebuilds clipped highlights from the sensor data, but its
tone curve, matched to the camera's, still cuts at white whatever the camera
cut. When a photo's Highlights are pulled down, RawTherapee's highlight
compression is switched on as well, in step with the slider (`compression_for`):
the sensor's headroom above the camera's white is rolled into the picture.
On five photos with windows, a white room and a lit TV, at the full 300 the
share of pure white fell from 3 to 17 % to under 1 %, outside a window the
house behind it came back, and faces moved by under 0.02 of white. Where the
sensor itself was clipped, rebuilt colour then shows as faint patches instead
of plain white; "Blend" keeps them neutral where "Coloropp", the method used
otherwise, tinted them, so Blend is used whenever compression is on."""

from __future__ import annotations

import math
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

from PIL import Image

from photofocus import runtime

_NAMES = ("rawtherapee-cli.exe", "rawtherapee-cli")
_MAX_LOG = math.log(3.0)   # largest per-channel gain passed to the converter
# (ISO, luminance noise reduction 0-100); in between is interpolated on log ISO.
_LUMA = ((800, 0.0), (1600, 12.0), (3200, 30.0), (6400, 45.0), (12800, 65.0), (51200, 80.0))

# (ISO, contrast threshold of the sharpening 0-200); in between is interpolated on log ISO.
_SHARP = ((3200, 40.0), (8000, 70.0))

# Raised when the profile below, or what is done to its result (the corners),
# changes what a conversion looks like: copies and previews made with an
# earlier one are then out of date.
PROFILE = 3

_COMPRESS_MAX = 300   # RawTherapee's highlight compression at Highlights -1 (it goes to 500)

_PROFILE = """[Exposure]
Auto=false
Compensation={exposure:.3f}
HistogramMatching=true
HighlightCompr={compress:.0f}
HighlightComprThreshold=0

[HLRecovery]
Enabled=true
Method={hl_method}

[Channel Mixer]
Enabled={mix}
Red={r:.0f};0;0;
Green=0;{g:.0f};0;
Blue=0;0;{b:.0f};

[Directional Pyramid Denoising]
Enabled=true
Enhance=false
Median=false
Luma={luma:.0f}
Ldetail=50
Chroma=15
Method=Lab
LMethod=SLI
CMethod=AUT
C2Method=AUTO
SMethod=shal
Redchro=0
Bluechro=0
Gamma=1.7
Passes=1

[Sharpening]
Enabled=true
Contrast={sharp:.0f}
Method=usm
Radius=0.6
Amount=250
Threshold=20;80;2000;1200;
OnlyEdges=false
HalocontrolEnabled=false

[LensProfile]
LcMode=lfauto
UseDistortion=true
UseVignette=false
UseCA=false

[Color Management]
ToneCurve=false
ApplyLookTable=true
ApplyBaselineExposureOffset=true
ApplyHueSatMap=true
DCPIlluminant=0

[RAW]
CA=true

[RAW Bayer]
Method=lmmse
"""


def find() -> Path | None:
    """The RawTherapee command-line program, or None when it is not installed."""
    env = os.environ.get("PHOTOFOCUS_RAWTHERAPEE")
    if env and Path(env).is_file():
        return Path(env)
    dirs = [Path(p) for p in os.environ.get("PHOTOFOCUS_TOOLS", "").split(os.pathsep) if p]
    dirs.append(runtime.home() / "tools")
    for d in dirs:
        for sub in (d, d / "rawtherapee"):
            for n in _NAMES:
                if (sub / n).is_file():
                    return sub / n
    for n in _NAMES:
        hit = shutil.which(n)
        if hit:
            return Path(hit)
    if sys.platform == "win32":
        for base in (os.environ.get("ProgramFiles"), os.environ.get("LOCALAPPDATA")):
            if base:
                for p in sorted(Path(base).glob("RawTherapee*/**/rawtherapee-cli.exe"), reverse=True):
                    return p
    elif sys.platform == "darwin":
        p = Path("/Applications/RawTherapee.app/Contents/MacOS/rawtherapee-cli")
        if p.is_file():
            return p
    return None


# The build the app fetches when asked: RawTherapee's own release files, named
# with their SHA-256 so nothing else is ever unpacked. (platform, machine) ->
# (file name, bytes, SHA-256). Elsewhere RawTherapee is installed by hand.
VERSION = "5.13"
_RELEASES = "https://github.com/RawTherapee/RawTherapee/releases/download/5.13/"
_BUILDS = {
    ("win32", "amd64"): ("RawTherapee_5.13_win64_x86_64_release.zip", 121500459,
                         "ba29d23f3f12097c925bdab6d80e831a84ed3a88a81ce94606e4dcc796fa87ee"),
    ("win32", "arm64"): ("RawTherapee_5.13_win64_arm64_release.zip", 112244806,
                         "f62253b281443b07a6e18dc2a10a0d382deb2685d793aca816abc35f2aa5da4a"),
}


def _build() -> tuple[str, int, str] | None:
    import platform

    return _BUILDS.get((sys.platform, platform.machine().lower()))


_own_bytes: int | None = None   # size of the app's own copy, measured once


def own() -> Path:
    """Where the copy the app downloaded lives. A RawTherapee the user installed
    themselves is somewhere else and is never touched."""
    return runtime.home() / "tools" / "rawtherapee"


def state() -> dict:
    """Whether the converter is there, whether the app can fetch it, and how
    much room the app's own copy takes (0 when there is none)."""
    global _own_bytes
    build = _build()
    if not own().is_dir():
        _own_bytes = None
    elif _own_bytes is None:
        _own_bytes = sum(p.stat().st_size for p in own().rglob("*") if p.is_file())
    return {"engine": find() is not None, "can_install": build is not None,
            "download_bytes": build[1] if build else 0, "version": VERSION,
            "own_bytes": _own_bytes or 0}


def remove() -> None:
    """Delete the copy the app downloaded. RAW files then come from the camera's
    JPEG again, until it is downloaded once more."""
    global _own_bytes
    shutil.rmtree(own(), ignore_errors=True)
    _own_bytes = None
    if own().exists():
        raise RuntimeError("RawTherapee is in use and could not be removed; try again in a moment")


def _runs(exe: Path) -> bool:
    try:
        res = subprocess.run([str(exe), "-v"], capture_output=True, timeout=60)
    except (OSError, subprocess.TimeoutExpired):
        return False
    return b"RawTherapee, version" in (res.stdout or b"")   # its exit code is -1 even when it answers


def install(progress=None, check=None, url: str | None = None) -> Path:
    """Download RawTherapee into the app's tools folder and return its
    command-line program. The download is compared with the known SHA-256
    before anything is unpacked, and the program must start before it replaces
    a copy that was there. `progress(done, total)` counts megabytes; `check`
    may raise to stop. `url` is for tests: the file must still match."""
    import hashlib
    import urllib.request
    import zipfile

    build = _build()
    if build is None:
        raise RuntimeError("RawTherapee cannot be fetched for this kind of computer; install it from rawtherapee.com")
    name, size, sha = build
    tools = runtime.home() / "tools"
    tools.mkdir(parents=True, exist_ok=True)
    part, fresh, final = tools / "rawtherapee.zip.part", tools / "rawtherapee.new", own()
    mb = 1 << 20
    try:
        digest, got = hashlib.sha256(), 0
        req = urllib.request.Request(url or _RELEASES + name, headers={"User-Agent": "photofocus"})
        with urllib.request.urlopen(req, timeout=60) as res, open(part, "wb") as out:
            while True:
                if check:
                    check()
                chunk = res.read(1 << 18)
                if not chunk:
                    break
                out.write(chunk)
                digest.update(chunk)
                got += len(chunk)
                if progress:
                    progress(got // mb, max(size, got) // mb)
        if digest.hexdigest() != sha:
            raise RuntimeError("the RawTherapee download does not match its checksum; nothing was installed")
        shutil.rmtree(fresh, ignore_errors=True)
        with zipfile.ZipFile(part) as z:
            z.extractall(fresh)
        if check:
            check()
        exe = next((p for n in _NAMES for p in sorted(fresh.rglob(n))), None)
        if exe is None or not _runs(exe):
            raise RuntimeError("the downloaded RawTherapee does not start on this computer; nothing was installed")
        shutil.rmtree(final, ignore_errors=True)
        if final.exists():
            raise RuntimeError("the RawTherapee already in the app's tools folder is in use; close it and try again")
        exe.parent.rename(final)   # the zip may hold its files in a folder of its own
        global _own_bytes
        _own_bytes = None
        return final / exe.name
    finally:
        part.unlink(missing_ok=True)
        shutil.rmtree(fresh, ignore_errors=True)


def _by_iso(table, iso: float | None, below: float) -> float:
    """A value from an (ISO, value) table, interpolated on log ISO; `below` up
    to the table's first ISO and the last value beyond its last."""
    if not iso or iso <= table[0][0]:
        return below
    for (i0, v0), (i1, v1) in zip(table, table[1:]):
        if iso <= i1:
            return v0 + (v1 - v0) * math.log(iso / i0) / math.log(i1 / i0)
    return table[-1][1]


def luma_for(iso: float | None) -> float:
    """Luminance noise reduction strength for an ISO."""
    return _by_iso(_LUMA, iso, 0.0)


def sharp_for(iso: float | None) -> float:
    """How much local contrast a spot needs before it is sharpened, for an ISO."""
    return _by_iso(_SHARP, iso, _SHARP[0][1])


def compression_for(highlights: float) -> int:
    """RawTherapee's highlight compression for a Highlights setting (-1 .. +1):
    in step with bringing bright areas down, none otherwise."""
    return round(_COMPRESS_MAX * min(1.0, max(0.0, -highlights)))


def profile(iso: float | None, gains: tuple[float, float] | None, exposure: float = 0.0,
            compress: int = 0) -> str:
    """The settings file for one photo. `gains` are (log red, log blue) relative
    to the camera's white balance, applied to linear data with overall
    brightness kept; `exposure` is in stops; `compress` is RawTherapee's
    highlight compression (0 = none)."""
    lr, lb = (max(-_MAX_LOG, min(_MAX_LOG, v)) for v in (gains or (0.0, 0.0)))
    r, g, b = math.exp(lr), 1.0, math.exp(lb)
    k = 0.2126 * r + 0.7152 * g + 0.0722 * b
    return _PROFILE.format(exposure=exposure, mix="true" if gains else "false",
                           r=1000 * r / k, g=1000 * g / k, b=1000 * b / k, luma=luma_for(iso),
                           sharp=sharp_for(iso), compress=compress,
                           hl_method="Blend" if compress else "Coloropp")


# --- the corners ---------------------------------------------------------------
#
# The camera lightens the corners of its JPEG part of the way; RawTherapee's
# lens database would lighten them all the way (see the top of this file), so
# its correction is off and the corners arrive as the lens drew them, darker
# than the camera's. How far the camera went is read off the two pictures:
# small copies of both, their brightness compared ring by ring from the middle
# outwards, and a gain fitted to that which is 1 in the middle, flat near it
# and only ever rises towards the corners, as a lens's does:
#
#     1 + b x^2 + c x^3,   x = 0 in the middle .. 1 in the corners,   b, c >= 0
#
# (x is the squared distance from the middle.) What is in the picture differs
# between the two as well: a face the camera rendered darker sits in the
# middle and has nothing to do with the lens. Such a difference does not have
# this shape, the rings then lie far from the fitted curve, and nothing is done.
#
# Lighter corners make the whole picture a little lighter than RawTherapee,
# which matched its brightness to the camera's, meant it to be. The midtones
# are brought back down by as much, along a curve that leaves black and white
# where they are.

_CORNER_MAX = 1.6      # no lens is corrected further than this (about a stop and a third)
_CORNER_RESID = 0.03   # how far the rings may lie from the fitted curve
_W = (0.2126, 0.7152, 0.0722)


def _small_luma(a, long_edge: int = 256):
    import cv2
    import numpy as np

    h, w = a.shape[:2]
    k = long_edge / max(h, w)
    y = a.astype(np.float32) @ np.array(_W, dtype=np.float32)
    y = cv2.resize(y, (max(8, round(w * k)), max(8, round(h * k))), interpolation=cv2.INTER_AREA)
    return cv2.GaussianBlur(y, (0, 0), 3)


def _x_of(h: int, w: int, y0: int = 0, y1: int | None = None):
    """Squared distance from the middle of an h x w picture, 0 .. 1, for rows y0 .. y1."""
    import numpy as np

    xn = (((np.arange(w, dtype=np.float32) + 0.5 - w / 2) / (w / 2)) ** 2) / 2
    yn = (((np.arange(y0, h if y1 is None else min(h, y1), dtype=np.float32) + 0.5 - h / 2) / (h / 2)) ** 2) / 2
    return yn[:, None] + xn[None, :]


def corner_fit(like, a) -> tuple[float, float, float] | None:
    """(b, c, gamma) that bring the corners of the converted picture `a` (an RGB
    array) to those of `like` (the camera's own JPEG, upright, as an image or
    array): the gain 1 + b x^2 + c x^3, then the midtones through a power
    curve. None when no believable gain is found, or none is needed."""
    import cv2
    import numpy as np
    from scipy.optimize import nnls

    like = np.asarray(like)
    if like.ndim != 3 or (like.shape[0] > like.shape[1]) != (a.shape[0] > a.shape[1]):
        return None   # not the same way up: nothing to compare
    c = _small_luma(like) / 255.0
    e = _small_luma(a) / float(np.iinfo(a.dtype).max)
    if c.shape != e.shape:
        e = cv2.resize(e, (c.shape[1], c.shape[0]), interpolation=cv2.INTER_AREA)
    x = _x_of(*c.shape)
    ok = (c > 0.08) & (c < 0.92) & (e > 0.08) & (e < 0.92)   # neither black nor blown
    ratio = c / np.maximum(e, 1e-3)
    xs, ys, ws = [], [], []
    edges = np.linspace(0, 1, 13)
    for lo, hi in zip(edges, edges[1:]):
        m = ok & (x >= lo) & (x < hi)
        if m.sum() >= 150:
            xs.append(float(x[m].mean()))
            ys.append(float(np.median(ratio[m])))
            ws.append(float(m.sum()) ** 0.5)
    if len(xs) < 9 or xs[0] > 0.1 or xs[-1] < 0.8:
        return None   # too little of the frame to go by, or no middle, or no corners
    xs, ys, ws = np.array(xs), np.array(ys), np.array(ws)
    # k (1 + b x^2 + c x^3): k takes up any overall difference in brightness
    (k, kb, kc), _ = nnls(np.stack([np.ones_like(xs), xs ** 2, xs ** 3], axis=1) * ws[:, None], ys * ws)
    if k <= 0:
        return None
    gb, gc = float(kb / k), float(kc / k)
    resid = float(np.sqrt(np.average(((1 + gb * xs ** 2 + gc * xs ** 3) - ys / k) ** 2, weights=ws ** 2)))
    if 1 + gb + gc > _CORNER_MAX or resid > _CORNER_RESID or gb + gc < 0.02:
        return None
    # The power curve that gives the small copy its old average brightness back.
    lit = np.clip(e * (1 + gb * x ** 2 + gc * x ** 3), 0.0, 1.0)
    want, lo, hi = float(e.mean()), 1.0, 2.0
    for _ in range(30):
        mid = (lo + hi) / 2
        lo, hi = (mid, hi) if float(np.power(lit, mid).mean()) > want else (lo, mid)
    return gb, gc, (lo + hi) / 2


def match_corners(a, fit: tuple[float, float, float]):
    """The converted picture with a fit from `corner_fit` applied."""
    import numpy as np

    gb, gc, gamma = fit
    h, w = a.shape[:2]
    top = int(np.iinfo(a.dtype).max)
    curve = np.rint(np.power(np.arange(top + 1, dtype=np.float64) / top, gamma) * top).astype(a.dtype)
    out = np.empty_like(a)
    for y0 in range(0, h, 512):   # in strips, to keep memory down
        x = _x_of(h, w, y0, y0 + 512)
        g = (1 + gb * x * x + gc * x * x * x)[..., None]
        lit = np.clip(np.rint(a[y0:y0 + 512].astype(np.float32) * g), 0, top).astype(a.dtype)
        out[y0:y0 + 512] = curve[lit]
    return out


def develop16(src: Path, iso: float | None, gains: tuple[float, float] | None,
              exposure: float = 0.0, like=None, timeout: float = 600, compress: int = 0):
    """Convert a RAW to an upright RGB picture with 16 bits a colour. Returns
    (the picture as an array, its colour profile as bytes or None).

    With `like`, the camera's own JPEG of the shot (upright, any size), the
    corners are lightened as far as the camera lightened its own."""
    import cv2
    import numpy as np

    exe = find()
    if exe is None:
        raise RuntimeError("RawTherapee is not installed")
    with tempfile.TemporaryDirectory(prefix="photofocus-raw-") as tmp:
        pp, out = Path(tmp) / "photo.pp3", Path(tmp) / "photo.tif"
        pp.write_text(profile(iso, gains, exposure, compress), encoding="utf-8")
        res = subprocess.run([str(exe), "-q", "-Y", "-o", str(out), "-p", str(pp), "-t", "-b16",
                              "-c", str(src)], capture_output=True, timeout=timeout)
        if not out.exists():
            tail = (res.stdout or b"")[-300:].decode("utf-8", "replace").strip()
            raise RuntimeError(f"RawTherapee could not convert it ({tail or res.returncode})")
        # Read from memory: the temporary folder's name may hold characters
        # OpenCV cannot open a file by.
        a = cv2.imdecode(np.fromfile(out, dtype=np.uint8), cv2.IMREAD_UNCHANGED)
        icc = None
        try:
            with Image.open(out) as im:
                icc = im.info.get("icc_profile")
        except Exception:  # noqa: BLE001 - the pixels are what matters
            pass
    if a is None or a.ndim != 3 or a.shape[2] < 3:
        raise RuntimeError("RawTherapee's picture could not be read")
    a = np.ascontiguousarray(a[:, :, 2::-1])   # OpenCV hands back blue, green, red
    if a.dtype != np.uint16:
        a = a.astype(np.uint16) * 257
    if like is not None:
        try:
            fit = corner_fit(like, a)
        except Exception:  # noqa: BLE001 - never a reason to lose the conversion
            fit = None
        if fit is not None:
            a = match_corners(a, fit)
    return a, icc


def develop(src: Path, iso: float | None, gains: tuple[float, float] | None,
            exposure: float = 0.0, like=None, timeout: float = 600, compress: int = 0) -> Image.Image:
    """Convert a RAW to an upright RGB image, 8 bits a colour (for previews)."""
    from photofocus import adjust

    a, _icc = develop16(src, iso, gains, exposure, like, timeout, compress)
    return Image.fromarray(adjust.to8(a))
