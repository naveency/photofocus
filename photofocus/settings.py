"""Camera-settings stage. Read what the camera was set to for every photo
(white balance, picture style, exposure compensation, ISO, ...) so shots taken
with wrong settings can be spotted before anything is corrected.

Also records EXIF orientation, which the `pick` and `report` stages need to turn
RAW previews upright (an extracted preview carries no orientation of its own)."""

from __future__ import annotations

import json
import subprocess
from collections import Counter
from pathlib import Path

from photofocus import parallel

# Printable values, except the ones suffixed '#' (numeric).
_TAGS = [
    "Orientation#", "WhiteBalance", "ColorTemperature#", "WBShiftAB#", "WBShiftGM#",
    "PictureStyle", "ISO#", "ExposureCompensation#", "ExposureProgram",
    "CanonExposureMode", "ExposureTime", "FNumber#", "Flash", "ColorSpace",
    "Quality", "RawJpgQuality",
]
_GROUP_PRIORITY = ("MakerNotes", "EXIF", "Composite")
# Tags where the maker-notes value is the informative one; elsewhere EXIF wins.
_MAKER_FIRST = {"WhiteBalance", "ColorTemperature", "PictureStyle", "Quality", "ColorSpace"}
_BATCH = 100


def _pick(rec: dict, tag: str):
    """Value of `tag` from an `exiftool -G0 -a` record. For white balance and a few
    others the maker-notes value wins because it is the specific one (EXIF
    WhiteBalance only says Auto/Manual, the Canon one says Daylight/Tungsten/...)."""
    order = _GROUP_PRIORITY if tag in _MAKER_FIRST else ("EXIF", "MakerNotes", "Composite")
    for grp in order:
        v = rec.get(f"{grp}:{tag}")
        if v not in (None, ""):
            return v
    for k, v in rec.items():
        if k.endswith(f":{tag}") and v not in (None, ""):
            return v
    return None


def _num(v, cast=float):
    try:
        return cast(v)
    except (TypeError, ValueError):
        return None


def _run_exiftool(paths: list[Path]) -> list[dict]:
    from photofocus import runtime

    args = ["-j", "-q", "-a", "-G0", "-fast"]
    args += [f"-{t}" for t in _TAGS]
    args += [str(p) for p in paths]
    out = runtime.exiftool(args, text=True)
    if not out.stdout.strip():
        return []
    try:
        return json.loads(out.stdout)
    except json.JSONDecodeError:
        return []


def extract(conn, root: Path, progress=None) -> int:
    """Populate `settings` for every photo that doesn't have it yet."""
    rows = conn.execute(
        "SELECT f.id, f.rel_path FROM files f "
        "LEFT JOIN settings s ON s.file_id = f.id "
        "WHERE s.file_id IS NULL AND f.kind IN ('image','raw')"
    ).fetchall()
    if not rows:
        return 0
    id_by_abs = {str((root / r["rel_path"]).resolve()): r["id"] for r in rows}
    todo = [root / r["rel_path"] for r in rows]
    seen: set[int] = set()
    read = 0

    def record(batch, recs):
        nonlocal read
        for rec in recs:
            src = rec.get("SourceFile")
            fid = id_by_abs.get(str(Path(src).resolve())) if src else None
            if fid is None:
                continue
            ab, gm = _num(_pick(rec, "WBShiftAB")), _num(_pick(rec, "WBShiftGM"))
            shift = f"{ab:g},{gm:g}" if (ab or gm) else None
            mode = _pick(rec, "CanonExposureMode") or _pick(rec, "ExposureProgram")
            quality = _pick(rec, "Quality") or _pick(rec, "RawJpgQuality")
            conn.execute(
                "INSERT OR REPLACE INTO settings (file_id, orientation, wb_mode, color_temp, "
                "wb_shift, picture_style, iso, exposure_comp, exposure_mode, shutter, "
                "fnumber, flash, color_space, quality) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (
                    fid, _num(_pick(rec, "Orientation"), int),
                    _str(_pick(rec, "WhiteBalance")),
                    _num(_pick(rec, "ColorTemperature"), int), shift,
                    _str(_pick(rec, "PictureStyle")), _num(_pick(rec, "ISO"), int),
                    _round(_num(_pick(rec, "ExposureCompensation"))), _str(mode),
                    _str(_pick(rec, "ExposureTime")), _num(_pick(rec, "FNumber")),
                    _str(_pick(rec, "Flash")), _str(_pick(rec, "ColorSpace")),
                    _str(quality),
                ),
            )
            seen.add(fid)
        conn.commit()
        read += len(batch)
        if progress:
            progress(read, len(todo))

    # exiftool works through one batch on one core; several run side by side.
    parallel.for_each(_run_exiftool, parallel.batches(todo, _BATCH), record)

    # Files exiftool said nothing about still get a row, so they aren't retried.
    for r in rows:
        if r["id"] not in seen:
            conn.execute("INSERT OR IGNORE INTO settings (file_id) VALUES (?)", (r["id"],))
    conn.commit()
    return len(rows)


