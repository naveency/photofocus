"""Local API for the desktop app.

    python -m photofocus.server

Listens on 127.0.0.1 only, on a free port it prints as `PORT=<n>` on its first
line of output. Every request must carry the token from PHOTOFOCUS_TOKEN (header
`X-Token`, or `t=` in the query for images and video), and can only touch
folders that are open in the app. Nothing here talks to the network, and nothing
about a folder is kept outside that folder.
"""

from __future__ import annotations

import io
import json
import mimetypes
import os
import secrets
import sys
import threading
import traceback
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from photofocus import ACRONYM, __version__, parallel, runtime

TOKEN = os.environ.get("PHOTOFOCUS_TOKEN") or secrets.token_urlsafe(24)
# Pictures rendered at once for the Edit grid and the editor: CPU heavy, so as
# many as this computer has cores to spare for (parallel.workers), up to 6.
_render_slots = threading.Semaphore(max(2, parallel.workers(limit=6)))
_library_lock = threading.Lock()


class ApiError(Exception):
    def __init__(self, status: int, message: str):
        super().__init__(message)
        self.status = status


# --- the folders open in this session ------------------------------------------
#
# Held in memory only, on purpose: once the app is closed it remembers nothing
# about any folder. Everything known about a folder (index, picks, adjustments,
# undo history) lives inside that folder, in .photofocus, and is read from
# there when the folder is opened again.

_open_folders: list[str] = []


def library() -> list[str]:
    return list(_open_folders)


def _save_library(folders: list[str]) -> None:
    _open_folders[:] = folders


def _forget_saved_list() -> None:
    """Earlier versions kept the folder list on disk. Remove that file."""
    try:
        (runtime.home() / "library.json").unlink(missing_ok=True)
    except OSError:
        pass


def _same(a: str, b: str) -> bool:
    return os.path.normcase(os.path.normpath(a)) == os.path.normcase(os.path.normpath(b))


def _root(value) -> Path:
    """The folder a request names, which must be one from the library."""
    if not value:
        raise ApiError(400, "no folder given")
    match = next((p for p in library() if _same(p, str(value))), None)
    if match is None:
        raise ApiError(403, "that folder is not open in the app")
    root = Path(match)
    if not root.is_dir():
        raise ApiError(404, f"folder not found: {root}")
    return root


def _indexed(root: Path) -> bool:
    from photofocus import db
    return db.db_path(root).is_file()


def _connect(root: Path):
    from photofocus import db
    if not _indexed(root):
        raise ApiError(409, "this folder has not been scanned yet")
    return db.connect(root)


def _folder_card(path: str) -> dict:
    root = Path(path)
    card = {"path": path, "name": root.name or path, "exists": root.is_dir(),
            "indexed": False, "files": 0, "to_move": 0}
    if card["exists"] and _indexed(root):
        from photofocus import db
        try:
            conn = db.connect(root)
            card["indexed"] = True
            card["files"] = conn.execute("SELECT COUNT(*) FROM files").fetchone()[0]
            card["to_move"] = conn.execute(
                "SELECT COUNT(DISTINCT file_id) FROM group_members WHERE role='move'").fetchone()[0]
            conn.close()
        except Exception:  # noqa: BLE001
            pass
    return card


# --- handlers -----------------------------------------------------------------

def api_status(q, body):
    from photofocus import jobs
    job = jobs.running()
    return {"version": __version__, "acronym": [list(a) for a in ACRONYM],
            "job": job.view() if job else None}


def api_library(q, body):
    return {"folders": [_folder_card(p) for p in library()]}


def api_library_add(q, body):
    path = str(Path(str(body.get("path") or "")).resolve())
    if not Path(path).is_dir():
        raise ApiError(400, f"not a folder: {path}")
    with _library_lock:
        folders = library()
        if not any(_same(p, path) for p in folders):
            folders.append(path)
            _save_library(folders)
    return api_library(q, body)


def api_library_remove(q, body):
    """Close a folder. Nothing in the folder is touched; its index stays in it."""
    path = str(body.get("path") or "")
    with _library_lock:
        _save_library([p for p in library() if not _same(p, path)])
    return api_library(q, body)


def api_import_plan(q, body):
    """What importing a card into an open folder would copy. The card itself
    is only read, and need not be a folder open in the app."""
    from photofocus import importer

    root = _root(q.get("root"))
    try:
        return importer.plan(Path(str(q.get("source") or "")), root)
    except ValueError as e:
        raise ApiError(400, str(e)) from e


def api_aside(q, body):
    """The files set aside in _dupes."""
    from photofocus import aside

    root = _root(q.get("root"))
    conn = _connect(root)
    try:
        return {"files": aside.listing(conn, root)}
    finally:
        conn.close()


