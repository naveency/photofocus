"""RAW conversion by RawTherapee, used when `fix` is told `--raw engine`.

RawTherapee is a separate program (GPLv3) that photofocus only runs through its
command line; it is optional, and without it a RAW's picture comes from the
JPEG the camera stored inside it. What it adds over that JPEG: white balance and
exposure are applied to the sensor data, so large corrections stay clean; clipped
highlights are reconstructed; lens distortion is corrected from its lens database; and the tone curve is
matched to the camera's own rendering, so the result looks like the camera's
JPEG to begin with.

Vignetting is left as the lens drew it. RawTherapee's database removes it in
full, where the camera removes only part, and its tone matching looks at the
picture before any lens correction. With it on, ten test photos from two
cameras came out 4 to 14 levels of 255 brighter than the camera's JPEG overall
and 15 to 40 brighter in the corners; with it off, 0 to 6 overall, the corners
2 to 12 darker than the camera's.

Noise reduction is set from the ISO and kept lighter than RawTherapee's bundled
high-ISO profile, which was found to smooth faces more than the camera does.
Two settings decide it: the luminance strength (the _LUMA table) and "detail
recovery", which protects fine texture, noise included. At 82, as first used,
detail recovery left the luminance strength with almost no effect and copies
carried 2.5 to 5 times the camera's noise in flat areas (96 photos measured).
At 50, with the strengths below, it is 1 to 2.3 times, and faces still show at
least the detail of the camera's JPEG; at 20 and below skin turns waxy."""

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

# Raised when the profile below changes what a conversion looks like: copies
# and previews made with an earlier one are then out of date.
PROFILE = 2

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
