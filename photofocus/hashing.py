"""Stage 2a — content hashing. Streamed SHA-256 of file bytes.

Byte-identical files (same hash) are exact duplicates regardless of format — this
is what catches the "copied the same file several times" case across folders/months."""

from __future__ import annotations

import hashlib
from pathlib import Path

from photofocus import parallel

# Read in large pieces: with a few files being read at once, a disk with moving
# parts then spends its time reading, not travelling between the files.
_CHUNK = 4 << 20  # 4 MiB
# Reading is the slow part here, not the arithmetic. A few files at once suits a
# solid-state disk; more would only make a hard disk or a memory card thrash.
_AT_ONCE = 4


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(_CHUNK), b""):
            h.update(chunk)
    return h.hexdigest()


def hash_all(conn, root: Path, progress=None) -> int:
    """Hash every file whose sha256 is still NULL. Returns count hashed."""
    rows = conn.execute(
        "SELECT id, rel_path FROM files WHERE sha256 IS NULL"
    ).fetchall()
    total = len(rows)
    seen = 0

    def work(r):
        try:
            return sha256_file(root / r["rel_path"])
        except OSError:
            return None

    def record(r, digest):
        nonlocal seen
        seen += 1
        if digest is not None:
            conn.execute("UPDATE files SET sha256=? WHERE id=?", (digest, r["id"]))
        if seen % 200 == 0:
            conn.commit()
        if progress:
            progress(seen, total)

    try:
        parallel.for_each(work, rows, record, limit=_AT_ONCE)
    finally:
        conn.commit()
    return total
