"""The files set aside in <root>/_dupes (by the scan) and <root>/_rejected (by
the user): what is there, a picture of each, and
putting chosen ones back.

Once a file is moved and the folder scanned again the index no longer lists it;
the record of the move (`moves`) is what keeps track of it. Nothing here deletes
anything: a file is only ever moved back to where it came from."""

from __future__ import annotations

from pathlib import Path, PurePosixPath

from PIL import Image

from photofocus import imaging, media, runtime
from photofocus.db import DB_DIRNAME


def listing(conn, root: Path) -> list[dict]:
    """Every file still set aside that a move put there, newest move first."""
    out = []
    for r in conn.execute("SELECT id, from_path, to_path, applied_at, why FROM moves "
                          "ORDER BY applied_at DESC, from_path"):
        p = root / r["to_path"]
        if not p.is_file():
            continue
        out.append({"id": r["id"], "name": PurePosixPath(r["from_path"]).name,
                    # which of the two folders it is in: "rejected" (by hand) or "dupes"
                    "folder": "rejected" if r["to_path"].startswith(media.REJECTED_DIRNAME + "/") else "dupes",
                    "from": r["from_path"], "size": p.stat().st_size, "moved_at": r["applied_at"],
                    "kind": media.kind_for_ext(p.suffix.lower()) or "image",
                    "blocked": (root / r["from_path"]).exists(),
                    "why": r["why"]})
    return out


def thumb(conn, root: Path, move_id: int, edge: int = 360) -> Path | None:
    """An upright JPEG of a set-aside photo (or a frame of a set-aside video),
    made once and kept in the cache."""
    row = conn.execute("SELECT to_path FROM moves WHERE id=?", (move_id,)).fetchone()
    if row is None:
        return None
    src = root / row["to_path"]
    d = root / DB_DIRNAME / "cache" / "aside"
    d.mkdir(parents=True, exist_ok=True)
    dest = d / f"{move_id}_{edge}.jpg"
    if dest.exists():
        return dest
    if not src.is_file():
        return None
    kind = media.kind_for_ext(src.suffix.lower())
    try:
        if kind == "raw":
            tmp = d / f"{move_id}_full.jpg"
            if not imaging._extract_raw_preview(src, tmp):
                return None
            res = runtime.exiftool(["-s3", "-n", "-Orientation", str(src)], text=True, timeout=60)
            im = Image.open(tmp).convert("RGB")
            try:
                turn = imaging._ORIENT.get(int(res.stdout.strip() or 1))
            except ValueError:
                turn = None
            if turn is not None:
                im = im.transpose(turn)
            tmp.unlink(missing_ok=True)
        elif kind == "image":
            from PIL import ImageOps

            with Image.open(src) as raw:
                raw.draft("RGB", (edge, edge))
                im = ImageOps.exif_transpose(raw).convert("RGB")
        else:
            # A video: one frame from a second in (or the first, for a shorter clip).
            import subprocess

            for at in ("1", "0"):
                subprocess.run(["ffmpeg", "-nostdin", "-y", "-v", "error", "-ss", at, "-i", str(src),
                                "-frames:v", "1", "-vf", f"scale={edge}:-2", str(dest)],
                               capture_output=True, timeout=120)
                if dest.exists():
                    return dest
            return None
        im.thumbnail((edge, edge))
        im.save(dest, "JPEG", quality=82)
        return dest
    except Exception:  # noqa: BLE001
        return None


def restore(conn, root: Path, move_ids: list[int], progress=None) -> dict:
    """Move the chosen files back to where they were. Returns the paths put back."""
    back, skipped = [], 0
    for i, mid in enumerate(move_ids, 1):
        r = conn.execute("SELECT from_path, to_path FROM moves WHERE id=?", (mid,)).fetchone()
        if r is not None:
            src, dst = root / r["to_path"], root / r["from_path"]
            if not src.is_file() or dst.exists():
                skipped += 1
            else:
                dst.parent.mkdir(parents=True, exist_ok=True)
                src.rename(dst)
                conn.execute("DELETE FROM moves WHERE id=?", (mid,))
                conn.commit()
                back.append(r["from_path"])
        if progress:
            progress(i, len(move_ids))
    from photofocus import explain
    explain.write_why_files(conn, root)
    return {"restored": back, "skipped": skipped}