# What the Details panel shows first, in this order: a label and the tags that
# may carry it (the first one present is used).
_INFO_MAIN = [
    ("Taken", ["EXIF:DateTimeOriginal", "QuickTime:CreateDate", "EXIF:CreateDate"]),
    ("Camera", ["EXIF:Model", "QuickTime:Model", "MakerNotes:CanonModelID"]),
    ("Lens", ["Composite:LensID", "EXIF:LensModel", "MakerNotes:LensModel", "MakerNotes:LensType"]),
    ("Focal length", ["EXIF:FocalLength"]),
    ("Shutter", ["EXIF:ExposureTime", "Composite:ShutterSpeed"]),
    ("Aperture", ["EXIF:FNumber", "Composite:Aperture"]),
    ("ISO", ["EXIF:ISO", "Composite:ISO"]),
    ("Exposure compensation", ["EXIF:ExposureCompensation"]),
    ("Exposure mode", ["EXIF:ExposureProgram", "MakerNotes:EasyMode"]),
    ("Metering", ["EXIF:MeteringMode"]),
    ("White balance", ["MakerNotes:WhiteBalance", "EXIF:WhiteBalance"]),
    ("Colour temperature", ["MakerNotes:ColorTemperature"]),
    ("Picture style", ["MakerNotes:PictureStyle"]),
    ("Flash", ["EXIF:Flash"]),
    ("Focus mode", ["MakerNotes:FocusMode"]),
    ("Drive mode", ["MakerNotes:ContinuousDrive"]),
    ("Size", ["Composite:ImageSize"]),
    ("Megapixels", ["Composite:Megapixels"]),
    ("Duration", ["QuickTime:Duration", "Composite:Duration"]),
    ("Frame rate", ["QuickTime:VideoFrameRate"]),
    ("Colour space", ["EXIF:ColorSpace"]),
    ("Orientation", ["EXIF:Orientation"]),
    ("Location", ["Composite:GPSPosition"]),
    ("Altitude", ["Composite:GPSAltitude"]),
    ("Taken by", ["EXIF:Artist", "EXIF:OwnerName", "MakerNotes:OwnerName"]),
    ("Copyright", ["EXIF:Copyright"]),
    ("Camera serial number", ["EXIF:SerialNumber", "MakerNotes:SerialNumber"]),
    ("File type", ["File:FileType"]),
    ("File size", ["File:FileSize"]),
    ("File changed", ["File:FileModifyDate"]),
]
_INFO_GROUPS = {"EXIF": "Camera settings (EXIF)", "MakerNotes": "Camera maker's notes",
                "Composite": "Worked out from the others", "File": "File", "QuickTime": "Video (QuickTime)",
                "XMP": "XMP", "IPTC": "IPTC", "ICC_Profile": "Colour profile", "JFIF": "JFIF", "MPF": "MPF"}


def api_info(q, body):
    """Everything the file says about itself, read from the file when asked:
    the main facts first, then every tag by group. `id` is a file in the index,
    `move` a file in _dupes."""
    import re

    root = _root(q.get("root"))
    conn = _connect(root)
    try:
        if q.get("move"):
            row = conn.execute("SELECT from_path, to_path FROM moves WHERE id=?", (int(q["move"]),)).fetchone()
            if row is None:
                raise ApiError(404, "that file is not in _dupes any more")
            rel, path = row["from_path"], root / row["to_path"]
        else:
            row = conn.execute("SELECT rel_path FROM files WHERE id=?", (int(q.get("id") or 0),)).fetchone()
            if row is None:
                raise ApiError(404, "that file is not in the index")
            rel, path = row["rel_path"], root / row["rel_path"]
            if not path.is_file():   # moved aside since the scan
                moved = conn.execute("SELECT to_path FROM moves WHERE from_path=? ORDER BY id DESC",
                                     (rel,)).fetchone()
                if moved is not None:
                    path = root / moved["to_path"]
    finally:
        conn.close()
    if not path.is_file():
        raise ApiError(404, "the file is not where it was; scan the folder again")
    res = runtime.exiftool(["-j", "-G", "-a", "-u", str(path)], text=True, timeout=60)
    try:
        tags = json.loads(res.stdout)[0]
    except (ValueError, IndexError):
        raise ApiError(500, "the file's details could not be read")

    def shown(value) -> str | None:
        text = ", ".join(str(v) for v in value) if isinstance(value, list) else str(value)
        text = text.strip()
        if not text or text.startswith("(Binary data") or len(text) > 600:
            return None
        return text

    words = lambda name: re.sub(r"(?<=[a-z0-9])(?=[A-Z])|(?<=[A-Z])(?=[A-Z][a-z])", " ", name)
    # A CR3 is built like a video file and carries a "duration" of its own.
    video = str(tags.get("File:MIMEType", "")).startswith("video/")
    dated = re.compile(r"^(\d{4}):(\d{2}):(\d{2}) ")   # 2026:11:27 15:00 -> 2026-11-27 15:00
    main = []
    for label, names in _INFO_MAIN:
        if label in ("Duration", "Frame rate") and not video:
            continue
        for n in names:
            v = shown(tags[n]) if n in tags else None
            if v:
                main.append([label, dated.sub(r"\1-\2-\3 ", v)])
                break
    groups: dict[str, list] = {}
    for key, value in tags.items():
        group, _, name = key.partition(":")
        if not name or group == "ExifTool" or name in ("Directory", "FileName", "FilePermissions"):
            continue
        v = shown(value)
        if v is not None:
            groups.setdefault(group, []).append([words(name), v])
    order = list(_INFO_GROUPS)
    return {
        "name": rel, "where": path.relative_to(root).as_posix(), "main": main,
        "groups": [{"name": _INFO_GROUPS.get(g, g), "tags": groups[g]}
                   for g in sorted(groups, key=lambda g: (order.index(g) if g in order else len(order), g))],
    }


# --- upload destinations (the app's own; see destinations.py) ---------------------

def api_destinations(q, body):
    """The destinations, and for an open folder how much of it each has had."""
    from photofocus import db, destinations, gphotos, upload

    out = {"kinds": destinations.schema(), "destinations": destinations.listing(), "flat": False}
    for d in out["destinations"]:
        d["signin"] = gphotos.status(d["id"]) if d["kind"] == "gphotos" else None
    if q.get("root"):
        root = _root(q.get("root"))
        if _indexed(root):
            conn = _connect(root)
            try:
                # This folder's choice: a folder destination gets no subfolders.
                out["flat"] = db.get_option(conn, "upload_flat") == "1"
                for d in out["destinations"]:
                    d["progress"] = {}
                    for what in upload.WHAT:
                        p = upload.plan(conn, root, d["id"], what, out["flat"] and d["kind"] == "folder")
                        d["progress"][what] = {k: p[k] for k in ("total", "pending", "bytes", "pending_bytes",
                                                                 "last", "renamed")}
            finally:
                conn.close()
    return out


