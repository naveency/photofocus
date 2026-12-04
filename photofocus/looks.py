"""Looks and sync: one set of adjustments given to many photos at once.

A look is a named set of slider values ("Warm evening": warmth +20,
saturation +10). It carries only the settings that were ticked when it was
saved; applying it sets those on each photo and leaves the photo's other
settings as they are, so a look of colour can go over the exposure auto adjust
gave each photo. Leveling and rotation are never part of one: they are each
photo's own.

Sync is the same thing without a name: the chosen settings of one photo
copied to others.

A folder's looks are kept in that folder, with everything else about it: the
list is the option `looks` of its index. To use them on another shoot they are
exported to a file and imported there (`export`, `bring_in`). What a look did
to the photos is ordinary adjustments in the index, with the reason (topic
"look" in `reasons`: the look's name and values, and what each setting was
before; under `also`, what earlier looks set that this one left alone) and the
undo of the last looks and syncs applied, newest last (option `look_undo`, up
to `LEVELS` of them).

(Not to be confused with the index's `looks` table, which holds the brightness
figures of the cull stage.)"""

from __future__ import annotations

import json
import os
import uuid
from pathlib import Path

from photofocus import adjust, db

KEYS = tuple(k for k in adjust.DEFAULT if k not in adjust.OWN)   # what a look can carry
LIST = "looks"         # [{"id", "name", "values"}]
OPTION = "look_undo"   # [{"label": ..., "photos": {file_id: {"before", "applied", "reason"}}}], newest last
TOPIC = "look"
LEVELS = 20            # how many looks and syncs back "Undo look" goes
RECORDS = 20000        # and how many photos' records in all, so a huge folder's index stays small
FORMAT = "photofocus-looks"


# --- the list, kept in the folder's index ------------------------------------------

def _items(raw) -> list[dict]:
    out = []
    for i in raw if isinstance(raw, list) else []:
        if isinstance(i, dict) and str(i.get("name") or "").strip() and clean(i.get("values")):
            out.append({"id": str(i.get("id") or uuid.uuid4().hex[:12]),
                        "name": " ".join(str(i["name"]).split())[:60], "values": clean(i.get("values"))})
    return out


def _load(conn) -> list[dict]:
    try:
        return _items(json.loads(db.get_option(conn, LIST) or "[]"))
    except ValueError:
        return []


def _store(conn, items: list[dict]) -> None:
    db.set_option(conn, LIST, json.dumps(items) if items else None)


def clean(values: dict | None) -> dict:
    """The settings a look may carry, clamped to the sliders' ranges."""
    out = {}
    for key in KEYS:
        try:
            lo, hi = adjust.RANGES[key]
            out[key] = round(min(hi, max(lo, float((values or {})[key]))), 3)
        except (KeyError, TypeError, ValueError, AttributeError):
            pass
    return out


def listing(conn) -> list[dict]:
    return sorted(_load(conn), key=lambda i: i["name"].lower())


def get(conn, look_id: str) -> dict | None:
    return next((i for i in _load(conn) if i["id"] == look_id), None)


def save(conn, name: str, values: dict | None) -> dict:
    """Keep a look under this name; one of the same name is replaced."""
    name = " ".join(str(name or "").split())[:60]
    values = clean(values)
    if not name:
        raise ValueError("give the look a name")
    if not values:
        raise ValueError("tick at least one setting for the look to carry")
    items = _load(conn)
    old = next((i for i in items if i["name"].lower() == name.lower()), None)
    look = {"id": old["id"] if old else uuid.uuid4().hex[:12], "name": name, "values": values}
    _store(conn, [i for i in items if i is not old] + [look])
    return look


def remove(conn, look_id: str) -> None:
    _store(conn, [i for i in _load(conn) if i["id"] != look_id])


