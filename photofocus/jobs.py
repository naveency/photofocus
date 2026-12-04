"""Long-running work for the desktop app: the same stages the CLI runs, but
reporting progress to a `Job` the app can poll, and stoppable between files."""

from __future__ import annotations

import threading
import time
import traceback
import uuid
from pathlib import Path


class Cancelled(Exception):
    pass


class Job:
    def __init__(self, root: Path, action: str):
        self.id = uuid.uuid4().hex[:12]
        self.root, self.action = root, action
        self.state = "running"          # running | done | failed | cancelled
        self.stage, self.done, self.total = "starting", 0, 0
        self.log: list[str] = []
        self.result: dict | None = None
        self.error: str | None = None
        self.started = time.time()
        self._cancel = threading.Event()

    def begin(self, stage: str):
        """Start a stage; returns its progress callback."""
        self.check()
        self.stage, self.done, self.total = stage, 0, 0

        def progress(done: int, total: int):
            self.done, self.total = done, total
            self.check()
        return progress

    def say(self, line: str):
        self.log.append(line)

    def check(self):
        if self._cancel.is_set():
            raise Cancelled()

    def cancel(self):
        self._cancel.set()

    def view(self) -> dict:
        return {"id": self.id, "root": str(self.root), "action": self.action,
                "state": self.state, "stage": self.stage, "done": self.done,
                "total": self.total, "log": self.log[-50:], "result": self.result,
                "error": self.error, "seconds": round(time.time() - self.started, 1)}


def _human(n: int) -> str:
    from photofocus.report import _human_bytes
    return _human_bytes(n)


def _scan(job: Job, conn, root: Path, opts: dict) -> dict:
    from photofocus import (grouping, hashing, ingest, metadata, neardup, overrides,
                            perceptual, pick, settings)

    job.begin("Finding files")
    c = ingest.ingest(conn, root)
    job.say(f"{c['total']} media files ({c['added']} new, {c['changed']} changed, "
            f"{c['removed']} gone)")
    metadata.extract(conn, root, progress=job.begin("Reading dates and camera details"))
    hashing.hash_all(conn, root, progress=job.begin("Looking for exact copies"))
    grouping.rebuild_exact(conn)
    perceptual.compute(conn, root, progress=job.begin("Comparing how photos look"))
    job.begin("Grouping similar shots")
    neardup.rebuild_near(conn)
    settings.extract(conn, root, progress=job.begin("Reading camera settings"))
    pick.run(conn, root, progress=job.begin("Choosing the best shot in each group"))
    _cull(job, conn, root, quiet=True)   # what was found is said below, in words
    kept = overrides.reapply(conn)
    if kept:
        job.say(f"{kept} of your own picks kept as they were")
    _tell(job, conn, "scan")
    return {"files": c["total"]}


def _tell(job: Job, conn, what: str, root: Path | None = None) -> None:
    """Say in plain words what was done (the main lines of explain's summary)."""
    from photofocus import explain

    lines = explain.auto_summary(conn, root) if what == "auto" else explain.scan_summary(conn)
    for line in lines:
        if not line.get("sub"):
            job.say(line["text"])


def _cull(job: Job, conn, root: Path, quiet: bool = False) -> None:
    from photofocus import cull

    from photofocus import scenes

    found = cull.rebuild(conn, root, progress=job.begin("Looking for blurry, blank and accidental shots"))
    if found and not quiet:
        names = {"blurry": "blurry", "dark": "nearly black", "bright": "blown out", "blank": "blank",
                 "screenshot": "screenshots", "short": "very short videos"}
        job.say("Worth a second look: " + ", ".join(f"{n} {names[k]}" for k, n in found.items()))
    # after cull: it uses the colour figures measured there
    sc = scenes.rebuild(conn, root, progress=job.begin("Choosing the best shot of each scene"))
    if sc["groups"] and not quiet:
        job.say(f"{sc['groups']} groups of shots of the same scene ({sc['files']} files), "
                + (f"{sc['moves']} set aside" if sc["moves"] else "nothing set aside"))


