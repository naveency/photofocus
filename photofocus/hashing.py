"""Stage 2a — content hashing. Streamed SHA-256 of file bytes.

Byte-identical files (same hash) are exact duplicates regardless of format — this
is what catches the "copied the same file several times" case across folders/months."""

from __future__ import annotations

import hashlib
from pathlib import Path

_CHUNK = 1 << 20  # 1 MiB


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
    for i, r in enumerate(rows, 1):
        try:
            digest = sha256_file(root / r["rel_path"])
        except OSError:
            continue
        conn.execute("UPDATE files SET sha256=? WHERE id=?", (digest, r["id"]))
        if i % 200 == 0:
            conn.commit()
        if progress:
            progress(i, total)
    conn.commit()
    return total