def export(conn, path) -> dict:
    """Write this folder's looks to a file that another folder can import."""
    items = listing(conn)
    if not items:
        raise ValueError("this folder has no looks to export")
    if not str(path or "").strip():
        raise ValueError("no file was chosen")
    path = Path(path)
    tmp = path.with_name(path.name + ".tmp")
    try:
        tmp.write_text(json.dumps({"format": FORMAT, "version": 1,
                                   "looks": [{"name": i["name"], "values": i["values"]} for i in items]}, indent=2),
                       encoding="utf-8")
        os.replace(tmp, path)
    except OSError as e:
        raise ValueError(f"the file could not be written there ({e.strerror or e})") from e
    return {"n": len(items), "path": str(path)}


def bring_in(conn, path) -> dict:
    """Add the looks of an exported file to this folder's. One of a name the
    folder has already replaces it. Returns {"added", "replaced", "names"}."""
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8-sig"))
    except (OSError, ValueError) as e:
        raise ValueError("that file could not be read as a file of looks") from e
    if not isinstance(data, dict) or data.get("format") != FORMAT:
        raise ValueError("that is not a file of looks exported from Photo Focus")
    found = _items(data.get("looks"))
    if not found:
        raise ValueError("that file has no looks in it")
    have = {i["name"].lower() for i in _load(conn)}
    added = replaced = 0
    for i in found:
        replaced += i["name"].lower() in have
        added += i["name"].lower() not in have
        have.add(i["name"].lower())
        save(conn, i["name"], i["values"])
    return {"added": added, "replaced": replaced, "names": [i["name"] for i in found]}


# --- what a look holds on a folder's photos ---------------------------------------

def _reasons(conn) -> dict[int, tuple[str, dict]]:
    out = {}
    try:
        rows = conn.execute("SELECT file_id, code, facts FROM reasons WHERE topic=?", (TOPIC,)).fetchall()
    except Exception:  # noqa: BLE001 - an index too old to have the table
        return out
    for r in rows:
        try:
            out[r["file_id"]] = (r["code"], json.loads(r["facts"] or "{}"))
        except ValueError:
            pass
    return out


def layers(code: str, facts: dict, current: dict) -> list[tuple[str, dict, dict]]:
    """A photo's recorded look, and the earlier ones under it, newest first:
    [(code, its facts, the settings of it the photo still has)]. One that
    holds nothing any more is left out."""
    out = []
    for c, f in [(code, facts)] + [(a.get("code") or "look", a) for a in facts.get("also") or []]:
        mine = {k: v for k, v in (f.get("values") or {}).items()
                if k in KEYS and abs(current.get(k, adjust.DEFAULT[k]) - v) < 1e-4}
        if mine:
            out.append((c, f, mine))
    return out


def held_of(facts: dict, current: dict) -> dict:
    """The settings the recorded looks set that the photo still has."""
    out: dict = {}
    for _code, _facts, mine in layers("", facts, current):
        for k, v in mine.items():
            out.setdefault(k, v)
    return out


def holding(conn, now: dict[int, dict] | None = None) -> dict[int, dict]:
    """{file_id: {setting: value}}: what a look or a sync set on each photo and
    the photo still has. A setting changed by hand since is the user's again."""
    now = adjust.load(conn) if now is None else now
    out = {}
    for fid, (_code, facts) in _reasons(conn).items():
        mine = held_of(facts, adjust.normalise(now.get(fid)))
        if mine:
            out[fid] = mine
    return out


def only(conn, now: dict[int, dict] | None = None) -> set[int]:
    """The photos whose adjustment is nothing but what a look set (and perhaps
    a quarter turn): not the user's own work on that photo, so auto adjust may
    still add to it."""
    now = adjust.load(conn) if now is None else now
    out = set()
    for fid, mine in holding(conn, now).items():
        adj = adjust.normalise(now.get(fid))
        if all(k in mine or k in adjust.FRAME or abs(adj[k] - adjust.DEFAULT[k]) < 1e-6 for k in adjust.DEFAULT):
            out.add(fid)
    return out


def labels(conn, now: dict[int, dict] | None = None) -> dict[int, str]:
    """{file_id: the name of the look it has, or "synced"} for the photos that
    still hold something a look or a sync set with a visible effect."""
    now = adjust.load(conn) if now is None else now
    reasons = _reasons(conn)
    out = {}
    for fid, (code, facts) in reasons.items():
        for c, f, mine in layers(code, facts, adjust.normalise(now.get(fid))):
            if any(abs(v - adjust.DEFAULT[k]) >= 1e-6 for k, v in mine.items()):
                out[fid] = f.get("name") or "look" if c == "look" else "synced"
                break   # the newest that shows
    return out


