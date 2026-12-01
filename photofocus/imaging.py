"""Decode media into a PIL image for hashing / sharpness, handling RAW + video.

RAW files (CR2/CR3/ORF/NEF/ARW/…) can't be opened by Pillow, so we extract the
embedded JPEG preview every camera bakes in via `exiftool` (fast) and cache it
under <root>/.photofocus/cache/previews/<id>.jpg — that cached preview is reused
by the Phase-4 AI stage as the thumbnail it shows Claude. rawpy/libraw is the
fallback when a RAW has no usable embedded preview."""

from __future__ import annotations

import io
import os
import subprocess
import threading
import time
from pathlib import Path

import numpy as np
from PIL import Image

try:
    import pillow_heif

    pillow_heif.register_heif_opener()
except Exception:  # noqa: BLE001
    pass

from photofocus import runtime
from photofocus.db import DB_DIRNAME

_PREVIEW_TAGS = ("JpgFromRaw", "PreviewImage", "ThumbnailImage")
_MAX_SHARP = 512  # downscale longest edge before Laplacian, for speed
_PREVIEW_EDGE = 2048  # long edge of cached RAW previews (matches face analysis)


def _cache_dir(root: Path) -> Path:
    d = root / DB_DIRNAME / "cache" / "previews"
    d.mkdir(parents=True, exist_ok=True)
    return d


def preview_path(root: Path, file_id: int) -> Path:
    return _cache_dir(root) / f"{file_id}.jpg"


def _save_whole(im: Image.Image, dest: Path, quality: int) -> None:
    """Write a cached picture so that it is either there in full or not there.
    Several files are worked on at once, and a picture is taken as made as soon
    as its file exists: a half-written one must never be seen under its name."""
    tmp = dest.with_name(f"{dest.stem}.{os.getpid()}-{threading.get_ident()}.part")
    try:
        im.save(tmp, "JPEG", quality=quality)
        # Two threads can make the same picture at once (the Edit grid and auto
        # adjust, say). Windows refuses to replace a file another thread has
        # open: the picture is there then, made by the other one, and that is
        # as good. Only when it is not there is the refusal a failure.
        for wait in (0.0, 0.05, 0.2, 0.5):
            time.sleep(wait)
            try:
                os.replace(tmp, dest)
                break
            except PermissionError:
                if dest.exists():
                    break
        else:
            raise PermissionError(f"could not write {dest}")
    finally:
        try:
            tmp.unlink()
        except OSError:
            pass


def _extract_raw_preview(abs_path: Path, dest: Path) -> bool:
    for tag in _PREVIEW_TAGS:
        out = runtime.exiftool(["-b", f"-{tag}", str(abs_path)], timeout=120)
        if out.stdout and len(out.stdout) > 1000:  # ignore tiny/empty thumbs
            # Embedded previews can be full sensor resolution (several MB each).
            # Hashing, face analysis and thumbnails need far less, so the cache
            # keeps a reduced copy: a large library would otherwise cost gigabytes.
            try:
                im = Image.open(io.BytesIO(out.stdout))
                im.draft("RGB", (_PREVIEW_EDGE, _PREVIEW_EDGE))
                im = im.convert("RGB")
                im.thumbnail((_PREVIEW_EDGE, _PREVIEW_EDGE))
                _save_whole(im, dest, 85)
                return True
            except Exception:  # noqa: BLE001
                continue  # corrupt preview: try the next tag
    # Fallback: full libraw decode (slow) → half-size RGB → JPEG.
    try:
        import rawpy

        with rawpy.imread(str(abs_path)) as raw:
            # user_flip=0 keeps sensor orientation, like an embedded preview, so
            # load_upright() can apply the EXIF orientation uniformly.
            rgb = raw.postprocess(half_size=True, no_auto_bright=True, user_flip=0)
        im = Image.fromarray(rgb)
        im.thumbnail((_PREVIEW_EDGE, _PREVIEW_EDGE))
        _save_whole(im, dest, 85)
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


# EXIF orientation -> the Pillow transpose that turns the pixels upright.
_ORIENT = {
    2: Image.Transpose.FLIP_LEFT_RIGHT, 3: Image.Transpose.ROTATE_180,
    4: Image.Transpose.FLIP_TOP_BOTTOM, 5: Image.Transpose.TRANSPOSE,
    6: Image.Transpose.ROTATE_270, 7: Image.Transpose.TRANSVERSE,
    8: Image.Transpose.ROTATE_90,
}


def load_upright(root: Path, file_id: int, rel_path: str, kind: str,
                 orientation: int | None, max_edge: int | None = None) -> Image.Image | None:
    """RGB image turned upright, optionally shrunk so its long edge is <= max_edge.

    Face detection and report thumbnails need upright pixels. A normal image file
    carries its own EXIF orientation; a RAW's extracted preview does not, so the
    orientation recorded by the `settings` stage is applied instead."""
    from PIL import ImageOps

    try:
        if kind == "raw":
            pv = preview_path(root, file_id)
            if not pv.exists() and not _extract_raw_preview(root / rel_path, pv):
                return None
            im = Image.open(pv)
        else:
            im = Image.open(root / rel_path)
        if max_edge:
            im.draft("RGB", (max_edge, max_edge))  # fast reduced JPEG decode
        if kind == "raw":
            im = im.convert("RGB")
            if orientation in _ORIENT:
                im = im.transpose(_ORIENT[orientation])
        else:
            im = ImageOps.exif_transpose(im).convert("RGB")
        if max_edge:
            im.thumbnail((max_edge, max_edge))
        return im
    except Exception:  # noqa: BLE001
        return None


def thumb_rel(root: Path, file_id: int, rel_path: str, kind: str,
              orientation: int | None, edge: int = 360, folder: str = "thumbs") -> str | None:
    """Ensure an upright JPEG copy at most `edge` pixels long exists; return its
    path relative to the .photofocus directory (where report.html lives), or
    None if undecodable. The report uses a small one per card ("thumbs") and a
    large one for the viewer ("view"): browsers cannot display HEIC or RAW, so
    the report never links to those originals for viewing."""
    d = root / DB_DIRNAME / "cache" / folder
    d.mkdir(parents=True, exist_ok=True)
    dest = d / f"{file_id}.jpg"
    if not dest.exists():
        if kind == "video":
            pv = preview_path(root, file_id)
            if not pv.exists():
                return None
            im = Image.open(pv).convert("RGB")
            im.thumbnail((edge, edge))
        else:
            im = load_upright(root, file_id, rel_path, kind, orientation, edge)
        if im is None:
            return None
        _save_whole(im, dest, 80 if edge <= 512 else 88)
    return f"cache/{folder}/{file_id}.jpg"