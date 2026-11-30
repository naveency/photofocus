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

LAYOUTS = {"year/month": "%Y/%m", "year/month/day": "%Y/%m/%d", "year": "%Y",
           "keep": None}   # keep: every file stays in the folder it is in (renaming only)
DEFAULT_LAYOUT = "year/month"
_BAD_IN_NAMES = '\\/:*?"<>|'


def clean_prefix(prefix: str | None) -> str:
    """The prefix as it will be used in file names, '' for none. Raises
    ValueError when it could not be part of a file name."""
    prefix = (prefix or "").strip().rstrip("_").strip()
    if any(c in _BAD_IN_NAMES or ord(c) < 32 for c in prefix) or prefix.startswith("."):
        raise ValueError('the prefix cannot contain \\ / : * ? " < > | or start with a dot')
    if len(prefix) > 60:
        raise ValueError("the prefix is too long (60 characters at most)")
    return prefix


def first_date(conn) -> str | None:
    """The capture date of the folder's earliest dated file, 'YYYY-MM-DD'."""
    for (value,) in conn.execute("SELECT capture_time FROM meta WHERE capture_time IS NOT NULL "
                                 "ORDER BY capture_time"):
        when = _when(value)
        if when:
            return when.strftime("%Y-%m-%d")
    return None


def _when(capture_time: str | None) -> datetime | None:
    if not capture_time:
        return None
    try:
        return datetime.fromisoformat(capture_time.replace("Z", ""))
    except ValueError:
        return None


def plan(conn, root: Path, layout: str = DEFAULT_LAYOUT, rename: bool = False,
         prefix: str = "") -> dict:
    """What organising would do: {"moves": [{id, from, to}], "conflicts": n,
    "undated": n, "in_place": n}.

    Names: as they are; with `rename`, the date and time in front; with a
    `prefix`, that and a number: Diwali_001.CR3, Diwali_002.CR3 ... in the
    order the shots were taken (shots with no date last, by name), the number
    as wide as the count of shots needs. A shot's files share its number."""
    if layout not in LAYOUTS:
        raise ValueError(f"layout must be one of {sorted(LAYOUTS)}")
    prefix = clean_prefix(prefix)
    aside = {r["file_id"] for r in conn.execute(
        "SELECT file_id FROM group_members WHERE role='move'")}
    shots: dict = {}
    # The places and names that belong to set-aside files: where each one is
    # listed, and where one already moved aside would go back to. They are
    # never given to another file, so "Put back" always finds its place free.
    reserved = {r["from_path"].lower() for r in conn.execute("SELECT from_path FROM moves")}
    for r in conn.execute(
            "SELECT f.id, f.rel_path, f.kind, m.capture_time FROM files f "
            "LEFT JOIN meta m ON m.file_id=f.id ORDER BY f.rel_path"):
        if r["id"] in aside:
            reserved.add(r["rel_path"].lower())
            continue
        p = PurePosixPath(r["rel_path"])
        shots.setdefault((str(p.parent).lower(), p.stem.lower()), []).append(r)

    def taken_at(files):
        # The still's date speaks for the shot; a clip's own date is the fallback.
        stills = [f for f in files if f["kind"] != "video"] or files
        return next((w for w in (_when(f["capture_time"]) for f in stills) if w), None)

    dated = [(taken_at(files), files) for files in shots.values()]
    # In the order taken, for the numbers; shots taken in the same second by name.
    dated.sort(key=lambda s: (s[0] is None, s[0] or datetime.min, s[1][0]["rel_path"].lower()))
    # A number a set-aside photo was given earlier stays that photo's: the
    # kept ones are numbered around it, and the gap closes only once the
    # set-aside photo is deleted for good.
    held = set()
    if prefix:
        mark = prefix.lower() + "_"
        for path in reserved:
            stem = PurePosixPath(path).stem
            if stem.startswith(mark) and stem[len(mark):].isdigit():
                held.add(int(stem[len(mark):]))
    numbers, n = [], 0
    for _shot in dated:
        n += 1
        while n in held:
            n += 1
        numbers.append(n)
    width = len(str(max(numbers, default=1)))

    wanted, undated = [], 0     # (file, where it should be)
    for number, (when, files) in zip(numbers, dated):
        if when is None and not prefix:
            undated += len(files)   # nothing to go by: these stay as they are
            continue
        for f in files:
            p = PurePosixPath(f["rel_path"])
            # A shot with no date is numbered too, but has no dated folder to go to.
            folder = str(p.parent) if LAYOUTS[layout] is None or when is None else when.strftime(LAYOUTS[layout])
            if prefix:
                name = f"{prefix}_{number:0{width}d}{p.suffix}"
            else:
                stamp = when.strftime("%Y%m%d_%H%M%S_")
                name = p.name if not rename or p.name.startswith(stamp) else stamp + p.name
            wanted.append((f, name if folder in (".", "") else f"{folder}/{name}"))

    # A name held by a file that is itself about to move away is not taken:
    # numbering a folder again shifts every file onto its neighbour's old name.
    leaving = {f["rel_path"].lower() for f, to in wanted if to != f["rel_path"]}
    moves, in_place, conflicts = [], 0, 0
    taken: set[str] = set()
    for f, to in wanted:
        if to == f["rel_path"]:
            in_place += 1
        elif to.lower() == f["rel_path"].lower():
            in_place += 1    # only the case of letters differs: the same file on Windows
        elif (to.lower() in taken or to.lower() in reserved
              or (to.lower() not in leaving and (root / to).exists())):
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
          progress=None, prefix: str = "") -> dict:
    todo = plan(conn, root, layout, rename, prefix)
    batch = time.time()
    moved = done = 0
    # A file whose new name is still held by another file waits for that one
    # to move first, so the list is gone through until a pass moves nothing.
    # Each move is made into a free place, which is what lets undo, going
    # backwards, find every old place free again.
    waiting = todo["moves"]
    while waiting:
        still = []
        for m in waiting:
            src, dst = root / m["from"], root / m["to"]
            if not src.is_file():
                done += 1
            elif dst.exists():
                still.append(m)
                continue
            else:
                dst.parent.mkdir(parents=True, exist_ok=True)
                src.rename(dst)
                conn.execute("UPDATE files SET rel_path=? WHERE id=?", (m["to"], m["id"]))
                conn.execute("INSERT INTO relocations (file_id, from_path, to_path, applied_at) "
                             "VALUES (?,?,?,?)", (m["id"], m["from"], m["to"], batch))
                conn.commit()   # per file, so an interrupted run is still undoable
                _prune(root, src.parent)
                moved += 1
                done += 1
            if progress:
                progress(done, len(todo["moves"]))
        if len(still) == len(waiting):
            break               # what is left is in the way of itself: left alone
        waiting = still
    skipped = len(todo["moves"]) - moved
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
