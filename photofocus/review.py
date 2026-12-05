"""What has been reviewed in a folder, and where the user was, so the work can
be put down and picked up again.

A mark is kept per photo (table `reviewed`), never per group: the groups are
rebuilt by every scan and their ids change, the photos' ids do not. Two kinds:

  pick:<category>  the pick was checked on the Review tab, in a group of that
                   category (near, exact, raw_jpeg, video, scene, cull, cross).
                   A group counts as reviewed when every photo of it that is
                   still in the folder has the mark of the group's category,
                   so a group that a later scan adds a shot to comes back as
                   not reviewed.
  edit             the photo was looked at in the editor on the Edit tab.

The place (tab, filter, the group and photo last worked on) is one option of
the folder, `place`.
"""

from __future__ import annotations

import json
import time

EDIT = "edit"
PICK = "pick:"
# A group of photos the user set aside themselves is their own doing: there is
# nothing of the app's to check in it.
OWN = ("manual",)
TABS = ("overview", "photos", "duplicates", "colour", "upload", "cleanup")


def valid(what: str) -> bool:
    return what == EDIT or (what.startswith(PICK) and what[len(PICK):].isidentifier())


def mark(conn, file_ids: list[int], what: str, on: bool = True) -> None:
    if not valid(what):
        raise ValueError("unknown kind of review")
    now = time.time()
    if on:
        conn.executemany("INSERT OR REPLACE INTO reviewed (file_id, what, at) VALUES (?,?,?)",
                         [(int(i), what, now) for i in file_ids])
    else:
        conn.executemany("DELETE FROM reviewed WHERE file_id=? AND what=?",
                         [(int(i), what) for i in file_ids])
    conn.commit()


def marks(conn, what: str | None = None) -> set:
    """The photos marked `what`, or every (photo, what) when no kind is given."""
    if what is not None:
        return {r[0] for r in conn.execute("SELECT file_id FROM reviewed WHERE what=?", (what,))}
    return {(r[0], r[1]) for r in conn.execute("SELECT file_id, what FROM reviewed")}


def of_groups(conn, groups: list[dict], category) -> dict:
    """Says of each group (as report.collect gives them) whether it is reviewed,
    in `g["reviewed"]`, and returns the count: groups there are to review and
    how many of them are done. `category(g)` names a group's category. Groups
    with nothing left in the folder, and the user's own, are not counted."""
    have = marks(conn)
    moved = {r[0] for r in conn.execute("SELECT from_path FROM moves")}
    total = done = 0
    for g in groups:
        cat = category(g)
        here = [m for m in g["members"] if m["rel_path"] not in moved]
        if cat in OWN or not here:
            g["reviewed"] = True
            continue
        g["reviewed"] = all((m["file_id"], PICK + cat) in have for m in here)
        total += 1
        done += g["reviewed"]
    return {"groups": total, "groups_done": done}


def adopt(conn, groups: list[dict], category) -> bool:
    """Before 0.4.23 "reviewed" was one mark for the whole folder, set when the
    Review tab was first opened. A folder that has it keeps what it says: every
    group it has now is marked, once."""
    from photofocus import db

    if db.get_option(conn, "reviewed") != "1":
        return False
    now = time.time()
    for g in groups:
        cat = category(g)
        if cat in OWN:
            continue
        conn.executemany("INSERT OR IGNORE INTO reviewed (file_id, what, at) VALUES (?,?,?)",
                         [(m["file_id"], PICK + cat, now) for m in g["members"]])
    db.set_option(conn, "reviewed", "adopted")   # commits
    return True


def place(conn) -> dict | None:
    from photofocus import db

    try:
        value = json.loads(db.get_option(conn, "place") or "null")
    except ValueError:
        return None
    if not isinstance(value, dict) or value.get("tab") not in TABS:
        return None
    # the photo's name, for saying where the folder was left
    row = conn.execute("SELECT rel_path FROM files WHERE id=?", (value.get("photo"),)).fetchone()
    value["photo_name"] = row[0].rsplit("/", 1)[-1] if row else None
    return value


def set_place(conn, value) -> dict:
    """Keep where the user is. Only what is known is kept, whatever is sent."""
    from photofocus import db

    if not isinstance(value, dict) or value.get("tab") not in TABS:
        raise ValueError("unknown place")
    word = lambda v: v if isinstance(v, str) and len(v) <= 40 else "all"  # noqa: E731
    number = lambda v: int(v) if isinstance(v, (int, float)) and not isinstance(v, bool) else None  # noqa: E731
    kept = {"tab": value["tab"], "filter": word(value.get("filter")), "type": word(value.get("type")),
            "show": word(value.get("show")), "group": number(value.get("group")),
            "photo": number(value.get("photo")), "editing": bool(value.get("editing")),
            "at": time.time()}
    db.set_option(conn, "place", json.dumps(kept))
    return kept