def _round(v, places: int = 2):
    return None if v is None else round(v, places)


def _str(v) -> str | None:
    return None if v is None else str(v).strip() or None


def is_auto_wb(wb_mode: str | None) -> bool:
    """True when the camera chose the white balance itself (or we can't tell)."""
    return wb_mode is None or wb_mode.strip().lower().startswith("auto")


# (column, label) pairs summarised in the report, in display order.
_COLUMNS = [
    ("wb_mode", "White balance"), ("picture_style", "Picture style"),
    ("exposure_comp", "Exposure compensation"), ("exposure_mode", "Exposure mode"),
    ("iso", "ISO"), ("quality", "Quality"), ("color_space", "Colour space"),
    ("flash", "Flash"), ("wb_shift", "WB shift (AB,GM)"),
]


def summarize(conn) -> dict:
    """Value counts per setting, plus a list of photos with unusual settings."""
    rows = conn.execute(
        "SELECT f.rel_path, f.kind, m.camera, m.width, m.height, m.capture_time, s.* "
        "FROM settings s JOIN files f ON f.id = s.file_id "
        "LEFT JOIN meta m ON m.file_id = f.id ORDER BY m.capture_time, f.rel_path"
    ).fetchall()

    counts = []
    for col, label in _COLUMNS:
        # Round at display time too: rows indexed by an older version hold raw floats.
        c = Counter(round(r[col], 2) if isinstance(r[col], float) else r[col]
                    for r in rows if r[col] is not None)
        if c:
            counts.append({"setting": label,
                           "values": [{"value": str(v), "count": n} for v, n in c.most_common()]})

    # Largest pixel count per camera, to spot JPEGs saved at a reduced size.
    max_px: dict = {}
    for r in rows:
        px = (r["width"] or 0) * (r["height"] or 0)
        max_px[r["camera"]] = max(max_px.get(r["camera"], 0), px)

    flags: dict[str, list[str]] = {}

    def flag(name: str, rel: str):
        flags.setdefault(name, []).append(rel)

    for r in rows:
        rel = r["rel_path"]
        if not is_auto_wb(r["wb_mode"]):
            temp = f" {r['color_temp']}K" if r["color_temp"] else ""
            flag(f"White balance not on auto: {r['wb_mode']}{temp}", rel)
        if r["wb_shift"]:
            flag(f"White balance shift applied ({r['wb_shift']})", rel)
        if r["picture_style"] and "mono" in r["picture_style"].lower():
            flag("Monochrome picture style (JPEGs are black and white; RAW keeps colour)", rel)
        if r["exposure_comp"]:
            flag(f"Exposure compensation {r['exposure_comp']:+.2g} EV", rel)
        if r["iso"] and r["iso"] >= 6400:
            flag("Very high ISO (6400 or more; expect noise)", rel)
        if r["color_space"] and "srgb" not in r["color_space"].lower() \
                and r["color_space"].lower() != "uncalibrated":
            flag(f"Colour space {r['color_space']}", rel)
        px = (r["width"] or 0) * (r["height"] or 0)
        if r["kind"] == "image" and px and max_px.get(r["camera"]) and px < 0.6 * max_px[r["camera"]]:
            flag("JPEG saved at reduced size", rel)

    return {
        "photos": len(rows),
        "counts": counts,
        "flags": [{"issue": k, "count": len(v), "first": v[0], "last": v[-1]}
                  for k, v in sorted(flags.items(), key=lambda kv: -len(kv[1]))],
    }


def print_summary(data: dict) -> None:
    print(f"Camera settings across {data['photos']} photos\n")
    for c in data["counts"]:
        vals = ", ".join(f"{v['value']} ({v['count']})" for v in c["values"][:8])
        print(f"  {c['setting']}: {vals}")
    print()
    if not data["flags"]:
        print("Nothing unusual found.")
        return
    print("Unusual settings:")
    for f in data["flags"]:
        span = f["first"] if f["count"] == 1 else f"{f['first']} .. {f['last']}"
        print(f"  {f['count']:>4} x {f['issue']}\n         {span}")
