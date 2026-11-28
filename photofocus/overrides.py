"""Picks made by hand in the app. They are remembered per file, so they survive
a rescan or a `pick --redo`, both of which rebuild the groups from scratch."""

from __future__ import annotations

import time

from photofocus import neardup

ROLES = ("keeper", "move")


def reapply(conn) -> int:
    """Put every remembered pick back onto the current groups. Returns how many
    group entries now carry a hand-made pick."""
    conn.execute("DELETE FROM group_members WHERE group_id IN "
                 "(SELECT id FROM groups WHERE kind='manual')")
    conn.execute("DELETE FROM groups WHERE kind='manual'")
    cur = conn.execute(
        "UPDATE group_members SET role = (SELECT d.role FROM decisions d "
        "                                 WHERE d.file_id = group_members.file_id) "
        "WHERE file_id IN (SELECT file_id FROM decisions)")
    # A photo set aside by hand that the scan did not put in any group (it saw
    # nothing similar) gets a group of its own kind, so the review shows it and
    # the move step takes it.
    loose = [r[0] for r in conn.execute(
        "SELECT d.file_id FROM decisions d JOIN files f ON f.id = d.file_id "
        "WHERE d.role='move' AND d.file_id NOT IN (SELECT file_id FROM group_members) "
        "ORDER BY f.rel_path")]
    if loose:
        gid = conn.execute("INSERT INTO groups (kind, reason) VALUES ('manual', ?)",
                           ("Set aside by you",)).lastrowid
        conn.executemany("INSERT INTO group_members (group_id, file_id, role) VALUES (?,?,'move')",
                         [(gid, fid) for fid in loose])
    # A Live Photo clip goes wherever its still goes.
    for video_id, still_id in neardup.companion_videos(conn).items():
        d = conn.execute("SELECT role FROM decisions WHERE file_id=?", (still_id,)).fetchone()
        if d is not None and d["role"] == "keeper":
            conn.execute("DELETE FROM group_members WHERE file_id=? AND role='move'", (video_id,))
    conn.commit()
    neardup.attach_companions(conn)
    return cur.rowcount


def set_roles(conn, file_ids: list[int], role: str) -> None:
    if role not in ROLES:
        raise ValueError(f"role must be one of {ROLES}")
    now = time.time()
    for fid in file_ids:
        conn.execute("INSERT OR REPLACE INTO decisions (file_id, role, decided_at) VALUES (?,?,?)",
                     (fid, role, now))
    reapply(conn)


def clear(conn, file_ids: list[int]) -> None:
    """Forget the hand-made picks for these files. The groups keep their current
    roles until the picks are computed again."""
    for fid in file_ids:
        conn.execute("DELETE FROM decisions WHERE file_id=?", (fid,))
    conn.commit()