def api_destination_save(q, body):
    from photofocus import destinations

    try:
        destinations.save(body)
    except ValueError as e:
        raise ApiError(400, str(e)) from e
    return api_destinations(q, body)


def api_destination_remove(q, body):
    from photofocus import destinations

    destinations.remove(str(body.get("id") or ""))
    return api_destinations(q, body)


def api_destination_test(q, body):
    """Try the destination with what is stored for it. Returns {"ok", "message"}."""
    from photofocus import upload

    try:
        upload.test(str(body.get("id") or ""))
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "message": str(e)}
    return {"ok": True, "message": "The destination can be reached."}


def api_destination_connect(q, body):
    """Start a Google sign-in for a destination. Returns the address to open."""
    from photofocus import destinations, gphotos

    dest = destinations.get(str(body.get("id") or ""))
    if dest is None or dest["kind"] != "gphotos":
        raise ApiError(404, "no such Google Photos destination")
    url = gphotos.begin(dest["id"], dest["settings"]["client_id"], dest["secrets"].get("client_secret", ""),
                        lambda token: destinations.set_secret(dest["id"], "refresh_token", token))
    return {"url": url}


def _raw_choice(conn) -> dict:
    """How this folder's RAW files are turned into pictures, and whether the
    RawTherapee converter is there to be chosen."""
    from photofocus import fix, rawengine

    st = rawengine.state()
    source = fix.chosen_source(conn)
    # Chosen but no longer there (removed since): the camera's JPEG is what is used.
    return {"source": "camera" if source in ("engine", "auto") and not st["engine"] else source, **st}


def api_source(q, body):
    """Give photos a RAW source of their own ("camera" or "engine"), or the
    folder's again (anything else)."""
    from photofocus import fix

    root = _root(body.get("root"))
    ids = [int(i) for i in body.get("file_ids") or []]
    source = str(body.get("source") or "")
    conn = _connect(root)
    try:
        fix.set_source(conn, ids, source if source in fix.OWN_SOURCES else None)
        fix.forget(root)
        return {"source": source if source in fix.OWN_SOURCES else None}
    finally:
        conn.close()


def api_raw(q, body):
    """How one kept RAW becomes a picture right now, with the adjustment being
    tried in the editor: from the camera's JPEG or from the sensor data, and why."""
    from photofocus import adjust, fix

    root = _root(q.get("root"))
    conn = _connect(root)
    try:
        adj = adjust.normalise(json.loads(q["adj"])) if q.get("adj") else None
        with _render_slots:
            found = fix.raw_now(conn, root, int(q.get("id") or 0), adj)
    finally:
        conn.close()
    if found is None:
        raise ApiError(404, "not a kept RAW photo")
    return found


def api_engine_remove(q, body):
    """Delete the RawTherapee the app downloaded (never one the user installed)."""
    from photofocus import jobs, rawengine

    if jobs.running() is not None:
        raise ApiError(409, "busy: wait for the current job to finish")
    try:
        rawengine.remove()
    except RuntimeError as e:
        raise ApiError(409, str(e)) from e
    return rawengine.state()


def api_option(q, body):
    """Set a choice for this folder: the RAW source, or how uploads are laid
    out. (The same-scene choices are a job: faces may need reading.)"""
    from photofocus import db, fix, scenes

    root = _root(body.get("root"))
    key, value = str(body.get("key")), str(body.get("value"))
    allowed = {"raw_source": fix.RAW_SOURCES, "upload_flat": ("0", "1")}
    if value not in allowed.get(key, ()):
        raise ApiError(400, "unknown option")
    conn = _connect(root)
    try:
        db.set_option(conn, key, value)
        fix.forget(root)
        return {"raw": _raw_choice(conn), "scene": scenes.chosen(conn)}
    finally:
        conn.close()


def api_summary(q, body):
    from photofocus import apply, clean, db, fix, organise, report, reset, review, scenes

    root = _root(q.get("root"))
    use = {k: {"bytes": v["bytes"], "files": v["files"], "path": str(v["path"])}
           for k, v in clean.usage(root).items()}
    if not _indexed(root):
        return {"indexed": False, "usage": use, "root": str(root)}
    conn = _connect(root)
    try:
        data = report.collect(conn)
        review.adopt(conn, data["groups"], report._group_kind)
        seen = review.of_groups(conn, data["groups"], report._group_kind)
        kept = {c["id"] for c in fix._candidates(conn)}
        seen["photos"] = len(kept)
        seen["photos_done"] = len(kept & review.marks(conn, review.EDIT))
        todo = apply.plan(conn, root)
        last = conn.execute("SELECT MAX(applied_at) FROM moves").fetchone()[0]
        undoable = conn.execute("SELECT COUNT(*) FROM moves WHERE applied_at=?",
                                (last,)).fetchone()[0] if last else 0
        return {
            "indexed": True, "root": str(root), "summary": data["summary"],
            "settings": data["settings"], "usage": use,
            # by_hand of them go to _rejected, the rest to _dupes
            "to_move": {"files": len(todo), "bytes": sum(m["size"] for m in todo),
                        "by_hand": sum(1 for m in todo if m["by_hand"])},
            "undoable": undoable,
            "moved_aside": conn.execute("SELECT COUNT(*) FROM moves").fetchone()[0],
            "fixed": conn.execute("SELECT COUNT(*) FROM fixes").fetchone()[0],
            "organise_undoable": organise.undoable(conn),
            "first_date": organise.first_date(conn),   # for the examples in the Organise step
            # Picks still to act on: one whose photo is already in _dupes is finished.
            "picks_by_hand": conn.execute(
                "SELECT COUNT(*) FROM decisions d JOIN files f ON f.id = d.file_id "
                "WHERE f.rel_path NOT IN (SELECT from_path FROM moves)").fetchone()[0],
            "adjusted": conn.execute("SELECT COUNT(*) FROM adjust").fetchone()[0],
            "raw": _raw_choice(conn),
            "to_write": fix.pending(conn, root),
            "reset": reset.plan(conn, root),
            # how loosely same-scene shots are grouped, and what is kept of each group
            "scene": scenes.chosen(conn), "scene_pick": scenes.chosen_pick(conn),
            "fixed_changed": conn.execute(
                "SELECT COUNT(*) FROM fixes WHERE note NOT LIKE '%used as it is' "
                "AND note NOT LIKE '%copied unchanged' AND note NOT LIKE '%colour left as shot'"
            ).fetchone()[0],
            # what has been checked so far (groups on Review, photos on Edit), and
            # where the user was when the folder was last open
            "review": seen, "place": review.place(conn),
            "last_import": json.loads(db.get_option(conn, "last_import") or "null"),
        }
    finally:
        conn.close()