def _scenes(job: Job, conn, root: Path, opts: dict) -> dict:
    """Change how same-scene shots are grouped, or what is kept of each group,
    and work the groups out again."""
    from photofocus import db, overrides, scenes

    for key, allowed in (("scene", scenes.CHOICES), ("scene_pick", scenes.PICKS)):
        if key in opts:
            if str(opts[key]) not in allowed:
                raise Problem("That is not one of the choices.")
            db.set_option(conn, key, str(opts[key]))
    sc = scenes.rebuild(conn, root, progress=job.begin("Choosing the best shot of each scene"))
    overrides.reapply(conn)
    job.say(f"{sc['groups']} groups of shots of the same scene ({sc['files']} files), "
            + (f"{sc['moves']} set aside" if sc["moves"] else "nothing set aside"))
    return sc


def _repick(job: Job, conn, root: Path, opts: dict) -> dict:
    """Forget the hand-made picks for some files and choose again automatically."""
    from photofocus import grouping, neardup, overrides, pick, settings

    ids = [int(i) for i in opts.get("file_ids") or []]
    overrides.clear(conn, ids)
    # Copies of files kept in another folder go back to being set aside.
    conn.executemany(
        "UPDATE group_members SET role='move' WHERE file_id=? AND group_id IN "
        "(SELECT id FROM groups WHERE kind='cross')", [(i,) for i in ids])
    job.begin("Grouping similar shots")
    grouping.rebuild_exact(conn)
    neardup.rebuild_near(conn)
    settings.extract(conn, root, progress=job.begin("Reading camera settings"))
    pick.run(conn, root, progress=job.begin("Choosing the best shot in each group"))
    _cull(job, conn, root)
    overrides.reapply(conn)
    return {}


def _organise(job: Job, conn, root: Path, opts: dict) -> dict:
    from photofocus import organise

    layout = str(opts.get("layout") or organise.DEFAULT_LAYOUT)
    prefix = str(opts.get("prefix") or "")
    try:
        prefix = organise.clean_prefix(prefix)
    except ValueError as e:
        raise Problem(f"Nothing was renamed: {e}.") from e
    stay = layout == "keep"
    st = organise.apply(conn, root, layout, bool(opts.get("rename")), prefix=prefix,
                        progress=job.begin("Renaming photos" if stay else "Moving photos into dated folders"))
    job.say((f"Renamed {st['moved']} files" if stay else f"Moved {st['moved']} files into dated folders")
            + (f", named {prefix}_ and a number" if prefix and not stay else "")
            + (f"; {st['skipped']} left alone (a file with that name is already there)" if st["skipped"] else "")
            + (f"; {st['undated']} have no date and stayed put" if st["undated"] else ""))
    return st


def _organise_undo(job: Job, conn, root: Path, opts: dict) -> dict:
    from photofocus import organise

    st = organise.undo(conn, root, progress=job.begin("Putting files back"))
    job.say(f"Put {st['restored']} files back"
            + (f"; {st['skipped']} could not be put back (missing, or the old place is taken)"
               if st["skipped"] else ""))
    return st


def _apply(job: Job, conn, root: Path, opts: dict) -> dict:
    from photofocus import apply

    st = apply.apply(conn, root, progress=job.begin("Moving the set-aside files"))
    where = [f"{n} to {name}" for n, name in ((st["dupes"], "_dupes"), (st["rejected"], "_rejected")) if n]
    job.say(f"Moved {st['moved']} files ({_human(st['bytes'])}): {' and '.join(where) or 'nothing to move'}"
            + (f"; {st['skipped']} skipped, already there" if st["skipped"] else ""))
    return st


def _undo(job: Job, conn, root: Path, opts: dict) -> dict:
    from photofocus import apply

    st = apply.undo(conn, root, progress=job.begin("Putting files back"))
    job.say(f"Restored {st['restored']} files"
            + (f"; {st['skipped']} could not be restored (missing, or the original place is taken)"
               if st["skipped"] else ""))
    return st


