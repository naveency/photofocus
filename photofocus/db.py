"""SQLite manifest — the single source of truth for a media root.

Lives at ``<root>/.photofocus/index.db`` so it travels with the library and a
re-run picks up where the last left off. The full schema (including tables used
only by later phases) is created up front so no migrations are needed.
"""

from __future__ import annotations

import sqlite3
from pathlib import Path

DB_DIRNAME = ".photofocus"
LEGACY_DIRNAME = ".photo-dedup"   # the index folder's name before the tool was renamed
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
    applied_at REAL,
    why        TEXT                    -- why it was set aside, in words, kept for WHY.txt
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
    fixed_at REAL,
    adj      TEXT                      -- adjust.sig() of the hand adjustment it was written with
);

-- Picks made by hand in the app. Kept per file so they outlive a rebuild of the groups.
CREATE TABLE IF NOT EXISTS decisions (
    file_id    INTEGER PRIMARY KEY REFERENCES files(id) ON DELETE CASCADE,
    role       TEXT NOT NULL,          -- keeper | move
    decided_at REAL
);

-- Brightness figures per photo (the cull stage): spotting black and blown-out frames.
CREATE TABLE IF NOT EXISTS looks (
    file_id     INTEGER PRIMARY KEY REFERENCES files(id) ON DELETE CASCADE,
    luma_mean   REAL,                  -- 0-1
    dark_frac   REAL,                  -- share of pixels that are nearly black
    bright_frac REAL,                  -- share of pixels that are nearly white
    luma_std    REAL,                  -- 0-1; near zero = nothing in the frame
    hist        TEXT                   -- 64-bin colour histogram, hex (scenes.py)
);

-- Moves made by `organise` (into dated folders), for its undo.
CREATE TABLE IF NOT EXISTS relocations (
    id         INTEGER PRIMARY KEY,
    file_id    INTEGER REFERENCES files(id) ON DELETE SET NULL,
    from_path  TEXT NOT NULL,
    to_path    TEXT NOT NULL,
    applied_at REAL
);

-- Colour adjustments made by hand in the app (see adjust.py), applied by `fix`.
CREATE TABLE IF NOT EXISTS adjust (
    file_id INTEGER PRIMARY KEY REFERENCES files(id) ON DELETE CASCADE,
    params  TEXT NOT NULL              -- JSON
);

-- How one RAW is turned into a picture, where that was chosen for the photo
-- itself and differs from the folder's choice (fix.py).
CREATE TABLE IF NOT EXISTS sources (
    file_id INTEGER PRIMARY KEY REFERENCES files(id) ON DELETE CASCADE,
    source  TEXT NOT NULL              -- camera | engine
);

-- Why the app decided what it did about a photo (explain.py turns these into
-- sentences). One row per photo and topic, written by the stage that decided:
-- exact / near / scene / cross (which shot is kept), flag (worth a second
-- look), exposure / contrast / highlights / shadows / faces / angle (auto adjust),
-- wb and source (written copies). `facts` holds the figures as JSON.
CREATE TABLE IF NOT EXISTS reasons (
    file_id INTEGER NOT NULL REFERENCES files(id) ON DELETE CASCADE,
    topic   TEXT NOT NULL,
    code    TEXT NOT NULL,
    facts   TEXT,
    made_at REAL,
    PRIMARY KEY (file_id, topic)
);

-- Choices made in the app for this folder (e.g. how its RAW files are
-- converted). Kept here, with the folder, and nowhere else.
CREATE TABLE IF NOT EXISTS options (
    key   TEXT PRIMARY KEY,
    value TEXT
);

-- What has been uploaded from this folder, by destination (upload.py). The
-- destinations themselves belong to the app; this record stays with the folder.
CREATE TABLE IF NOT EXISTS uploads (
    dest_id     TEXT NOT NULL,
    what        TEXT NOT NULL,         -- 'fixed' or 'originals'
    rel_path    TEXT NOT NULL,         -- within _fixed, or within the folder
    size        INTEGER,
    mtime       REAL,
    uploaded_at REAL,
    remote      TEXT,                  -- where it went
    PRIMARY KEY (dest_id, what, rel_path)
);

-- What the user has looked at and passed (review.py): `what` is 'edit' for
-- the Edit tab, 'pick:<category>' for a pick checked on the Review tab. Kept
-- per photo, as the groups are rebuilt by every scan.
CREATE TABLE IF NOT EXISTS reviewed (
    file_id INTEGER NOT NULL REFERENCES files(id) ON DELETE CASCADE,
    what    TEXT NOT NULL,
    at      REAL,
    PRIMARY KEY (file_id, what)
);
"""


def get_option(conn, key: str, default: str | None = None) -> str | None:
    row = conn.execute("SELECT value FROM options WHERE key=?", (key,)).fetchone()
    return row[0] if row and row[0] is not None else default


def set_option(conn, key: str, value: str | None) -> None:
    conn.execute("INSERT OR REPLACE INTO options (key, value) VALUES (?, ?)", (key, value))
    conn.commit()


def adopt_legacy(root: Path) -> None:
    """A folder indexed when the tool was called photo-dedup keeps its index in
    `.photo-dedup`. Rename it in place, so picks, adjustments and the undo
    history carry over. Done only when there is no new-style index yet."""
    old, new = root / LEGACY_DIRNAME, root / DB_DIRNAME
    if old.is_dir() and not new.exists():
        try:
            old.rename(new)
        except OSError:
            pass   # in use or read-only: the folder then simply looks unscanned


def db_path(root: Path) -> Path:
    adopt_legacy(root)
    return root / DB_DIRNAME / DB_FILENAME


def connect(root: Path, handed_over: bool = False) -> sqlite3.Connection:
    """Open (creating if needed) the manifest for ``root`` and ensure the schema.

    `handed_over`: the connection is used by one worker thread and closed later
    by the thread that started the work (SQLite otherwise refuses that)."""
    adopt_legacy(root)
    d = root / DB_DIRNAME
    d.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(db_path(root), check_same_thread=not handed_over)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA foreign_keys=ON")
    conn.executescript(SCHEMA)
    # An index made before hand adjustments existed has no fixes.adj column.
    if "adj" not in {r["name"] for r in conn.execute("PRAGMA table_info(fixes)")}:
        conn.execute("ALTER TABLE fixes ADD COLUMN adj TEXT")
    # ... nor moves.why, from before reasons were recorded.
    if "why" not in {r["name"] for r in conn.execute("PRAGMA table_info(moves)")}:
        conn.execute("ALTER TABLE moves ADD COLUMN why TEXT")
    # ... and one made before blank frames and scenes were looked for lacks these.
    have = {r["name"] for r in conn.execute("PRAGMA table_info(looks)")}
    for col, kind in (("luma_std", "REAL"), ("hist", "TEXT")):
        if col not in have:
            conn.execute(f"ALTER TABLE looks ADD COLUMN {col} {kind}")
    return conn
