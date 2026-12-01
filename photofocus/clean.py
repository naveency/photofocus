"""`clean` — report and remove what the tool leaves inside a media root.

Everything the tool writes lives under the root it was pointed at, in three
places, and nothing accumulates anywhere else:

  cache   <root>/.photofocus/cache/   RAW previews + report thumbnails. Always
                                       safe to remove; rebuilt on demand.
  dupes   <root>/_dupes/               the duplicates `apply` moved aside. Removing
                                       this is the real, permanent deletion.
  rejected <root>/_rejected/           the photos the user set aside by hand.
                                       Removing this is just as permanent.
  index   <root>/.photofocus/         the index, report and undo history.

`_fixed/` holds the corrected photos, i.e. the result, so `clean` never touches it."""

from __future__ import annotations

import shutil
from pathlib import Path

from photofocus.db import DB_DIRNAME
from photofocus.explain import WHY_NAME
from photofocus.media import DUPES_DIRNAME, FIXED_DIRNAME, REJECTED_DIRNAME

PARTS = ("cache", "dupes", "rejected", "index")


def _paths(root: Path) -> dict[str, Path]:
    from photofocus import db

    db.adopt_legacy(root)
    return {
        "cache": root / DB_DIRNAME / "cache",
        "dupes": root / DUPES_DIRNAME,
        "rejected": root / REJECTED_DIRNAME,
        "index": root / DB_DIRNAME,
    }


def _usage(path: Path) -> tuple[int, int]:
    """(bytes, files) under path; (0, 0) if it doesn't exist."""
    if not path.exists():
        return (0, 0)
    size = files = 0
    for p in path.rglob("*"):
        if p.is_file():
            size += p.stat().st_size
            # The app's list of why each file is there is not one of the files.
            files += p.name != WHY_NAME or p.parent != path
    return (size, files)


def usage(root: Path) -> dict[str, dict]:
    paths = _paths(root)
    out = {k: dict(zip(("bytes", "files"), _usage(p)), path=p) for k, p in paths.items()}
    out["fixed"] = dict(zip(("bytes", "files"), _usage(root / FIXED_DIRNAME)),
                        path=root / FIXED_DIRNAME)
    return out


def remove(root: Path, parts: list[str]) -> int:
    """Delete the named parts. Returns bytes freed. Caller must close the DB first."""
    paths = _paths(root)
    freed = 0
    # Removing the index removes the cache inside it; don't count it twice.
    if "index" in parts:
        parts = [p for p in parts if p != "cache"]
    for part in parts:
        p = paths[part]
        if p.exists():
            freed += _usage(p)[0]
            shutil.rmtree(p)
    return freed