def _import(job: Job, conn, root: Path, opts: dict) -> dict:
    """Copy a card into this folder, verify every file, then scan the folder."""
    import json

    from photofocus import db, importer

    src = Path(str(opts.get("source") or ""))
    if not src.is_dir():
        raise ValueError(f"the card or folder to import from was not found: {src}")
    st = importer.run(src, root, progress=job.begin("Copying from the card and checking each file"),
                      check=job.check)
    ok = not st["failed"]
    job.say(f"{st['copied']} files copied ({_human(st['bytes'])}), {st['skipped']} already here, "
            f"{len(st['failed'])} failed")
    for line in st["failed"][:20]:
        job.say("  not copied: " + line)
    job.say("Every file was read back and matches the card: it is safe to format the card."
            if ok else "Some files were NOT copied. Do not format the card yet.")
    db.set_option(conn, "last_import", json.dumps({
        "source": st["source"], "files": st["files"], "copied": st["copied"],
        "skipped": st["skipped"], "failed": len(st["failed"]), "at": time.time()}))
    if st["copied"] or st["skipped"]:
        _scan(job, conn, root, {})
    return st


def _restore(job: Job, conn, root: Path, opts: dict) -> dict:
    """Put chosen files back from _dupes, index them again, and mark them as
    kept by hand so the next automatic pick does not set them aside again."""
    from photofocus import aside, overrides

    st = aside.restore(conn, root, [int(i) for i in opts.get("move_ids") or []],
                       progress=job.begin("Putting files back"))
    if st["restored"]:
        _scan(job, conn, root, {})
        ids = [r["id"] for rel in st["restored"]
               for r in conn.execute("SELECT id FROM files WHERE rel_path=?", (rel,))]
        overrides.set_roles(conn, ids, "keeper")
    job.say(f"Put {len(st['restored'])} files back and marked them as kept"
            + (f"; {st['skipped']} could not be put back (missing, or the old place is taken)"
               if st["skipped"] else ""))
    return {"restored": len(st["restored"]), "skipped": st["skipped"]}


def _fix(job: Job, conn, root: Path, opts: dict) -> dict:
    from photofocus import fix, settings

    settings.extract(conn, root, progress=job.begin("Reading camera settings"))
    st = fix.run(conn, root, strength=float(opts.get("strength", fix.AWB_STRENGTH)),
                 force=bool(opts.get("force")), progress=job.begin("Writing corrected copies"),
                 raw_source=opts.get("raw_source"))
    job.say(f"{st['shots']} photos: {st['camera']} from the camera's JPEG in the RAW, "
            f"{st['engine']} RAW converted by RawTherapee, "
            f"{st['developed']} RAW developed, {st['corrected']} corrected, "
            f"{st['copied']} copied unchanged, {st['skipped']} already done, {st['failed']} failed")
    if st["videos"]:
        job.say(f"{st['videos']} videos: {st['videos_copied']} copied, "
                f"{st['videos_skipped']} already there")
    if st["stale_removed"]:
        job.say(f"{st['stale_removed']} copies of photos since set aside removed from _fixed")
    return st


def _auto(job: Job, conn, root: Path, opts: dict) -> dict:
    from photofocus import auto, fix, settings

    settings.extract(conn, root, progress=job.begin("Reading camera settings"))
    st = auto.run(conn, root, progress=job.begin("Adjusting photos"))
    fix.forget(root)
    job.say(f"{st['changed']} of {st['photos']} photos adjusted, {st['unchanged']} needed nothing"
            + (f", {st['by_hand']} you had adjusted yourself left alone" if st["by_hand"] else "")
            + (f", {st['failed']} could not be read" if st["failed"] else "") + ". The Edit tab says what was done to each and why.")
    return st


def _level(job: Job, conn, root: Path, opts: dict) -> dict:
    """Level the chosen kept photos, or all of them, and nothing else."""
    from photofocus import auto, fix, settings

    settings.extract(conn, root, progress=job.begin("Reading camera settings"))
    ids = opts.get("file_ids")
    st = auto.level_all(conn, root, [int(i) for i in ids] if ids else None, progress=job.begin("Leveling photos"))
    fix.forget(root)
    rest = [f"{st['level']} {'is' if st['level'] == 1 else 'are'} level already" if st["level"] else "",
            f"{st['nothing']} had nothing clear enough to level by" if st["nothing"] else "",
            f"{st['faces']} left alone because turning would trim into a face" if st["faces"] else "",
            f"{st['left']} already leveled or cropped left as {'it is' if st['left'] == 1 else 'they are'}" if st["left"] else "",
            f"{st['failed']} could not be read" if st["failed"] else ""]
    job.say(f"{st['levelled']} of {st['photos']} photos turned level"
            + "".join(f"; {r}" for r in rest if r) + ". The Edit tab says what each was judged by.")
    return st


