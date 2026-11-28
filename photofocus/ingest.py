"""Stage 0 — ingest. Walk the media root and register every file in the manifest.

Idempotent: a file already recorded with the same (size, mtime) is left untouched
so re-runs skip work. A changed file resets its sha256/meta/hashes so downstream
stages recompute. Files that have disappeared from disk are pruned (which cascades
to their meta/hashes/group rows)."""

from __future__ import annotations

import time
from pathlib import Path

from photofocus import media


def ingest(conn, root: Path) -> dict:
    """Sync the manifest with the files currently on disk. Returns counts."""
    seen: set[str] = set()
    added = changed = unchanged = 0

    for abs_path, rel, kind, ext in media.iter_media(root):
        seen.add(rel)
        st = abs_path.stat()
        row = conn.execute(
            "SELECT id, size, mtime FROM files WHERE rel_path = ?", (rel,)
        ).fetchone()

        if row is None:
            conn.execute(
                "INSERT INTO files (rel_path, size, mtime, kind, ext, scanned_at) "
                "VALUES (?, ?, ?, ?, ?, ?)",
                (rel, st.st_size, st.st_mtime, kind, ext, time.time()),
            )
            added += 1
        elif row["size"] != st.st_size or abs(row["mtime"] - st.st_mtime) > 1e-6:
            # Content changed — reset derived data so it is recomputed.
            fid = row["id"]
            conn.execute(
                "UPDATE files SET size=?, mtime=?, kind=?, ext=?, sha256=NULL, scanned_at=? "
                "WHERE id=?",
                (st.st_size, st.st_mtime, kind, ext, time.time(), fid),
            )
            conn.execute("DELETE FROM meta WHERE file_id=?", (fid,))
            for t in ("hashes", "settings", "quality", "fixes", "looks"):
                conn.execute(f"DELETE FROM {t} WHERE file_id=?", (fid,))
            changed += 1
        else:
            unchanged += 1

    # Prune rows whose files are gone (ON DELETE CASCADE clears dependents).
    removed = 0
    for r in conn.execute("SELECT id, rel_path FROM files").fetchall():
        if r["rel_path"] not in seen:
            conn.execute("DELETE FROM files WHERE id=?", (r["id"],))
            removed += 1

    conn.commit()
    return {
        "added": added,
        "changed": changed,
        "unchanged": unchanged,
        "removed": removed,
        "total": len(seen),
    }
