"""Stage 3a — perceptual hashing. Compute pHash + dHash (+ sharpness) for every
image/RAW, and a mid-frame pHash for every video, storing them in `hashes`.

Only files missing a `hashes` row are processed, so re-runs are incremental. RAW
goes through its embedded-preview path; everything is cached for the AI stage."""

from __future__ import annotations

from pathlib import Path

import imagehash

from photofocus import imaging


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
    done = 0

    for i, r in enumerate(rows, 1):
        kind = r["kind"]
        if kind == "video":
            img = imaging.video_frame(root, r["id"], r["rel_path"], r["duration"])
            sharp = None
        else:
            img = imaging.load_image(root, r["id"], r["rel_path"], kind)
            sharp = imaging.sharpness(img) if img is not None else None

        if img is None:
            # Record an empty row so we don't retry a broken file every run.
            conn.execute(
                "INSERT OR REPLACE INTO hashes (file_id, phash, dhash, sharpness) "
                "VALUES (?, NULL, NULL, NULL)", (r["id"],),
            )
        else:
            phash, dhash = _hash_image(img)
            conn.execute(
                "INSERT OR REPLACE INTO hashes (file_id, phash, dhash, sharpness) "
                "VALUES (?, ?, ?, ?)", (r["id"], phash, dhash, sharp),
            )
            done += 1

        if i % 100 == 0:
            conn.commit()
        if progress:
            progress(i, total)

    conn.commit()
    return done
