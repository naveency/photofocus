"""Stage 1 — metadata. Pull capture time / camera / dimensions / duration / GPS
via a batched ``exiftool`` call, plus the Google Takeout JSON sidecar when present
(its photoTakenTime is authoritative for Google's library)."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

from photofocus import parallel

# Tags requested from exiftool, in capture-time preference order for the date.
_DATE_TAGS = ["DateTimeOriginal", "CreateDate", "CreationDate", "MediaCreateDate"]
_TAGS = _DATE_TAGS + [
    "Make", "Model", "ImageWidth", "ImageHeight", "Duration",
    "GPSLatitude", "GPSLongitude",
]
_BATCH = 100


def _iso(dt: str | None) -> str | None:
    """Normalize exiftool's 'YYYY:MM:DD HH:MM:SS[...]' to ISO-8601, best-effort."""
    if not dt or not isinstance(dt, str):
        return None
    dt = dt.strip()
    if dt.startswith("0000"):
        return None
    # Split off any timezone/subsecond suffix, then fix the date separators.
    date_part, _, rest = dt.partition(" ")
    date_part = date_part.replace(":", "-", 2)
    return f"{date_part}T{rest}".rstrip("T") if rest else date_part


def _sidecar_capture_time(abs_path: Path) -> str | None:
    """Google Takeout writes '<name>.<ext>.json' (and variants) next to each file."""
    candidates = [
        abs_path.with_name(abs_path.name + ".json"),
        abs_path.with_name(abs_path.name + ".supplemental-metadata.json"),
    ]
    for c in candidates:
        if not c.is_file():
            continue
        try:
            data = json.loads(c.read_text(encoding="utf-8"))
        except Exception:  # noqa: BLE001
            continue
        ts = (data.get("photoTakenTime") or {}).get("timestamp")
        if ts:
            try:
                from datetime import datetime, timezone

                return datetime.fromtimestamp(int(ts), timezone.utc).strftime(
                    "%Y-%m-%dT%H:%M:%S"
                )
            except Exception:  # noqa: BLE001
                pass
    return None


def _run_exiftool(paths: list[Path]) -> list[dict]:
    from photofocus import runtime

    args = ["-j", "-n", "-q", "-fast"]
    for t in _TAGS:
        args.append(f"-{t}")
    args += [str(p) for p in paths]
    out = runtime.exiftool(args, text=True)
    if not out.stdout.strip():
        return []
    try:
        return json.loads(out.stdout)
    except json.JSONDecodeError:
        return []


def extract(conn, root: Path, progress=None) -> int:
    """Populate `meta` for every file that doesn't have it yet. Returns count done."""
    rows = conn.execute(
        "SELECT f.id, f.rel_path FROM files f "
        "LEFT JOIN meta m ON m.file_id = f.id WHERE m.file_id IS NULL"
    ).fetchall()
    if not rows:
        return 0

    id_by_abs = {str((root / r["rel_path"]).resolve()): r["id"] for r in rows}
    todo = [root / r["rel_path"] for r in rows]
    done = seen = 0

    def record(batch, recs):
        nonlocal done, seen
        for rec in recs:
            src = rec.get("SourceFile")
            if not src:
                continue
            fid = id_by_abs.get(str(Path(src).resolve()))
            if fid is None:
                continue

            capture = next((_iso(rec.get(t)) for t in _DATE_TAGS if rec.get(t)), None)
            sidecar = _sidecar_capture_time(Path(src))
            if sidecar:
                capture = sidecar  # authoritative

            make = (rec.get("Make") or "").strip()
            model = (rec.get("Model") or "").strip()
            camera = " ".join(p for p in (make, model) if p) or None

            def _num(key):
                v = rec.get(key)
                return v if isinstance(v, (int, float)) else None

            conn.execute(
                "INSERT OR REPLACE INTO meta "
                "(file_id, capture_time, camera, width, height, duration, gps_lat, gps_lon) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    fid, capture, camera,
                    _num("ImageWidth"), _num("ImageHeight"), _num("Duration"),
                    _num("GPSLatitude"), _num("GPSLongitude"),
                ),
            )
            done += 1
        conn.commit()
        seen += len(batch)
        if progress:
            progress(seen, len(todo))

    # exiftool works through one batch on one core; several run side by side.
    parallel.for_each(_run_exiftool, parallel.batches(todo, _BATCH), record)
    return done
