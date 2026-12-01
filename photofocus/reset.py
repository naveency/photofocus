"""Reset a folder: put everything back the way it was before photofocus.

In order:

  1. every file moved aside (to _dupes or _rejected) and every file moved by
     Organise goes back to where it came from, newest move first, so a file
     that was moved more than once travels back the way it came;
  2. a file found in _dupes or _rejected with no record of its move (the index
     was removed in between) goes back to the same place under the folder;
  3. only when nothing was left stranded: the corrected copies (_fixed) and the
     index (.photofocus) are removed, and the emptied set-aside folders with them.

Nothing of the user's is ever overwritten or deleted. A file whose old place is
taken by another file stays where it is, and then step 3 does not happen: the
index is the only record of where things came from, so it is kept until every
file is home. What is removed in step 3 is only what this tool made."""

from __future__ import annotations

import shutil
from pathlib import Path

from photofocus.db import DB_DIRNAME
from photofocus.explain import WHY_NAME
from photofocus.media import DUPES_DIRNAME, FIXED_DIRNAME, REJECTED_DIRNAME
from photofocus.organise import _prune

ASIDE = (DUPES_DIRNAME, REJECTED_DIRNAME)


def _recorded(conn) -> list[dict]:
    """Every recorded move of both kinds, newest first."""
    out = [{"table": "moves", "id": r["id"], "file_id": None, "from": r["from_path"],
            "to": r["to_path"], "at": r["applied_at"] or 0}
           for r in conn.execute("SELECT id, from_path, to_path, applied_at FROM moves")]
    out += [{"table": "relocations", "id": r["id"], "file_id": r["file_id"], "from": r["from_path"],
             "to": r["to_path"], "at": r["applied_at"] or 0}
            for r in conn.execute("SELECT id, file_id, from_path, to_path, applied_at FROM relocations")]
    out.sort(key=lambda m: (m["at"], m["id"]), reverse=True)
    return out


def _unrecorded(root: Path, known: set[str]) -> list[tuple[Path, Path]]:
    """(where it is, where it goes) for files in the set-aside folders that no
    record covers."""
    out = []
    for name in ASIDE:
        base = root / name
        if base.is_dir():
            for p in sorted(base.rglob("*")):
                if p == base / WHY_NAME:
                    continue   # the app's own list of what is there, not a photo
                if p.is_file() and p.relative_to(root).as_posix() not in known:
                    out.append((p, root / p.relative_to(base)))
    return out


def plan(conn, root: Path) -> dict:
    """What a reset would do, without doing it."""
    moves = _recorded(conn)
    aside = [m for m in moves if m["table"] == "moves" and (root / m["to"]).is_file()]
    organised = [m for m in moves if m["table"] == "relocations" and (root / m["to"]).is_file()]
    loose = _unrecorded(root, {m["to"] for m in moves})
    fixed = root / FIXED_DIRNAME
    return {
        "aside": len(aside) + len(loose),
        "organised": len(organised),
        "fixed": sum(1 for p in fixed.rglob("*") if p.is_file()) if fixed.is_dir() else 0,
    }


def put_back(conn, root: Path, progress=None) -> dict:
    """Steps 1 and 2. Returns how many files went back and the ones that could
    not: {"restored", "blocked": [paths whose old place is taken], "gone"}."""
    moves = _recorded(conn)
    restored, gone, blocked = 0, 0, []
    for i, m in enumerate(moves, 1):
        src, dst = root / m["to"], root / m["from"]
        if not src.is_file():
            gone += 1          # deleted by hand since: nothing to put back
            conn.execute(f"DELETE FROM {m['table']} WHERE id=?", (m["id"],))
        elif dst.exists():
            blocked.append(m["to"])
        else:
            dst.parent.mkdir(parents=True, exist_ok=True)
            src.rename(dst)
            if m["file_id"] is not None:
                conn.execute("UPDATE files SET rel_path=? WHERE id=?", (m["from"], m["file_id"]))
            conn.execute(f"DELETE FROM {m['table']} WHERE id=?", (m["id"],))
            _prune(root, src.parent)
            restored += 1
        conn.commit()   # per file, so a run that is interrupted can be continued
        if progress:
            progress(i, len(moves))
    for src, dst in _unrecorded(root, set(blocked)):
        if dst.exists():
            blocked.append(src.relative_to(root).as_posix())
        else:
            dst.parent.mkdir(parents=True, exist_ok=True)
            src.rename(dst)
            _prune(root, src.parent)
            restored += 1
    from photofocus import explain
    explain.write_why_files(conn, root)   # what is still there, if anything was blocked
    return {"restored": restored, "blocked": blocked, "gone": gone}


def remove_made(root: Path) -> dict:
    """Step 3: remove what this tool made. The database must be closed first."""
    fixed = root / FIXED_DIRNAME
    copies = sum(1 for p in fixed.rglob("*") if p.is_file()) if fixed.is_dir() else 0
    shutil.rmtree(fixed, ignore_errors=True)
    for name in ASIDE:           # only if empty: rmdir refuses a folder with anything in it
        base = root / name
        if base.is_dir():
            (base / WHY_NAME).unlink(missing_ok=True)
            for d in sorted((p for p in base.rglob("*") if p.is_dir()), reverse=True):
                try:
                    d.rmdir()
                except OSError:
                    pass
            try:
                base.rmdir()
            except OSError:
                pass
    shutil.rmtree(root / DB_DIRNAME, ignore_errors=True)
    return {"copies_removed": copies}
