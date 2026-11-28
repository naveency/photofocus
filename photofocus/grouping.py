"""Stage 2b — exact-duplicate grouping.

Files sharing a SHA-256 are byte-identical, so all copies are interchangeable and
the only question is which path to KEEP. The keeper rule is deterministic and
documented: prefer a path that doesn't look like a copy, then the shallowest /
shortest / lexicographically-first path. Everything else in the group is 'move'.

Stage 3/4 ('near', 'raw_jpeg' groups) land in later phases; this module owns the
'exact' kind only and rebuilds it idempotently on each run."""

from __future__ import annotations

import re

# Substrings/patterns in a FILENAME that suggest it's a copy, not the original.
_COPY_RE = re.compile(r"(?i)(\bcopy\b|-\s*copy|_copy|\(\d+\)|\bduplicate\b| - kopie)")

# Directory names that typically hold redundant copies rather than the canonical
# file. A keeper living under one of these is de-prioritized — for the user's
# "copied various times" duplicates these are exactly where the throwaway copies
# accumulate, while the originals sit in the organized year/month tree.
_BACKUP_DIRS = {
    "backup", "backups", "bak", "copy", "copies", "old", "archive", "archives",
    "import", "imports", "temp", "tmp", "dupes", "duplicates", "_dupes",
    "recovered", "recovery",
}


def _keeper_sort_key(rel_path: str):
    """Lower sorts first = preferred keeper. Byte-identical files are
    interchangeable, so this only decides which *location* to preserve."""
    parts = rel_path.split("/")
    dirs = [d.lower() for d in parts[:-1]]
    filename = parts[-1]
    return (
        1 if any(d in _BACKUP_DIRS for d in dirs) else 0,  # avoid backup-ish dirs
        1 if _COPY_RE.search(filename) else 0,             # avoid copy-marked names
        rel_path.count("/"),                                # then shallower
        len(rel_path),                                      # then shorter
        rel_path,                                           # stable tiebreak
    )


def rebuild_exact(conn) -> dict:
    """Recompute all 'exact' groups from current sha256 values. Returns counts."""
    # Drop prior exact groups so the result reflects the current manifest.
    conn.execute(
        "DELETE FROM groups WHERE kind='exact'"
    )  # group_members cascade via FK

    dup_hashes = conn.execute(
        "SELECT sha256 FROM files WHERE sha256 IS NOT NULL "
        "GROUP BY sha256 HAVING COUNT(*) > 1"
    ).fetchall()

    n_groups = 0
    n_dupes = 0
    reclaimable = 0
    for hrow in dup_hashes:
        members = conn.execute(
            "SELECT id, rel_path, size FROM files WHERE sha256=?", (hrow["sha256"],)
        ).fetchall()
        keeper = min(members, key=lambda m: _keeper_sort_key(m["rel_path"]))

        cur = conn.execute(
            "INSERT INTO groups (kind, reason) VALUES ('exact', ?)",
            (f"identical bytes (sha256 {hrow['sha256'][:12]})",),
        )
        gid = cur.lastrowid
        for m in members:
            role = "keeper" if m["id"] == keeper["id"] else "move"
            conn.execute(
                "INSERT INTO group_members (group_id, file_id, role, score) "
                "VALUES (?, ?, ?, NULL)",
                (gid, m["id"], role),
            )
            if role == "move":
                n_dupes += 1
                reclaimable += m["size"] or 0
        n_groups += 1

    conn.commit()
    return {"groups": n_groups, "duplicates": n_dupes, "reclaimable_bytes": reclaimable}
