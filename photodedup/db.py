"""SQLite manifest — the single source of truth for a media root.

Lives at ``<root>/.photo-dedup/index.db`` so it travels with the library and a
re-run picks up where the last left off. The full schema (including tables used
only by later phases) is created up front so no migrations are needed.
"""

from __future__ import annotations

import sqlite3
from pathlib import Path

DB_DIRNAME = ".photo-dedup"
DB_FILENAME = "index.db"

SCHEMA = """
CREATE TABLE IF NOT EXISTS files (
    id         INTEGER PRIMARY KEY,
    rel_path   TEXT UNIQUE NOT NULL,   -- POSIX-style, relative to the media root
    size       INTEGER NOT NULL,
    mtime      REAL NOT NULL,
    kind       TEXT NOT NULL,          -- image | raw | video
    ext        TEXT NOT NULL,
    sha256     TEXT,                   -- NULL until hashed
    scanned_at REAL
);
CREATE INDEX IF NOT EXISTS idx_files_sha ON files(sha256);

CREATE TABLE IF NOT EXISTS meta (
    file_id      INTEGER PRIMARY KEY REFERENCES files(id) ON DELETE CASCADE,
    capture_time TEXT,                 -- ISO-8601, best available
    camera       TEXT,                 -- "Make Model"
    width        INTEGER,
    height       INTEGER,
    duration     REAL,                 -- seconds, video only
    gps_lat      REAL,
    gps_lon      REAL
);

CREATE TABLE IF NOT EXISTS hashes (
    file_id   INTEGER PRIMARY KEY REFERENCES files(id) ON DELETE CASCADE,
    phash     TEXT,                  -- 64-bit perceptual hash, hex
    dhash     TEXT,                  -- 64-bit difference hash, hex
    sharpness REAL                   -- Laplacian variance (focus proxy); NULL for video
);

CREATE TABLE IF NOT EXISTS groups (
    id     INTEGER PRIMARY KEY,
    kind   TEXT NOT NULL,              -- exact | near | raw_jpeg
    reason TEXT
);

CREATE TABLE IF NOT EXISTS group_members (
    group_id INTEGER NOT NULL REFERENCES groups(id) ON DELETE CASCADE,
    file_id  INTEGER NOT NULL REFERENCES files(id) ON DELETE CASCADE,
    role     TEXT NOT NULL,            -- keeper | move | keep_both | undecided
    score    REAL,
    PRIMARY KEY (group_id, file_id)
);

CREATE TABLE IF NOT EXISTS moves (
    id         INTEGER PRIMARY KEY,
    file_id    INTEGER REFERENCES files(id) ON DELETE SET NULL,
    from_path  TEXT NOT NULL,
    to_path    TEXT NOT NULL,
    applied_at REAL
);

-- Camera settings per file (the `settings` stage): what the camera was set to,
-- so wrong white balance / picture style / exposure compensation can be spotted.
CREATE TABLE IF NOT EXISTS settings (
    file_id       INTEGER PRIMARY KEY REFERENCES files(id) ON DELETE CASCADE,
    orientation   INTEGER,             -- EXIF orientation 1-8
    wb_mode       TEXT,                -- Auto | Daylight | Tungsten | Manual Temperature ...
    color_temp    INTEGER,             -- Kelvin, when the camera recorded one
    wb_shift      TEXT,                -- "AB,GM" when non-zero
    picture_style TEXT,
    iso           INTEGER,
    exposure_comp REAL,
    exposure_mode TEXT,
    shutter       TEXT,
    fnumber       REAL,
    flash         TEXT,
    color_space   TEXT,
    quality       TEXT
);

-- Per-file picture quality (the `pick` stage): faces, eye state, face sharpness.
CREATE TABLE IF NOT EXISTS quality (
    file_id      INTEGER PRIMARY KEY REFERENCES files(id) ON DELETE CASCADE,
    faces        INTEGER,              -- faces considered (background faces ignored)
    eyes_closed  INTEGER,              -- of those, faces with eyes closed
    eyes_unknown INTEGER,              -- of those, faces whose eye state couldn't be read
    face_sharp   REAL,                 -- mean Laplacian variance over face crops
    detail       TEXT                  -- JSON: per-face box + blink score
);

-- Colour-corrected outputs written by the `fix` stage into <root>/_fixed/.
CREATE TABLE IF NOT EXISTS fixes (
    file_id  INTEGER PRIMARY KEY REFERENCES files(id) ON DELETE CASCADE,
    out_path TEXT NOT NULL,            -- POSIX-style, relative to the media root
    gain_r   REAL,
    gain_b   REAL,
    note     TEXT,
    fixed_at REAL
);
"""


def db_path(root: Path) -> Path:
    return root / DB_DIRNAME / DB_FILENAME


def connect(root: Path) -> sqlite3.Connection:
    """Open (creating if needed) the manifest for ``root`` and ensure the schema."""
    d = root / DB_DIRNAME
    d.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(db_path(root))
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA foreign_keys=ON")
    conn.executescript(SCHEMA)
    return conn