def by_hand(conn, file_id: int) -> list[str]:
    """The settings of one photo that the user set: not at rest, and not what
    auto adjust gave it. These are what saving a look or a sync starts with."""
    from photofocus import explain

    adj = adjust.normalise(adjust.load(conn).get(file_id))
    reasons = explain._load(conn, file_id)
    out = []
    for key in KEYS:
        if abs(adj[key] - adjust.DEFAULT[key]) < 1e-6:
            continue
        if key in explain.TONE and key in reasons and abs(adj[key] - reasons[key][1].get("value", 0.0)) < 1e-4:
            continue
        out.append(key)
    return out


# --- undo, and the undo of auto adjust -------------------------------------------

def _same(a: dict | None, b: dict | None) -> bool:
    return adjust.sig(adjust.normalise(a)) == adjust.sig(adjust.normalise(b))


def carry(rec: dict | None, old: dict | None, new: dict | None) -> bool:
    """A photo that an undo is kept for (`rec`: its adjustment before, and as
    applied) has been changed from `old` to `new` by something else that has
    an undo of its own. When the photo was still as applied, the record
    follows: the change counts as made before, so that each of the two can be
    undone without the other, in either order. True when it followed."""
    if rec is None or not _same(old, rec.get("applied")):
        return False
    o, n = adjust.normalise(old), adjust.normalise(new)
    moved = {k: n[k] for k in n if abs(n[k] - o[k]) > 1e-6}
    rec["applied"] = n
    rec["before"] = adjust.normalise(rec.get("before")) | moved
    return True


def carry_all(stack: list[dict], fid: int, old: dict | None, new: dict | None) -> None:
    """`carry` for every look in the undo list that holds this photo, newest
    first: each one's "applied" is the next one's "before", so the change
    counts as made before them all, for as far down as the photo is still
    what they left."""
    for entry in reversed(stack):
        rec = entry["photos"].get(fid)
        if rec is None:
            continue
        before = rec.get("before")
        if not carry(rec, old, new):
            return
        old, new = before, rec["before"]


def undoable(conn) -> list[dict]:
    """The looks and syncs that can be undone, newest last:
    [{"label", "photos": {file_id: record}}]."""
    try:
        held = json.loads(db.get_option(conn, OPTION) or "[]")
    except ValueError:
        return []
    out = []
    for entry in [held] if isinstance(held, dict) else held if isinstance(held, list) else []:
        try:
            out.append({"label": str(entry.get("label") or ""),
                        "photos": {int(k): v for k, v in (entry.get("photos") or {}).items()}})
        except (ValueError, AttributeError, TypeError):
            pass
    return out


def keep_undo(conn, stack: list[dict] | None) -> None:
    stack = [e for e in stack or [] if e.get("photos")][-LEVELS:]
    while len(stack) > 1 and sum(len(e["photos"]) for e in stack) > RECORDS:
        stack.pop(0)
    db.set_option(conn, OPTION, json.dumps(stack) if stack else None)


def _steps(conn) -> list[tuple[str, int]]:
    """[(label, photos it would put back)] for each undo that still has
    something to put back, the next one first: what pressing "Undo look"
    again and again would do."""
    now = dict(adjust.load(conn))
    out = []
    for entry in reversed(undoable(conn)):
        n = 0
        for fid, rec in entry["photos"].items():
            if _same(now.get(fid), rec.get("applied")):
                now[fid] = rec.get("before")
                n += 1
        if n:
            out.append((entry["label"], n))
    return out


def undo_view(conn) -> dict | None:
    """What "Undo look" would put back: {"label", "n"} (the photos that still
    have what was applied), and "more": how many earlier looks can be undone
    after it. None when there is nothing."""
    steps = _steps(conn)
    return {"label": steps[0][0], "n": steps[0][1], "more": len(steps) - 1} if steps else None