def api_why(q, body):
    """Everything decided about one photo, in sentences, each with what its
    button does (explain.for_file). Works out the colour and RAW source the
    way the editor does, so the first photo of a scene can take a moment."""
    from photofocus import explain

    root = _root(q.get("root"))
    conn = _connect(root)
    try:
        with _render_slots:
            return explain.for_file(conn, root, int(q.get("id") or 0), live=q.get("live") != "0")
    finally:
        conn.close()


def api_explain(q, body):
    """What the scan, or auto adjust, did to the folder: lines that each name
    the photos they are about."""
    from photofocus import explain

    root = _root(q.get("root"))
    conn = _connect(root)
    try:
        if q.get("what") == "auto":
            return {"lines": explain.auto_summary(conn, root)}
        return {"lines": explain.scan_summary(conn)}
    finally:
        conn.close()


def api_groups(q, body):
    from photofocus import explain, report, review

    root = _root(q.get("root"))
    conn = _connect(root)
    try:
        data = report.collect(conn)
        review.of_groups(conn, data["groups"], report._group_kind)
        by_hand = {r["file_id"] for r in conn.execute("SELECT file_id FROM decisions")}
        moved = {r["from_path"] for r in conn.execute("SELECT from_path FROM moves")}
        order = {"keeper": 0, "keep_both": 0, "undecided": 1, "move": 2}
        for g in data["groups"]:
            g["category"] = report._group_kind(g)
            for m in g["members"]:
                m["by_hand"] = m["file_id"] in by_hand
                m["moved"] = m["rel_path"] in moved
                m["why"] = explain.short(conn, m["file_id"])   # shown on hovering over it
            g["members"].sort(key=lambda m: (m["file_kind"] == "video", m["capture_time"] or "",
                                             m["rel_path"]))
            g["sort"] = min(order.get(m["role"], 3) for m in g["members"])
        return {"groups": data["groups"]}
    finally:
        conn.close()


def api_role(q, body):
    """Keep or set aside files by hand."""
    from photofocus import overrides

    root = _root(body.get("root"))
    ids = [int(i) for i in body.get("file_ids") or []]
    conn = _connect(root)
    try:
        overrides.set_roles(conn, ids, str(body.get("role")))
    except ValueError as e:
        raise ApiError(400, str(e)) from e
    finally:
        conn.close()
    return {"ok": True}


def api_seen(q, body):
    """Mark photos as reviewed, or as not: `what` is "edit", or "pick:" and the
    category of the group they were checked in. Answers with the folder's counts."""
    from photofocus import fix, report, review

    root = _root(body.get("root"))
    ids = [int(i) for i in body.get("file_ids") or []]
    conn = _connect(root)
    try:
        review.mark(conn, ids, str(body.get("what")), on=body.get("on") is not False)
        seen = review.of_groups(conn, report.collect(conn)["groups"], report._group_kind)
        kept = {c["id"] for c in fix._candidates(conn)}
        seen["photos"] = len(kept)
        seen["photos_done"] = len(kept & review.marks(conn, review.EDIT))
        return {"review": seen}
    except ValueError as e:
        raise ApiError(400, str(e)) from e
    finally:
        conn.close()


def api_place(q, body):
    """Keep where the user is in this folder, for "Continue where you left off"."""
    from photofocus import review

    root = _root(body.get("root"))
    if not _indexed(root):
        return {"place": None}
    conn = _connect(root)
    try:
        return {"place": review.set_place(conn, body.get("place"))}
    except ValueError as e:
        raise ApiError(400, str(e)) from e
    finally:
        conn.close()


