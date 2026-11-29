"""Uploading a folder's photos and videos to a destination (destinations.py).

What is sent is a choice made at the time:
  fixed      the finished set in _fixed (corrected copies and kept videos)
  originals  the kept originals as they came from the camera (nothing that
             is marked to set aside, and nothing already moved aside)

Every file sent is recorded in the folder's own index (table `uploads`), by
destination, with its size and time. Uploading again sends only what is new or
has changed since, so an upload that was stopped or failed part-way is simply
run again. Nothing is ever deleted at the destination, and nothing in the
folder is changed.

At the destination everything goes under the folder's own name, so two shoots
sent to the same place stay apart:
  folder   <destination>/<folder name>/<path>
  s3       <prefix>/<folder name>/<path>
  gphotos  an album named after the folder, made on the first upload"""

from __future__ import annotations

import mimetypes
import shutil
import time
from pathlib import Path

from photofocus import db, destinations
from photofocus.media import FIXED_DIRNAME

WHAT = ("fixed", "originals")


class UploadError(Exception):
    pass


def _files(conn, root: Path, what: str) -> list[dict]:
    out = []
    if what == "fixed":
        base = root / FIXED_DIRNAME
        paths = sorted(p for p in base.rglob("*") if p.is_file()) if base.is_dir() else []
        pairs = [(p, p.relative_to(base).as_posix()) for p in paths]
    else:
        aside = {r["file_id"] for r in conn.execute("SELECT file_id FROM group_members WHERE role='move'")}
        pairs = [(root / r["rel_path"], r["rel_path"]) for r in conn.execute(
            "SELECT id, rel_path FROM files ORDER BY rel_path") if r["id"] not in aside]
        pairs = [(p, rel) for p, rel in pairs if p.is_file()]
    for p, rel in pairs:
        st = p.stat()
        out.append({"path": p, "rel": rel, "size": st.st_size, "mtime": round(st.st_mtime, 2)})
    return out


def plan(conn, root: Path, dest_id: str, what: str) -> dict:
    """What an upload would send: every file of the set, and which of them are
    not at the destination yet (or have changed since they were sent)."""
    if what not in WHAT:
        raise UploadError("unknown choice of what to upload")
    sent = {r["rel_path"]: (r["size"], r["mtime"]) for r in conn.execute(
        "SELECT rel_path, size, mtime FROM uploads WHERE dest_id=? AND what=?", (dest_id, what))}
    files = _files(conn, root, what)
    todo = [f for f in files if sent.get(f["rel"]) != (f["size"], f["mtime"])]
    last = conn.execute("SELECT MAX(uploaded_at) FROM uploads WHERE dest_id=? AND what=?",
                        (dest_id, what)).fetchone()[0]
    return {"files": files, "todo": todo, "last": last,
            "total": len(files), "pending": len(todo),
            "bytes": sum(f["size"] for f in files), "pending_bytes": sum(f["size"] for f in todo)}


# --- the three kinds of destination ---------------------------------------------------

def _sender(dest: dict, root: Path, conn):
    """(check, send) for a destination: check() raises if it cannot be used at
    all; send(file) uploads one file and returns where it went."""
    kind, settings, secret = dest["kind"], dest["settings"], dest.get("secrets", {})
    name = root.name

    if kind == "folder":
        base = Path(settings["path"])

        def check():
            if not base.is_dir():
                raise UploadError(f"the folder {base} is not there (is the drive connected?)")
            if base.resolve() == root.resolve() or root.resolve() in base.resolve().parents:
                raise UploadError("the destination is inside this photo folder; choose another place")

        def send(f, tick):
            target = base / name / f["rel"]
            if target.is_file() and target.stat().st_size == f["size"]:
                return str(target)   # already there, the same size: nothing to do
            target.parent.mkdir(parents=True, exist_ok=True)
            part = target.with_name(target.name + ".photofocus-uploading")
            shutil.copy2(f["path"], part)
            if part.stat().st_size != f["size"]:
                part.unlink(missing_ok=True)
                raise UploadError("the copy came out a different size")
            part.replace(target)
            tick(f["size"])
            return str(target)
        return check, send

    if kind == "s3":
        from photofocus import s3

        client = s3.S3(settings["bucket"], settings.get("region", ""), settings["access_key"],
                       secret.get("secret_key", ""), settings.get("endpoint", ""), settings.get("prefix", ""))

        def send(f, tick):
            key = client.key(f"{name}/{f['rel']}")
            client.put(key, f["path"], mimetypes.guess_type(f["rel"])[0] or "application/octet-stream", tick)
            return f"s3://{client.bucket}/{key}"
        return client.check, send

    if kind == "gphotos":
        from photofocus import gphotos

        client = gphotos.Photos(settings["client_id"], secret.get("client_secret", ""),
                                secret.get("refresh_token", ""))
        album_key = f"gphotos_album_{dest['id']}"

        def send(f, tick):
            album = db.get_option(conn, album_key)
            if not album:
                album = client.album(name)
                db.set_option(conn, album_key, album)
            item = client.put(f["path"], album)
            tick(f["size"])
            return f"google-photos:{item}"
        return client.check, send

    raise UploadError("unknown kind of destination")


def test(dest_id: str) -> None:
    """Raise unless the destination can be reached with what is stored for it."""
    dest = destinations.get(dest_id)
    if dest is None:
        raise UploadError("that destination no longer exists")
    check, _send = _sender(dest, Path("."), None)
    check()


def run(conn, root: Path, dest_id: str, what: str, progress=None, check=None) -> dict:
    """Send what is pending. Returns {"sent", "failed": [(file, why)], "bytes", "left"}.
    A file that fails does not stop the rest; three failures in a row do, since
    by then the cause is the connection or the destination, not the file."""
    dest = destinations.get(dest_id)
    if dest is None:
        raise UploadError("that destination no longer exists")
    ready, send = _sender(dest, root, conn)
    ready()
    todo = plan(conn, root, dest_id, what)["todo"]
    total = sum(f["size"] for f in todo) or 1
    done_bytes = sent = streak = 0
    failed: list[tuple[str, str]] = []
    for f in todo:
        if check:
            check()
        base = done_bytes

        def tick(n, base=base):
            if progress:
                progress(min(total, base + n), total)
        try:
            remote = send(f, tick)
        except Exception as e:  # noqa: BLE001
            failed.append((f["rel"], str(e)))
            streak += 1
            if streak >= 3:
                break
            continue
        streak = 0
        conn.execute("INSERT OR REPLACE INTO uploads (dest_id, what, rel_path, size, mtime, uploaded_at, remote) "
                     "VALUES (?,?,?,?,?,?,?)", (dest_id, what, f["rel"], f["size"], f["mtime"], time.time(), remote))
        conn.commit()   # per file: an upload that is stopped keeps what it has sent
        sent += 1
        done_bytes += f["size"]
        if progress:
            progress(min(total, done_bytes), total)
    return {"sent": sent, "failed": failed, "bytes": done_bytes, "left": len(todo) - sent}