# --- applying ----------------------------------------------------------------------

def apply(conn, file_ids: list[int], values: dict | None, label: str, code: str = "look", **facts) -> dict:
    """Set these settings on each of the photos that is being kept, leaving
    their other settings alone. `label` is how the undo names it; `code` and
    `facts` are the reason kept with each photo ("look" with its name, "sync"
    with the photo it was copied from).

    Returns {"changed", "same", "photos": {file_id: adjustment or None}}."""
    from photofocus import auto, explain, fix

    values = clean(values)
    if not values:
        raise ValueError("no settings to apply")
    kept = {it["id"] for it in fix._candidates(conn)}
    now = adjust.load(conn)
    reasons = _reasons(conn)
    autos = auto._load(conn)
    stack, held = undoable(conn), {"label": label, "photos": {}}
    out, same = {}, 0
    for fid in dict.fromkeys(int(i) for i in file_ids):
        if fid not in kept:
            continue
        old = now.get(fid)
        base = adjust.normalise(old)
        new = adjust.normalise(base | values)
        out[fid] = None if adjust.is_default(new) else new
        if adjust.sig(new) == adjust.sig(base):
            same += 1
            continue
        if adjust.is_default(new):
            conn.execute("DELETE FROM adjust WHERE file_id=?", (fid,))
        else:
            conn.execute("INSERT OR REPLACE INTO adjust (file_id, params) VALUES (?,?)", (fid, json.dumps(new)))
        held["photos"][fid] = {"before": old, "applied": new, "reason": reasons.get(fid)}
        # What earlier looks set and this one leaves alone is still theirs.
        also = []
        for c, f, mine in (layers(*reasons[fid], base) if fid in reasons else []):
            keep = {k: v for k, v in mine.items() if k not in values}
            if keep:
                also.append({"code": c, "name": f.get("name"), "source": f.get("source"), "values": keep,
                             "before": {k: (f.get("before") or {}).get(k, adjust.DEFAULT[k]) for k in keep}})
        explain.record(conn, fid, TOPIC, code, **facts, values=values, before={k: base[k] for k in values},
                       also=also)
        carry(autos.get(fid), old, new)
    conn.commit()
    if held["photos"]:
        keep_undo(conn, stack + [held])
        db.set_option(conn, auto.OPTION, json.dumps(autos))
    return {"changed": len(held["photos"]), "same": same, "photos": out}


def undo(conn) -> dict:
    """Put back what the last look or sync changed: the newest in the undo
    list that still has something to put back (one whose photos have all been
    changed since is dropped on the way). A photo changed since keeps what it
    has. Returns {"label", "restored", "kept", "photos"}."""
    from photofocus import auto, explain

    stack, now = undoable(conn), adjust.load(conn)
    autos = auto._load(conn)
    held = {"label": "", "photos": {}}
    while stack:
        held = stack.pop()
        if any(_same(now.get(fid), rec.get("applied")) for fid, rec in held["photos"].items()):
            break
        held = {"label": "", "photos": {}}
    out, kept = {}, 0
    for fid, rec in held["photos"].items():
        if not _same(now.get(fid), rec.get("applied")):
            kept += 1
            continue
        before = adjust.normalise(rec.get("before"))
        if adjust.is_default(before):
            conn.execute("DELETE FROM adjust WHERE file_id=?", (fid,))
        else:
            conn.execute("INSERT OR REPLACE INTO adjust (file_id, params) VALUES (?,?)", (fid, json.dumps(before)))
        out[fid] = None if adjust.is_default(before) else before
        # The look it had before this one, if any, is its reason again.
        explain.forget(conn, TOPIC, [fid])
        if rec.get("reason"):
            code, facts = rec["reason"]
            explain.record(conn, fid, TOPIC, code, **facts)
        carry(autos.get(fid), now.get(fid), before)
    conn.commit()
    keep_undo(conn, stack)
    db.set_option(conn, auto.OPTION, json.dumps(autos))
    return {"label": held["label"], "restored": len(out), "kept": kept, "photos": out}