def api_photos(q, body):
    """Every photo being kept, in scene order: what `fix` will write."""
    from photofocus import adjust, auto, fix, looks, review

    root = _root(q.get("root"))
    conn = _connect(root)
    try:
        adjs = adjust.load(conn)
        by_auto = auto.applied(conn)
        by_look = looks.labels(conn, adjs)
        look_only = looks.only(conn, adjs)
        own = fix.own_sources(conn)
        seen = review.marks(conn, review.EDIT)
        fixed = {r["file_id"]: r for r in conn.execute(
            "SELECT file_id, out_path, note, adj FROM fixes")}
        out = []
        for n, scene in enumerate(fix._scenes(fix._candidates(conn))):
            for it in scene:
                adj = adjs.get(it["id"])
                row = fixed.get(it["id"])
                # The part before "|" is the hand adjustment the copy was written
                # with; the rest says how a RAW was converted (see fix._sig).
                stale = row is not None and (
                    (row["adj"] or "").partition("|")[0] != adjust.sig(adj or adjust.DEFAULT))
                out.append({
                    "file_id": it["id"], "rel_path": it["rel_path"], "kind": it["kind"],
                    "capture_time": it["capture_time"], "camera": it["camera"],
                    "wb_mode": it["wb_mode"], "scene": n, "adj": adj,
                    "auto": it["id"] in by_auto,   # still exactly what auto adjust set
                    "look": by_look.get(it["id"]),   # the look it has, by name, or "synced"
                    "look_only": it["id"] in look_only,   # nothing on it but a look: auto adjust still adjusts it
                    "source": own.get(it["id"]),   # a RAW source of its own, or null for the folder's
                    "fixed": row["out_path"] if row is not None else None,
                    "fixed_note": row["note"] if row is not None else None,
                    "fixed_stale": stale,
                    "seen": it["id"] in seen,   # looked at in the editor (review.py)
                })
        return {"photos": out, "defaults": adjust.DEFAULT, "ranges": adjust.RANGES,
                "auto_undoable": len(by_auto), "look_undo": looks.undo_view(conn),
                "level_undoable": auto.level_undoable(conn)}
    finally:
        conn.close()


def api_all(q, body):
    """Every photo and video of the folder with what has become of it: kept or
    marked to set aside, already in _dupes, flagged for a second look, and how
    its copy in _fixed was written."""
    from photofocus import aside, review

    root = _root(q.get("root"))
    conn = _connect(root)
    try:
        seen = review.marks(conn, review.EDIT)
        marked = {r[0] for r in conn.execute("SELECT file_id FROM group_members WHERE role='move'")}
        grouped = {r[0] for r in conn.execute(
            "SELECT gm.file_id FROM group_members gm JOIN groups g ON g.id=gm.group_id "
            "WHERE g.kind NOT IN ('cull', 'scene')")}
        look = {r[0]: r[1] for r in conn.execute(
            "SELECT gm.file_id, g.reason FROM group_members gm JOIN groups g ON g.id=gm.group_id "
            "WHERE g.kind = 'cull'")}
        in_scene = {r[0] for r in conn.execute(
            "SELECT gm.file_id FROM group_members gm JOIN groups g ON g.id=gm.group_id WHERE g.kind='scene'")}
        by_hand = {r[0] for r in conn.execute("SELECT file_id FROM decisions")}
        adjusted = {r[0] for r in conn.execute("SELECT file_id FROM adjust")}
        fixed = {r["file_id"]: r["note"] or "" for r in conn.execute("SELECT file_id, note FROM fixes")}
        plain = ("used as it is", "copied unchanged", "colour left as shot")
        out = []
        for r in conn.execute(
                "SELECT f.id, f.rel_path, f.kind, f.size, m.capture_time, m.camera, s.iso "
                "FROM files f LEFT JOIN meta m ON m.file_id=f.id LEFT JOIN settings s ON s.file_id=f.id "
                "ORDER BY m.capture_time IS NULL, m.capture_time, f.rel_path"):
            note = fixed.get(r["id"])
            out.append({
                "file_id": r["id"], "rel_path": r["rel_path"], "kind": r["kind"], "size": r["size"] or 0,
                "capture_time": r["capture_time"], "camera": r["camera"], "iso": r["iso"],
                "where": "marked" if r["id"] in marked else "kept",
                "grouped": r["id"] in grouped, "look": look.get(r["id"]),
                "by_hand": r["id"] in by_hand, "adjusted": r["id"] in adjusted,
                "scene": r["id"] in in_scene, "seen": r["id"] in seen,
                "copy": None if note is None else ("as_shot" if note.endswith(plain) else "corrected"),
            })
        for a in aside.listing(conn, root):
            out.append({"move_id": a["id"], "rel_path": a["from"], "kind": a["kind"], "size": a["size"],
                        "capture_time": None, "camera": None, "iso": None,
                        "where": a["folder"],   # "dupes" or "rejected"
                        "grouped": True, "look": None, "by_hand": False, "adjusted": False,
                        "copy": None, "blocked": a["blocked"], "why": a["why"]})
        return {"photos": out}
    finally:
        conn.close()


def api_adjust(q, body):
    """Store the editor's adjustment for the given photos. `auto` in the
    answer: whether the (first) photo is still as auto adjust set it, which it
    is when only its frame was changed (turned, mirrored, cropped)."""
    from photofocus import adjust, auto, review

    root = _root(body.get("root"))
    ids = [int(i) for i in body.get("file_ids") or []]
    conn = _connect(root)
    try:
        was = adjust.load(conn)
        saved = adjust.save(conn, ids, body.get("adj"), keep_angle=bool(body.get("keep_angle")))
        # The editor saves a photo when it is changed and when it is left: either
        # way it has been looked at.
        review.mark(conn, ids, review.EDIT)
        if not body.get("keep_angle"):
            for fid in ids:
                auto.framed(conn, fid, was.get(fid), saved)
        return {"adj": saved, "auto": bool(ids) and ids[0] in auto.applied(conn)}
    finally:
        conn.close()


def api_frame(q, body):
    """Turn the given kept photos a quarter turn left or right, or mirror them
    (`how`: "left", "right" or "flip"), each on top of what it has."""
    from photofocus import auto

    root = _root(body.get("root"))
    _idle()
    conn = _connect(root)
    try:
        return auto.reframe(conn, [int(i) for i in body.get("file_ids") or []], str(body.get("how") or ""))
    except ValueError as e:
        raise ApiError(400, str(e)) from e
    finally:
        conn.close()


