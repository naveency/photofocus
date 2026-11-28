"""RAW conversion by RawTherapee, used when `fix` is told `--raw engine`.

RawTherapee is a separate program (GPLv3) that photofocus only runs through its
command line; it is optional, and without it a RAW's picture comes from the
JPEG the camera stored inside it. What it adds over that JPEG: white balance and
exposure are applied to the sensor data, so large corrections stay clean; clipped
highlights are reconstructed; lens distortion and vignetting are corrected from
its lens database; and the tone curve is matched to the camera's own rendering,
so the result looks like the camera's JPEG to begin with.

Noise reduction is set from the ISO and kept lighter than RawTherapee's bundled
high-ISO profile, which was found to smooth faces more than the camera does."""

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
_LUMA = ((800, 0.0), (1600, 6.0), (3200, 12.0), (6400, 20.0), (12800, 28.0), (51200, 40.0))

_PROFILE = """[Exposure]
Auto=false
Compensation={exposure:.3f}
HistogramMatching=true

[HLRecovery]
Enabled=true
Method=Coloropp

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
Ldetail=82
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

[LensProfile]
LcMode=lfauto
UseDistortion=true
UseVignette=true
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


def luma_for(iso: float | None) -> float:
    """Luminance noise reduction strength for an ISO."""
    if not iso or iso <= _LUMA[0][0]:
        return 0.0
    for (i0, v0), (i1, v1) in zip(_LUMA, _LUMA[1:]):
        if iso <= i1:
            return v0 + (v1 - v0) * math.log(iso / i0) / math.log(i1 / i0)
    return _LUMA[-1][1]


def profile(iso: float | None, gains: tuple[float, float] | None, exposure: float = 0.0) -> str:
    """The settings file for one photo. `gains` are (log red, log blue) relative
    to the camera's white balance, applied to linear data with overall
    brightness kept; `exposure` is in stops."""
    lr, lb = (max(-_MAX_LOG, min(_MAX_LOG, v)) for v in (gains or (0.0, 0.0)))
    r, g, b = math.exp(lr), 1.0, math.exp(lb)
    k = 0.2126 * r + 0.7152 * g + 0.0722 * b
    return _PROFILE.format(exposure=exposure, mix="true" if gains else "false",
                           r=1000 * r / k, g=1000 * g / k, b=1000 * b / k, luma=luma_for(iso))


def develop(src: Path, iso: float | None, gains: tuple[float, float] | None,
            exposure: float = 0.0, timeout: float = 600) -> Image.Image:
    """Convert a RAW to an upright RGB image."""
    exe = find()
    if exe is None:
        raise RuntimeError("RawTherapee is not installed")
    with tempfile.TemporaryDirectory(prefix="photofocus-raw-") as tmp:
        pp, out = Path(tmp) / "photo.pp3", Path(tmp) / "photo.tif"
        pp.write_text(profile(iso, gains, exposure), encoding="utf-8")
        res = subprocess.run([str(exe), "-q", "-Y", "-o", str(out), "-p", str(pp), "-t", "-b8",
                              "-c", str(src)], capture_output=True, timeout=timeout)
        if not out.exists():
            tail = (res.stdout or b"")[-300:].decode("utf-8", "replace").strip()
            raise RuntimeError(f"RawTherapee could not convert it ({tail or res.returncode})")
        with Image.open(out) as im:
            return im.convert("RGB")
