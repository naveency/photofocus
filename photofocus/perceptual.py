"""Stage 3a — perceptual hashing. Compute pHash + dHash (+ sharpness) for every
image/RAW, and a mid-frame pHash for every video, storing them in `hashes`.

Only files missing a `hashes` row are processed, so re-runs are incremental. RAW
goes through its embedded-preview path; everything is cached for the AI stage."""

from __future__ import annotations

from pathlib import Path

import imagehash

from photofocus import imaging, parallel


def _hash_image(img):
    phash = str(imagehash.phash(img))   # 16 hex chars (64-bit)
    dhash = str(imagehash.dhash(img))
    return phash, dhash


def compute(conn, root: Path, progress=None) -> int:
    """Populate `hashes` for files that don't have it yet. Returns count done."""
    rows = conn.execute(
        "SELECT f.id, f.rel_path, f.kind, m.duration "
        "FROM files f "
        "LEFT JOIN hashes h ON h.file_id = f.id "
        "LEFT JOIN meta m ON m.file_id = f.id "
        "WHERE h.file_id IS NULL"
    ).fetchall()
    total = len(rows)
    seen = done = 0

    def work(r):
        """Decode one file (for a RAW: pull out and keep its preview) and hash
        it. This is most of a first scan, and it runs on every core."""
        kind = r["kind"]
        if kind == "video":
            img = imaging.video_frame(root, r["id"], r["rel_path"], r["duration"])
            sharp = None
        else:
            img = imaging.load_image(root, r["id"], r["rel_path"], kind)
            sharp = imaging.sharpness(img) if img is not None else None
        if img is None:
            return None
        return (*_hash_image(img), sharp)

    def record(r, found):
        nonlocal seen, done
        seen += 1
        # A broken file gets an empty row, so it is not retried every run.
        phash, dhash, sharp = found or (None, None, None)
        conn.execute(
            "INSERT OR REPLACE INTO hashes (file_id, phash, dhash, sharpness) "
            "VALUES (?, ?, ?, ?)", (r["id"], phash, dhash, sharp),
        )
        done += found is not None
        if seen % 100 == 0:
            conn.commit()
        if progress:
            progress(seen, total)

    try:
        parallel.for_each(work, rows, record)
    finally:
        conn.commit()
    return done