def api_looks(q, body):
    """The folder's looks. With a photo: which of that photo's settings the
    user set themselves (what saving a look starts with)."""
    from photofocus import looks

    conn = _connect(_root(q.get("root")))
    try:
        out = {"looks": looks.listing(conn), "keys": list(looks.KEYS)}
        if q.get("id"):
            out["mine"] = looks.by_hand(conn, int(q.get("id")))
        return out
    finally:
        conn.close()


def _with_looks(body, work):
    """Run `work(conn)` on the folder's list of looks; answer with the list."""
    from photofocus import looks

    conn = _connect(_root(body.get("root")))
    try:
        return (work(conn) or {}) | {"looks": looks.listing(conn)}
    except ValueError as e:
        raise ApiError(400, str(e)) from e
    finally:
        conn.close()


def api_look_save(q, body):
    from photofocus import looks
    return _with_looks(body, lambda conn: {"look": looks.save(conn, body.get("name"), body.get("values"))})


def api_look_remove(q, body):
    from photofocus import looks
    return _with_looks(body, lambda conn: looks.remove(conn, str(body.get("id") or "")))


def api_look_export(q, body):
    """Write the folder's looks to the file at `path`, for another folder to import."""
    from photofocus import looks
    return _with_looks(body, lambda conn: looks.export(conn, str(body.get("path") or "")))


def api_look_import(q, body):
    """Add the looks of the exported file at `path` to this folder's."""
    from photofocus import looks
    return _with_looks(body, lambda conn: looks.bring_in(conn, str(body.get("path") or "")))


def _idle():
    from photofocus import jobs
    if jobs.running() is not None:
        raise ApiError(409, "busy: wait for the current job to finish")


def api_look_apply(q, body):
    """Give a look (`look`: its id), or some settings of one photo (`source`:
    its file id, `keys`: which settings), to the photos in `file_ids`, or to
    every kept photo when `all` is set."""
    from photofocus import adjust, explain, fix, looks

    root = _root(body.get("root"))
    _idle()
    conn = _connect(root)
    try:
        ids = ([it["id"] for it in fix._candidates(conn)] if body.get("all")
               else [int(i) for i in body.get("file_ids") or []])
        if body.get("look"):
            look = looks.get(conn, str(body.get("look")))
            if look is None:
                raise ApiError(404, "that look is no longer there")
            done = looks.apply(conn, ids, look["values"], f'the look "{look["name"]}"', "look", name=look["name"])
        else:
            source = int(body.get("source") or 0)
            row = conn.execute("SELECT rel_path FROM files WHERE id=?", (source,)).fetchone()
            if row is None:
                raise ApiError(404, "no such photo")
            mine = adjust.normalise(adjust.load(conn).get(source))
            values = {k: mine[k] for k in body.get("keys") or [] if k in looks.KEYS}
            name = explain.name(row["rel_path"])
            done = looks.apply(conn, [i for i in ids if i != source], values, f"the settings copied from {name}",
                               "sync", source=name)
        return done | {"look_undo": looks.undo_view(conn)}
    except ValueError as e:
        raise ApiError(400, str(e)) from e
    finally:
        conn.close()


def api_look_undo(q, body):
    from photofocus import looks

    root = _root(body.get("root"))
    _idle()
    conn = _connect(root)
    try:
        return looks.undo(conn) | {"look_undo": looks.undo_view(conn)}
    finally:
        conn.close()


def api_level(q, body):
    """A suggested leveling angle for one kept photo, or null when the picture
    has nothing clear enough to level by. Nothing is stored: the app puts the
    angle into the photo's adjustment if the user accepts it."""
    from photofocus import auto

    root = _root(q.get("root"))
    conn = _connect(root)
    try:
        with _render_slots:
            angle, basis = auto.angle_why(conn, root, int(q.get("id") or 0))
            return {"angle": angle, "basis": basis}
    finally:
        conn.close()


def api_auto(q, body):
    """Auto adjust for one kept photo: the exposure, contrast, highlights, shadows, faces and leveling
    angle worked out from the picture. Nothing is stored: the editor puts them
    on its sliders, where they can be changed or undone."""
    from photofocus import auto

    root = _root(q.get("root"))
    conn = _connect(root)
    try:
        with _render_slots:
            found = auto.suggest(conn, root, int(q.get("id") or 0))
    finally:
        conn.close()
    if found is None:
        raise ApiError(404, "the photo could not be read")
    return found


def api_organise_plan(q, body):
    """What organising this folder would do, without doing it."""
    from photofocus import organise

    root = _root(q.get("root"))
    conn = _connect(root)
    try:
        todo = organise.plan(conn, root, q.get("layout") or organise.DEFAULT_LAYOUT,
                             q.get("rename") == "1", q.get("prefix") or "")
    except ValueError as e:
        raise ApiError(400, str(e)) from e
    finally:
        conn.close()
    moves = todo.pop("moves")
    folder = lambda path: path.rsplit("/", 1)[0] if "/" in path else ""   # noqa: E731
    return {**todo, "files": len(moves),
            "folders": len({folder(m["to"]) for m in moves}),
            # how many change folder, and how many change name
            "moving": sum(1 for m in moves if folder(m["to"]) != folder(m["from"])),
            "renaming": sum(1 for m in moves if m["to"].rsplit("/", 1)[-1] != m["from"].rsplit("/", 1)[-1]),
            "examples": moves[:6]}


def api_across(q, body):
    """Files that exist in more than one of the scanned folders."""
    from photofocus import library as lib

    roots = [Path(p) for p in library() if Path(p).is_dir()]
    return {"pairs": lib.pairs(roots), "scanned": sum(1 for r in roots if _indexed(r)),
            "folders": len(roots)}


