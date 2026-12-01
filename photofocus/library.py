"""Duplicates across folders: the same file sitting in two of the folders the
app knows about (a phone backup and a camera import, say).

Each folder keeps its own index, so this reads the indexes side by side and
compares SHA-256 hashes: byte-identical files only. Resolving a pair marks one
folder's copies to be set aside, as groups of kind 'cross' in that folder's own
index. From there they behave like any other duplicate: they show in the app,
can be kept by hand, and move to that folder's _dupes only on `apply`."""

from __future__ import annotations

from pathlib import Path

from photofocus import db

_GROUP_SIZE = 60


def _held(root: Path) -> dict[str, list[dict]]:
    """sha256 -> files of this folder that are being kept and are still there."""
    conn = db.connect(root)
    try:
        aside = {r["file_id"] for r in conn.execute(
            "SELECT file_id FROM group_members WHERE role='move'")}
        out: dict[str, list[dict]] = {}
        for r in conn.execute("SELECT id, rel_path, size, sha256 FROM files WHERE sha256 IS NOT NULL"):
            if r["id"] not in aside:
                out.setdefault(r["sha256"], []).append(
                    {"id": r["id"], "rel_path": r["rel_path"], "size": r["size"] or 0})
        return out
    finally:
        conn.close()


def pairs(roots: list[Path]) -> list[dict]:
    """For every two folders that share files: how many, how big, and examples."""
    held = {root: _held(root) for root in roots if db.db_path(root).is_file()}
    out = []
    order = list(held)
    for i, a in enumerate(order):
        for b in order[i + 1:]:
            common = held[a].keys() & held[b].keys()
            if not common:
                continue
            # Sizes counted on b's side: what setting aside either side would free.
            files = sum(len(held[b][h]) for h in common)
            examples = [{"a": held[a][h][0]["rel_path"], "b": held[b][h][0]["rel_path"]}
                        for h in sorted(common, key=lambda h: held[a][h][0]["rel_path"])[:8]]
            out.append({
                "a": str(a), "b": str(b), "shared": len(common),
                "a_files": sum(len(held[a][h]) for h in common),
                "a_bytes": sum(f["size"] for h in common for f in held[a][h]),
                "b_files": files,
                "b_bytes": sum(f["size"] for h in common for f in held[b][h]),
                "examples": examples,
            })
    return out


def resolve(keep: Path, aside: Path) -> int:
    """Mark every file in `aside` that also exists in `keep` to be set aside.
    Returns the number of files marked."""
    if keep == aside:
        raise ValueError("choose two different folders")
    reason = f"Identical copies are kept in {keep}"

    # An earlier choice the other way round must not stand, or both copies of a
    # file would end up set aside. It goes first, so the files it had marked
    # count as kept again when the two folders are compared below.
    conn = db.connect(keep)
    try:
        conn.execute("DELETE FROM groups WHERE kind='cross' AND reason=?",
                     (f"Identical copies are kept in {aside}",))
        conn.commit()
    finally:
        conn.close()
    kept, other = _held(keep), _held(aside)
    common = sorted(kept.keys() & other.keys(), key=lambda h: other[h][0]["rel_path"])

    ids = [f["id"] for h in common for f in other[h]]
    conn = db.connect(aside)
    try:
        conn.execute("DELETE FROM groups WHERE kind='cross' AND reason=?", (reason,))
        from photofocus import explain
        for fid in ids:
            explain.record(conn, fid, "cross", "copy", kept_in=str(keep))
        for i in range(0, len(ids), _GROUP_SIZE):
            gid = conn.execute("INSERT INTO groups (kind, reason) VALUES ('cross', ?)",
                               (reason,)).lastrowid
            conn.executemany(
                "INSERT INTO group_members (group_id, file_id, role, score) VALUES (?,?,'move',NULL)",
                [(gid, fid) for fid in ids[i:i + _GROUP_SIZE]])
        conn.commit()
        from photofocus import overrides
        overrides.reapply(conn)   # a copy the user chose to keep stays kept
    finally:
        conn.close()
    return len(ids)
