"""Import from a memory card (or any folder): copy its photos and videos into a
folder on this computer and prove every copy is complete, so the card can be
formatted without worry.

How a file is proven: it is hashed (SHA-256) while it is read from the card,
written under a temporary name, then read back from the destination disk and
hashed again. Only when the two match does it get its real name. A file that
does not match is reported and its partial copy removed.

The source is only ever read. Running an import again is safe: files already
copied (same name and size, and the same content) are skipped, so an
interrupted import picks up where it stopped."""

from __future__ import annotations

import hashlib
import os
import shutil
import time
from pathlib import Path

from photofocus import media

# Files that belong to a photo or video and travel with it.
_SIDECARS = {".xmp", ".aae", ".thm", ".xml", ".wav"}
_CHUNK = 4 << 20
_TMP = ".photofocus-importing"


def _wanted(p: Path) -> bool:
    ext = p.suffix.lower()
    return media.kind_for_ext(ext) is not None or ext in _SIDECARS


def _sha(path: Path, check=None) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while chunk := f.read(_CHUNK):
            h.update(chunk)
            if check:
                check()
    return h.hexdigest()


def find(src: Path) -> list[Path]:
    """The photos, videos and their sidecars under `src`, in a stable order."""
    out = []
    for dirpath, dirnames, filenames in os.walk(src):
        dirnames[:] = sorted(d for d in dirnames if not d.startswith(".") and d != "$RECYCLE.BIN"
                             and d != "System Volume Information")
        for name in sorted(filenames):
            p = Path(dirpath) / name
            if not name.startswith(".") and _wanted(p):
                out.append(p)
    return out


def _target(src_file: Path, src: Path, dest: Path, taken: dict) -> Path:
    """Where a card file goes. Everything lands directly in `dest`; two card
    files with the same name (a card whose counter rolled over) keep apart by
    going into a subfolder named after the card folder they came from."""
    key = src_file.name.lower()
    if taken.setdefault(key, src_file) == src_file:
        return dest / src_file.name
    return dest / src_file.parent.name / src_file.name


def plan(src: Path, dest: Path) -> dict:
    """What an import would do, without copying anything."""
    if not src.is_dir():
        raise ValueError(f"not a folder: {src}")
    try:
        if dest.resolve() == src.resolve() or src.resolve() in dest.resolve().parents:
            raise ValueError("the destination must not be inside the folder being imported")
    except OSError:
        pass
    files = find(src)
    taken: dict = {}
    todo = bytes_todo = there = 0
    kinds = {"image": 0, "raw": 0, "video": 0, "other": 0}
    for f in files:
        kinds[media.kind_for_ext(f.suffix.lower()) or "other"] += 1
        t = _target(f, src, dest, taken)
        size = f.stat().st_size
        if t.is_file() and t.stat().st_size == size:
            there += 1
        else:
            todo += 1
            bytes_todo += size
    free = shutil.disk_usage(dest if dest.exists() else dest.parent).free
    return {"files": len(files), "to_copy": todo, "bytes": bytes_todo, "already_there": there,
            "kinds": kinds, "free": free, "fits": bytes_todo < free}


def run(src: Path, dest: Path, progress=None, check=None) -> dict:
    """Copy and verify. Returns {copied, skipped, failed: [names], bytes, seconds}."""
    files = find(src)
    dest.mkdir(parents=True, exist_ok=True)
    taken: dict = {}
    started = time.time()
    copied = skipped = nbytes = 0
    failed: list[str] = []
    for i, f in enumerate(files, 1):
        t = _target(f, src, dest, taken)
        try:
            size = f.stat().st_size
            if t.is_file() and t.stat().st_size == size and _sha(t, check) == _sha(f, check):
                skipped += 1
            elif t.exists():
                # Same name, different content: never overwrite what is there.
                failed.append(f"{f.name}: a different file with this name is already in the folder")
            else:
                t.parent.mkdir(parents=True, exist_ok=True)
                tmp = t.with_name(t.name + _TMP)
                h = hashlib.sha256()
                try:
                    with open(f, "rb") as fin, open(tmp, "wb") as fout:
                        while chunk := fin.read(_CHUNK):
                            h.update(chunk)
                            fout.write(chunk)
                            if check:
                                check()
                        fout.flush()
                        os.fsync(fout.fileno())
                    if _sha(tmp, check) != h.hexdigest():
                        raise OSError("the copy does not match the original")
                    shutil.copystat(f, tmp)
                    tmp.rename(t)
                except BaseException:
                    tmp.unlink(missing_ok=True)   # also when stopped part-way
                    raise
                copied += 1
                nbytes += size
        except OSError as e:
            failed.append(f"{f.name}: {e}")
        if progress:
            progress(i, len(files))
    return {"files": len(files), "copied": copied, "skipped": skipped, "failed": failed,
            "bytes": nbytes, "seconds": round(time.time() - started, 1), "source": str(src)}