def api_across_resolve(q, body):
    from photofocus import fix, jobs
    from photofocus import library as lib

    keep, aside = _root(body.get("keep")), _root(body.get("aside"))
    if jobs.running() is not None:
        raise ApiError(409, "busy: wait for the current job to finish")
    try:
        marked = lib.resolve(keep, aside)
    except ValueError as e:
        raise ApiError(400, str(e)) from e
    fix.forget(aside)
    return {"marked": marked}


def api_job_start(q, body):
    from photofocus import jobs

    root = _root(body.get("root"))
    action = str(body.get("action"))
    if action not in ("scan", "import", "reset") and not _indexed(root):
        raise ApiError(409, "this folder has not been scanned yet")
    try:
        return jobs.start(root, action, body.get("options") or {}).view()
    except ValueError as e:
        raise ApiError(400, str(e)) from e
    except RuntimeError as e:
        raise ApiError(409, str(e)) from e


def api_job(q, body):
    from photofocus import jobs
    job = jobs.get(q.get("id") or "")
    if job is None:
        raise ApiError(404, "no such job")
    return job.view()


def api_job_cancel(q, body):
    from photofocus import jobs
    job = jobs.get(str(body.get("id") or ""))
    if job is None:
        raise ApiError(404, "no such job")
    job.cancel()
    return job.view()


GET = {"/api/looks": api_looks, "/api/why": api_why, "/api/explain": api_explain, "/api/raw": api_raw, "/api/level": api_level, "/api/auto": api_auto, "/api/destinations": api_destinations, "/api/aside": api_aside, "/api/info": api_info, "/api/all": api_all, "/api/import/plan": api_import_plan, "/api/status": api_status, "/api/library": api_library, "/api/summary": api_summary,
       "/api/groups": api_groups, "/api/photos": api_photos, "/api/job": api_job,
       "/api/organise/plan": api_organise_plan, "/api/across": api_across}
POST = {"/api/looks/save": api_look_save, "/api/looks/remove": api_look_remove,
        "/api/looks/export": api_look_export, "/api/looks/import": api_look_import,
        "/api/looks/apply": api_look_apply, "/api/looks/undo": api_look_undo,
        "/api/source": api_source, "/api/destinations/save": api_destination_save, "/api/destinations/remove": api_destination_remove,
        "/api/destinations/test": api_destination_test, "/api/destinations/connect": api_destination_connect,
        "/api/library/add": api_library_add, "/api/library/remove": api_library_remove,
        "/api/role": api_role, "/api/seen": api_seen, "/api/place": api_place, "/api/adjust": api_adjust, "/api/frame": api_frame, "/api/job": api_job_start,
        "/api/option": api_option, "/api/engine/remove": api_engine_remove,
        "/api/job/cancel": api_job_cancel, "/api/across/resolve": api_across_resolve}


# --- images and original files --------------------------------------------------

def _image(q) -> tuple[bytes, str]:
    """A JPEG for one file: 'thumb' and 'view' show it as it is, 'fixed' shows it
    as `fix` would write it (with `adj` as JSON to try out an adjustment)."""
    from photofocus import adjust, fix, imaging
    from photofocus.db import DB_DIRNAME

    root = _root(q.get("root"))
    fid = int(q.get("id") or 0)
    kind = q.get("kind") or "thumb"
    conn = _connect(root)
    try:
        if kind == "fixed":
            edge = max(64, min(2048, int(q.get("edge") or 1600)))
            adj = adjust.normalise(json.loads(q["adj"])) if q.get("adj") else None
            if q.get("engine"):   # may run RawTherapee for seconds: not one of the quick slots
                res = fix.render(conn, root, fid, adj, edge, develop=True)
            else:
                with _render_slots:
                    res = fix.render(conn, root, fid, adj, edge)
            if res is None:
                raise ApiError(404, "no preview for this file")
            buf = io.BytesIO()
            res[0].save(buf, "JPEG", quality=86)
            return buf.getvalue(), "image/jpeg"
        if kind in ("aside", "aside-view"):   # a file in _dupes; `id` is its move record
            from photofocus import aside

            with _render_slots:
                p = aside.thumb(conn, root, fid, 2048 if kind == "aside-view" else 360)
            if p is None:
                raise ApiError(404, "no preview for this file")
            return p.read_bytes(), "image/jpeg"
        row = conn.execute(
            "SELECT f.rel_path, f.kind, s.orientation FROM files f "
            "LEFT JOIN settings s ON s.file_id=f.id WHERE f.id=?", (fid,)).fetchone()
        if row is None:
            raise ApiError(404, "no such file")
        big = kind == "view" and row["kind"] != "video"
        with _render_slots:
            rel = imaging.thumb_rel(root, fid, row["rel_path"], row["kind"], row["orientation"],
                                    edge=2048 if big else 360, folder="view" if big else "thumbs")
        if rel is None:
            raise ApiError(404, "no preview for this file")
        return (root / DB_DIRNAME / rel).read_bytes(), "image/jpeg"
    finally:
        conn.close()