def _level_undo(job: Job, conn, root: Path, opts: dict) -> dict:
    from photofocus import auto, fix

    job.begin("Undoing the leveling")
    st = auto.level_undo(conn)
    fix.forget(root)
    job.say(f"{st['restored']} photos unturned again"
            + (f", {st['kept']} turned by you since left alone" if st["kept"] else ""))
    return st


def _auto_undo(job: Job, conn, root: Path, opts: dict) -> dict:
    from photofocus import auto, fix

    job.begin("Undoing auto adjust")
    st = auto.undo(conn)
    fix.forget(root)
    job.say(f"{st['restored']} photos put back as they were"
            + (f", {st['kept']} changed by you since left alone" if st["kept"] else ""))
    return st


def _engine_install(job: Job, conn, root: Path, opts: dict) -> dict:
    """Fetch RawTherapee for the app, then make it this folder's RAW converter."""
    from photofocus import db, rawengine

    try:
        exe = rawengine.install(progress=job.begin("Downloading RawTherapee (megabytes)"), check=job.check)
    except Cancelled:
        raise
    except Exception as e:  # noqa: BLE001
        why = str(e) if isinstance(e, RuntimeError) else f"the download failed ({e})"
        raise Problem(f"RawTherapee was not installed: {why}.") from e
    # What it was fetched for: every RAW of this folder, or only those that need it.
    source = "auto" if opts.get("source") == "auto" else "engine"
    db.set_option(conn, "raw_source", source)
    job.say(f"RawTherapee {rawengine.VERSION} is installed; "
            + ("RAW files of this folder that need a large correction are now developed from sensor data"
               if source == "auto" else "RAW files of this folder are now developed from sensor data"))
    return {"path": str(exe)}


def _tiff(job: Job, conn, root: Path, opts: dict) -> dict:
    """Export chosen RAW photos as 16-bit TIFFs into a folder of the user's choosing."""
    from photofocus import fix, settings

    dest = Path(str(opts.get("dest") or ""))
    if not opts.get("dest") or not dest.is_dir():
        raise Problem("Choose the folder the TIFFs should go to.")
    try:
        dest.resolve().relative_to(root.resolve())
    except ValueError:
        pass
    else:
        raise Problem("Choose a folder outside this photo folder: a TIFF saved inside it "
                      "would be taken for another photo at the next scan.")
    ids = [int(i) for i in opts.get("file_ids") or []]
    settings.extract(conn, root, progress=job.begin("Reading camera settings"))
    try:
        st = fix.export_tiff(conn, root, ids, dest, progress=job.begin("Developing and writing TIFFs"),
                             check=job.check)
    except RuntimeError as e:
        raise Problem(f"No TIFF was written: {e}.") from e
    done = st["written"] + st["replaced"]
    for name, why in st["failed"][:20]:
        job.say(f"  not written: {name} ({why})")
    job.say(f"{done} TIFF{'s' if done != 1 else ''} written to {dest} ({_human(st['bytes'])})"
            + (f", {st['replaced']} of them replacing one already there" if st["replaced"] else "")
            + (f"; {st['skipped']} left out (only kept RAW photos can be exported)" if st["skipped"] else "")
            + (f"; {len(st['failed'])} failed" if st["failed"] else ""))
    if st["failed"] and not done:
        raise Problem(f"No TIFF was written: {st['failed'][0][1]}.")
    return {"written": done, "failed": len(st["failed"]), "dest": str(dest)}


def _clean(job: Job, conn, root: Path, opts: dict) -> dict:
    from photofocus import clean, fix, media

    parts = [p for p in opts.get("parts") or [] if p in clean.PARTS]
    if "index" not in parts:
        for part, folder in (("dupes", media.DUPES_DIRNAME), ("rejected", media.REJECTED_DIRNAME)):
            if part in parts:   # nothing of that folder is left to undo or put back
                conn.execute("DELETE FROM moves WHERE to_path LIKE ?", (folder + "/%",))
        conn.commit()
    conn.close()
    fix.forget(root)
    job.begin("Removing " + ", ".join(parts))
    freed = clean.remove(root, parts)
    job.say(f"Removed {', '.join(parts)}: {_human(freed)} freed")
    return {"freed": freed, "parts": parts}


