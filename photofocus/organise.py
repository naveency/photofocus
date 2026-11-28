"""Organise: move the kept photos and videos into dated folders (and optionally
give them dated names). Like `apply`, every move is recorded and the last run
can be undone; nothing is deleted or overwritten.

A shot's files travel together: a RAW, its camera JPEG and a Live Photo clip
share a name, so they share a destination. Files without a capture date, and
files that have been set aside as duplicates, stay where they are."""

from __future__ import annotations

import time
from datetime import datetime
from pathlib import Path, PurePosixPath

LAYOUTS = {"year/month": "%Y/%m", "year/month/day": "%Y/%m/%d", "year": "%Y"}
DEFAULT_LAYOUT = "year/month"


def _when(capture_time: str | None) -> datetime | None:
    if not capture_time:
        return None
    try:
        return datetime.fromisoformat(capture_time.replace("Z", ""))
    except ValueError:
        return None


def plan(conn, root: Path, layout: str = DEFAULT_LAYOUT, rename: bool = False) -> dict:
    """What organising would do: {"moves": [{id, from, to}], "conflicts": n,
    "undated": n, "in_place": n}."""
    if layout not in LAYOUTS:
        raise ValueError(f"layout must be one of {sorted(LAYOUTS)}")
    aside = {r["file_id"] for r in conn.execute(
        "SELECT file_id FROM group_members WHERE role='move'")}
    shots: dict = {}
    for r in conn.execute(
            "SELECT f.id, f.rel_path, f.kind, m.capture_time FROM files f "
            "LEFT JOIN meta m ON m.file_id=f.id ORDER BY f.rel_path"):
        if r["id"] in aside:
            continue
        p = PurePosixPath(r["rel_path"])
        shots.setdefault((str(p.parent).lower(), p.stem.lower()), []).append(r)

    moves, undated, in_place, conflicts = [], 0, 0, 0
    taken: set[str] = set()
    for files in shots.values():
        # The still's date speaks for the shot; a clip's own date is the fallback.
        stills = [f for f in files if f["kind"] != "video"] or files
        when = next((w for w in (_when(f["capture_time"]) for f in stills) if w), None)
        if when is None:
            undated += len(files)
            continue
        folder = when.strftime(LAYOUTS[layout])
        stamp = when.strftime("%Y%m%d_%H%M%S_")
        for f in files:
            p = PurePosixPath(f["rel_path"])
            name = p.name if not rename or p.name.startswith(stamp) else stamp + p.name
            to = f"{folder}/{name}"
            if to == f["rel_path"]:
                in_place += 1
            elif to.lower() in taken or (root / to).exists():
                conflicts += 1   # never overwrite: the file stays where it is
            else:
                taken.add(to.lower())
                moves.append({"id": f["id"], "from": f["rel_path"], "to": to})
    return {"moves": moves, "conflicts": conflicts, "undated": undated, "in_place": in_place}


def _prune(root: Path, folder: Path) -> None:
    """Remove folders the move left empty, up to (not including) the root."""
    while folder != root and root in folder.parents:
        try:
            folder.rmdir()   # fails, and stops us, as soon as one is not empty
        except OSError:
            return
        folder = folder.parent


def apply(conn, root: Path, layout: str = DEFAULT_LAYOUT, rename: bool = False,
          progress=None) -> dict:
    todo = plan(conn, root, layout, rename)
    batch = time.time()
    moved = skipped = 0
    for n, m in enumerate(todo["moves"], 1):
        src, dst = root / m["from"], root / m["to"]
        if not src.is_file() or dst.exists():
            skipped += 1
        else:
            dst.parent.mkdir(parents=True, exist_ok=True)
            src.rename(dst)
            conn.execute("UPDATE files SET rel_path=? WHERE id=?", (m["to"], m["id"]))
            conn.execute("INSERT INTO relocations (file_id, from_path, to_path, applied_at) "
                         "VALUES (?,?,?,?)", (m["id"], m["from"], m["to"], batch))
            conn.commit()   # per file, so an interrupted run is still undoable
            _prune(root, src.parent)
            moved += 1
        if progress:
            progress(n, len(todo["moves"]))
    return {"moved": moved, "skipped": skipped + todo["conflicts"],
            "undated": todo["undated"], "in_place": todo["in_place"]}


def undoable(conn) -> int:
    last = conn.execute("SELECT MAX(applied_at) FROM relocations").fetchone()[0]
    if last is None:
        return 0
    return conn.execute("SELECT COUNT(*) FROM relocations WHERE applied_at=?", (last,)).fetchone()[0]


def undo(conn, root: Path, progress=None) -> dict:
    """Put the files of the most recent organise run back where they were."""
    last = conn.execute("SELECT MAX(applied_at) FROM relocations").fetchone()[0]
    if last is None:
        return {"restored": 0, "skipped": 0}
    rows = conn.execute("SELECT id, file_id, from_path, to_path FROM relocations "
                        "WHERE applied_at=? ORDER BY id DESC", (last,)).fetchall()
    restored = skipped = 0
    for n, r in enumerate(rows, 1):
        src, dst = root / r["to_path"], root / r["from_path"]
        if not src.is_file() or dst.exists():
            skipped += 1   # the record stays, so the problem stays visible
        else:
            dst.parent.mkdir(parents=True, exist_ok=True)
            src.rename(dst)
            if r["file_id"] is not None:
                conn.execute("UPDATE files SET rel_path=? WHERE id=?", (r["from_path"], r["file_id"]))
            conn.execute("DELETE FROM relocations WHERE id=?", (r["id"],))
            conn.commit()
            _prune(root, src.parent)
            restored += 1
        if progress:
            progress(n, len(rows))
    return {"restored": restored, "skipped": skipped}
