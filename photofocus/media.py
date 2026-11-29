"""Media-type classification by file extension, plus paths the scanner ignores."""

from __future__ import annotations

from pathlib import Path

from photofocus.db import DB_DIRNAME

# Folder (relative to root) where `apply` moves duplicates. Never scanned.
DUPES_DIRNAME = "_dupes"        # set aside by the scan: duplicates and worse takes
REJECTED_DIRNAME = "_rejected"  # set aside by the user, by hand
# Folder (relative to root) where `fix` writes colour-corrected copies. Never scanned.
FIXED_DIRNAME = "_fixed"

RAW_EXTS = {
    "cr2", "cr3", "crw",          # Canon
    "orf",                          # Olympus
    "arw", "sr2", "srf",          # Sony
    "nef", "nrw",                  # Nikon
    "raf",                          # Fujifilm
    "rw2",                          # Panasonic
    "pef",                          # Pentax
    "dng", "raw",                  # generic
}
IMAGE_EXTS = {
    "jpg", "jpeg", "jpe", "png", "heic", "heif",
    "webp", "gif", "bmp", "tif", "tiff",
}
VIDEO_EXTS = {
    "mp4", "mov", "m4v", "avi", "mkv", "mts", "m2ts",
    "3gp", "3g2", "wmv", "mpg", "mpeg", "webm", "flv",
}

# Directories never descended into.
_SKIP_DIRS = {DB_DIRNAME, ".photo-dedup", DUPES_DIRNAME, REJECTED_DIRNAME, FIXED_DIRNAME, "@eaDir", ".thumbnails"}


def kind_for_ext(ext: str) -> str | None:
    """Return 'raw' | 'image' | 'video', or None if not a media file we handle."""
    ext = ext.lower().lstrip(".")
    if ext in RAW_EXTS:
        return "raw"
    if ext in IMAGE_EXTS:
        return "image"
    if ext in VIDEO_EXTS:
        return "video"
    return None


def iter_media(root: Path):
    """Yield (absolute Path, rel_path, kind, ext) for every media file under root,
    skipping the tool's own directories. ``rel_path`` is POSIX-style."""
    for p in root.rglob("*"):
        # Skip anything inside an ignored directory.
        if any(part in _SKIP_DIRS for part in p.relative_to(root).parts[:-1]):
            continue
        if not p.is_file():
            continue
        ext = p.suffix.lower().lstrip(".")
        kind = kind_for_ext(ext)
        if kind is None:
            continue
        rel = p.relative_to(root).as_posix()
        yield p, rel, kind, ext