def _original(q) -> Path:
    """The original of an indexed file (for playing videos). Looked up by id, so
    a request can never name a path of its own."""
    from photofocus.media import DUPES_DIRNAME, REJECTED_DIRNAME

    root = _root(q.get("root"))
    conn = _connect(root)
    try:
        if q.get("move"):   # a file set aside: `move` is the record of its move
            moved = conn.execute("SELECT to_path FROM moves WHERE id=?", (int(q["move"]),)).fetchone()
            if moved is None or not (root / moved["to_path"]).is_file():
                raise ApiError(404, "the file is no longer there")
            return root / moved["to_path"]
        row = conn.execute("SELECT rel_path FROM files WHERE id=?",
                           (int(q.get("id") or 0),)).fetchone()
    finally:
        conn.close()
    if row is None:
        raise ApiError(404, "no such file")
    for p in (root / row["rel_path"], root / DUPES_DIRNAME / row["rel_path"],
              root / REJECTED_DIRNAME / row["rel_path"]):
        if p.is_file():
            return p
    raise ApiError(404, "the file is no longer there")


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    server_version = "photofocus"

    def log_message(self, fmt, *args):  # quiet: the app shows its own progress
        pass

    def _cors(self):
        # The window loads its page from disk, so its requests are cross-origin.
        # The token, not the origin, is what guards the API.
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Headers", "X-Token, Content-Type")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")

    def _send(self, status: int, data: bytes, ctype: str, cache: str = "no-store"):
        self.send_response(status)
        self._cors()
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", cache)
        self.end_headers()
        self.wfile.write(data)

    def _json(self, status: int, obj):
        self._send(status, json.dumps(obj).encode("utf-8"), "application/json")

    def _authorised(self, q) -> bool:
        given = self.headers.get("X-Token") or q.get("t") or ""
        host = (self.headers.get("Host") or "").split(":")[0]
        return host in ("127.0.0.1", "localhost") and secrets.compare_digest(given, TOKEN)

    def _file(self, path: Path):
        size = path.stat().st_size
        start, end = 0, size - 1
        rng = self.headers.get("Range") or ""
        partial = rng.startswith("bytes=")
        if partial:
            a, _, b = rng[6:].partition("-")
            try:
                start = int(a) if a else max(0, size - int(b))
                end = min(size - 1, int(b)) if a and b else size - 1
            except ValueError:
                partial, start, end = False, 0, size - 1
        if start > end or start >= size:
            self.send_response(416)
            self._cors()
            self.send_header("Content-Range", f"bytes */{size}")
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        self.send_response(206 if partial else 200)
        self._cors()
        self.send_header("Content-Type", mimetypes.guess_type(path.name)[0] or "application/octet-stream")
        self.send_header("Accept-Ranges", "bytes")
        self.send_header("Content-Length", str(end - start + 1))
        if partial:
            self.send_header("Content-Range", f"bytes {start}-{end}/{size}")
        self.end_headers()
        with open(path, "rb") as f:
            f.seek(start)
            left = end - start + 1
            while left > 0:
                chunk = f.read(min(1 << 20, left))
                if not chunk:
                    break
                self.wfile.write(chunk)
                left -= len(chunk)

    def _handle(self, method: str):
        url = urlparse(self.path)
        q = {k: v[0] for k, v in parse_qs(url.query).items()}
        try:
            if not self._authorised(q):
                raise ApiError(401, "not authorised")
            body = {}
            if method == "POST":
                raw = self.rfile.read(int(self.headers.get("Content-Length") or 0))
                body = json.loads(raw or b"{}")
                if not isinstance(body, dict):
                    raise ApiError(400, "expected a JSON object")
            if method == "GET" and url.path == "/img":
                data, ctype = _image(q)
                # The URL carries a version, so a changed image has a new URL.
                return self._send(200, data, ctype, "private, max-age=86400")
            if method == "GET" and url.path == "/file":
                return self._file(_original(q))
            fn = (GET if method == "GET" else POST).get(url.path)
            if fn is None:
                raise ApiError(404, "not found")
            self._json(200, fn(q, body))
        except ApiError as e:
            self._json(e.status, {"error": str(e)})
        except (BrokenPipeError, ConnectionError):
            pass   # the window stopped waiting (scrolled on, or closed)
        except Exception as e:  # noqa: BLE001
            traceback.print_exc()
            try:
                self._json(500, {"error": f"{type(e).__name__}: {e}"})
            except Exception:  # noqa: BLE001
                pass

    def do_GET(self):
        self._handle("GET")

    def do_POST(self):
        self._handle("POST")

    def do_OPTIONS(self):
        self.send_response(204)
        self._cors()
        self.send_header("Content-Length", "0")
        self.end_headers()


def _exit_with(pid: int) -> None:
    """Block until process `pid` has ended, then end this process too."""
    import time

    if sys.platform == "win32":
        import ctypes

        k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        k32.OpenProcess.restype = ctypes.c_void_p
        k32.OpenProcess.argtypes = [ctypes.c_uint32, ctypes.c_int, ctypes.c_uint32]
        k32.WaitForSingleObject.argtypes = [ctypes.c_void_p, ctypes.c_uint32]
        handle = k32.OpenProcess(0x00100000, 0, pid)   # SYNCHRONIZE
        if not handle:
            return   # cannot watch it; the app still stops us when it quits normally
        k32.WaitForSingleObject(handle, 0xFFFFFFFF)
    else:
        while os.getppid() == pid:
            time.sleep(1)
    os._exit(0)


def main() -> int:
    runtime.setup(gui=True)
    _forget_saved_list()
    httpd = ThreadingHTTPServer(("127.0.0.1", int(os.environ.get("PHOTOFOCUS_PORT") or 0)), Handler)
    httpd.daemon_threads = True
    print(f"PORT={httpd.server_address[1]}", flush=True)
    if not os.environ.get("PHOTOFOCUS_TOKEN"):
        print(f"TOKEN={TOKEN}", flush=True)

    # Started by the app, which passes its process id: when the app goes away,
    # however it goes, so do we. (Not done by waiting for stdin to close: on
    # Windows a thread blocked reading a pipe stalls other threads the moment
    # they load a native library such as numpy.)
    parent = os.environ.get("PHOTOFOCUS_PARENT_PID")
    if parent and parent.isdigit():
        threading.Thread(target=_exit_with, args=(int(parent),), daemon=True).start()
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        pass
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