def _upload(job: Job, conn, root: Path, opts: dict) -> dict:
    """Send the finished set (or the kept originals) to a destination."""
    from photofocus import upload

    what = str(opts.get("what") or "fixed")
    try:
        st = upload.run(conn, root, str(opts.get("dest")), what,
                        progress=job.begin("Uploading"), check=job.check,
                        flat=bool(opts.get("flat")))
    except Cancelled:
        raise
    except Exception as e:  # noqa: BLE001
        raise Problem(f"The upload could not start: {e}") from e
    if st["failed"]:
        first = "; ".join(f"{name}: {why}" for name, why in st["failed"][:3])
        raise Problem(f"{st['sent']} files uploaded, {st['left']} not: {first}. "
                      "What was sent is recorded; upload again to send the rest.")
    job.say(f"Uploaded {st['sent']} files ({_human(st['bytes'])})" if st["sent"]
            else "Nothing to upload: everything is already there")
    return {"sent": st["sent"], "bytes": st["bytes"]}


class Problem(Exception):
    """A job could not finish for a reason the user can act on."""


def _reset(job: Job, conn, root: Path, opts: dict) -> dict:
    """Put every moved file back, then remove what the tool made (see reset.py)."""
    from photofocus import fix, reset

    st = reset.put_back(conn, root, progress=job.begin("Putting files back"))
    conn.close()
    fix.forget(root)
    if st["blocked"]:
        shown = ", ".join(st["blocked"][:5]) + (" ..." if len(st["blocked"]) > 5 else "")
        raise Problem(
            f"{st['restored']} files were put back, but {len(st['blocked'])} could not be: another file "
            f"is now in their old place ({shown}). Nothing was removed, so the record of where they "
            "belong is kept. Move or rename the files that are in the way, then reset again.")
    job.begin("Removing the copies and the index")
    st.update(reset.remove_made(root))
    job.say(f"Reset: every moved file is back in its place ({st['restored']} moves undone), {st['copies_removed']} copies in _fixed removed, "
            "index removed" + (f"; {st['gone']} moved files were no longer there" if st["gone"] else ""))
    return st


ACTIONS = {"tiff": _tiff, "scenes": _scenes, "upload": _upload, "reset": _reset, "import": _import, "scan": _scan, "repick": _repick, "apply": _apply, "undo": _undo, "restore": _restore,
           "fix": _fix, "auto": _auto, "auto_undo": _auto_undo, "level": _level, "level_undo": _level_undo, "clean": _clean, "engine_install": _engine_install, "organise": _organise, "organise_undo": _organise_undo}

_jobs: dict[str, Job] = {}
_lock = threading.Lock()


def running() -> Job | None:
    return next((j for j in _jobs.values() if j.state == "running"), None)


def get(job_id: str) -> Job | None:
    return _jobs.get(job_id)


def start(root: Path, action: str, opts: dict | None = None) -> Job:
    """Start a job on its own thread. One at a time: they are CPU and disk heavy,
    and two on the same folder would trip over each other."""
    if action not in ACTIONS:
        raise ValueError(f"unknown action: {action}")
    with _lock:
        busy = running()
        if busy is not None:
            raise RuntimeError(f"busy: {busy.action} is still running")
        job = Job(root, action)
        _jobs[job.id] = job

    def work():
        from photofocus import db, fix, runtime

        conn = None
        try:
            conn = db.connect(root)
            job.result = ACTIONS[action](job, conn, root, opts or {})
            job.state = "done"
        except Cancelled:
            job.state = "cancelled"
            job.say("Stopped. What was finished so far is kept.")
        except Exception as e:  # noqa: BLE001
            # A Problem is something to tell the user in its own words; anything
            # else is a fault, shown with its kind and logged.
            job.state = "failed"
            job.error = str(e) if isinstance(e, Problem) else f"{type(e).__name__}: {e}"
            if not isinstance(e, Problem):
                traceback.print_exc()
        finally:
            try:
                if conn is not None:
                    conn.close()
            except Exception:  # noqa: BLE001
                pass
            fix.forget(root)
            runtime.exiftool_release()   # those kept running while copies were written
            job.stage = "finished"

    threading.Thread(target=work, name=f"job-{action}", daemon=True).start()
    return job
