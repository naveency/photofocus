"""Stage 6 — apply / undo. Move every file with role 'move' into <root>/_dupes/,
mirroring its relative path, and record each move so `undo` can reverse it.
Nothing is ever deleted or overwritten."""

from __future__ import annotations

import time
from pathlib import Path

from photofocus.media import DUPES_DIRNAME, REJECTED_DIRNAME


def plan(conn, root: Path) -> list[dict]:
    """Files that would be moved: role 'move', still present at their original path.

    Where each goes says who decided: a file the user set aside by hand goes to
    _rejected, one the scan picked (a duplicate or the weaker of similar shots)
    goes to _dupes. The two can then be looked through, and emptied, separately."""
    rows = conn.execute(
        "SELECT DISTINCT f.id, f.rel_path, f.size FROM group_members gm "
        "JOIN files f ON f.id = gm.file_id WHERE gm.role='move' ORDER BY f.rel_path"
    ).fetchall()
    by_hand = {r["file_id"] for r in conn.execute("SELECT file_id FROM decisions WHERE role='move'")}
    return [{"id": r["id"], "rel_path": r["rel_path"], "size": r["size"] or 0,
             "by_hand": r["id"] in by_hand,
             "to": f"{REJECTED_DIRNAME if r['id'] in by_hand else DUPES_DIRNAME}/{r['rel_path']}"}
            for r in rows if (root / r["rel_path"]).is_file()]


def undecided_count(conn) -> int:
    return conn.execute(
        "SELECT COUNT(DISTINCT group_id) FROM group_members WHERE role='undecided'"
    ).fetchone()[0]


def apply(conn, root: Path, progress=None) -> dict:
    from photofocus import explain

    todo = plan(conn, root)
    batch = time.time()
    moved = skipped = rejected = 0
    for i, m in enumerate(todo, 1):
        src, dst = root / m["rel_path"], root / m["to"]
        if dst.exists():
            skipped += 1  # never overwrite something already set aside
        else:
            dst.parent.mkdir(parents=True, exist_ok=True)
            why = explain.aside_line(conn, m["id"])   # before the move: the index forgets it later
            src.rename(dst)
            conn.execute(
                "INSERT INTO moves (file_id, from_path, to_path, applied_at, why) VALUES (?,?,?,?,?)",
                (m["id"], m["rel_path"], m["to"], batch, why),
            )
            conn.commit()  # per file, so an interrupted run is still undoable
            moved += 1
            rejected += m["by_hand"]
        if progress:
            progress(i, len(todo))
    explain.write_why_files(conn, root)
    return {"moved": moved, "skipped": skipped, "bytes": sum(m["size"] for m in todo),
            "rejected": rejected, "dupes": moved - rejected}


def undo(conn, root: Path, progress=None) -> dict:
    """Reverse the most recent `apply` batch."""
    last = conn.execute("SELECT MAX(applied_at) FROM moves").fetchone()[0]
    if last is None:
        return {"restored": 0, "skipped": 0}
    rows = conn.execute(
        "SELECT id, from_path, to_path FROM moves WHERE applied_at=? ORDER BY id DESC", (last,)
    ).fetchall()
    restored = skipped = 0
    for i, r in enumerate(rows, 1):
        src, dst = root / r["to_path"], root / r["from_path"]
        if not src.is_file() or dst.exists():
            skipped += 1  # leave the record so the problem stays visible
        else:
            dst.parent.mkdir(parents=True, exist_ok=True)
            src.rename(dst)
            conn.execute("DELETE FROM moves WHERE id=?", (r["id"],))
            conn.commit()
            restored += 1
        if progress:
            progress(i, len(rows))
    from photofocus import explain
    explain.write_why_files(conn, root)
    return {"restored": restored, "skipped": skipped}
