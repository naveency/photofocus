"""Decode media into a PIL image for hashing / sharpness, handling RAW + video.

RAW files (CR2/CR3/ORF/NEF/ARW/…) can't be opened by Pillow, so we extract the
embedded JPEG preview every camera bakes in via `exiftool` (fast) and cache it
under <root>/.photo-dedup/cache/previews/<id>.jpg — that cached preview is reused
by the Phase-4 AI stage as the thumbnail it shows Claude. rawpy/libraw is the
fallback when a RAW has no usable embedded preview."""

from __future__ import annotations

import subprocess
from pathlib import Path

import numpy as np
from PIL import Image

try:
    import pillow_heif

    pillow_heif.register_heif_opener()
except Exception:  # noqa: BLE001
    pass

from photodedup.db import DB_DIRNAME

_PREVIEW_TAGS = ("JpgFromRaw", "PreviewImage", "ThumbnailImage")
_MAX_SHARP = 512  # downscale longest edge before Laplacian, for speed


def _cache_dir(root: Path) -> Path:
    d = root / DB_DIRNAME / "cache" / "previews"
    d.mkdir(parents=True, exist_ok=True)
    return d


def preview_path(root: Path, file_id: int) -> Path:
    return _cache_dir(root) / f"{file_id}.jpg"


def _extract_raw_preview(abs_path: Path, dest: Path) -> bool:
    for tag in _PREVIEW_TAGS:
        out = subprocess.run(
            ["exiftool", "-b", f"-{tag}", str(abs_path)],
            capture_output=True, timeout=120,
        )
        if out.stdout and len(out.stdout) > 1000:  # ignore tiny/empty thumbs
            dest.write_bytes(out.stdout)
            return True
    # Fallback: full libraw decode (slow) → half-size RGB → JPEG.
    try:
        import rawpy

        with rawpy.imread(str(abs_path)) as raw:
            rgb = raw.postprocess(half_size=True, no_auto_bright=True)
        Image.fromarray(rgb).save(dest, "JPEG", quality=90)
        return True
    except Exception:  # noqa: BLE001
        return False


def load_image(root: Path, file_id: int, rel_path: str, kind: str) -> Image.Image | None:
    """Return an RGB PIL image for hashing/sharpness, or None if undecodable.
    For RAW the embedded preview is extracted+cached; for video use video_frame()."""
    abs_path = root / rel_path
    try:
        if kind == "raw":
            pv = preview_path(root, file_id)
            if not pv.exists() and not _extract_raw_preview(abs_path, pv):
                return None
            return Image.open(pv).convert("RGB")
        return Image.open(abs_path).convert("RGB")
    except Exception:  # noqa: BLE001
        return None


def video_frame(root: Path, file_id: int, rel_path: str, duration: float | None) -> Image.Image | None:
    """Extract a representative frame (mid-clip) via ffmpeg, cache + return it."""
    abs_path = root / rel_path
    dest = preview_path(root, file_id)
    ts = max(0.0, (duration or 0) / 2.0)
    if not dest.exists():
        out = subprocess.run(
            ["ffmpeg", "-nostdin", "-y", "-ss", f"{ts:.3f}", "-i", str(abs_path),
             "-frames:v", "1", "-vf", "scale=512:-1", str(dest)],
            capture_output=True, timeout=120,
        )
        if out.returncode != 0 or not dest.exists():
            return None
    try:
        return Image.open(dest).convert("RGB")
    except Exception:  # noqa: BLE001
        return None


def sharpness(img: Image.Image) -> float:
    """Variance of the Laplacian — higher = sharper / better focused."""
    import cv2

    g = img.convert("L")
    g.thumbnail((_MAX_SHARP, _MAX_SHARP))
    arr = np.asarray(g, dtype=np.uint8)
    return float(cv2.Laplacian(arr, cv2.CV_64F).var())
