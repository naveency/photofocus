"""Why the app decided what it did about a photo, in plain words.

Every stage that decides something about a photo records it here as a code and
the figures behind it (table `reasons`, one row per photo and topic):

  exact, near, scene, cross   which shot of a group is kept (grouping.py,
                              neardup.py, pick.py, scenes.py, library.py)
  flag                        worth a second look (cull.py)
  exposure, contrast, highlights, shadows, faces, angle
                              auto adjust (auto.py)
  wb, source                  how the copy is made (fix.py; also worked out
                              live for the panel, the same way)

This module is the only place those records become sentences, so the panel
beside a photo, the summaries, the hover text on the Review tab and the
WHY.txt files in _dupes and _rejected all say the same thing.

The words follow one rule: say what was done, the reason, and the figure
behind it, in terms a photographer uses. Brightness is given from 0 (black)
to 100 (white); a share of the picture as "a third", "a fifth"; exposure in
stops as "a third of a stop". No "luma", no "percentile", no "EV".

An index made before reasons were recorded has none: the panel then says
what it can from the groups and the adjustments, and the reasons appear after
the next scan or auto adjust."""

from __future__ import annotations

import json
import time
from pathlib import Path, PurePosixPath

GROUP_TOPICS = ("cross", "exact", "near", "scene")
TONE = ("exposure", "contrast", "highlights", "shadows", "faces", "angle")
ORDER = (*GROUP_TOPICS, "flag", "source", "wb", "hdr", *TONE)
WHY_NAME = "WHY.txt"   # written into _dupes and _rejected


# --- recording -----------------------------------------------------------------

def record(conn, file_id: int, topic: str, code: str, **facts) -> None:
    conn.execute("INSERT OR REPLACE INTO reasons (file_id, topic, code, facts, made_at) VALUES (?,?,?,?,?)",
                 (file_id, topic, code, json.dumps(facts, default=float), time.time()))


def forget(conn, topics, file_ids=None) -> None:
    """Drop the reasons of these topics, for every photo or for some."""
    topics = [topics] if isinstance(topics, str) else list(topics)
    marks = ",".join("?" * len(topics))
    if file_ids is None:
        conn.execute(f"DELETE FROM reasons WHERE topic IN ({marks})", topics)
    else:
        conn.executemany(f"DELETE FROM reasons WHERE topic IN ({marks}) AND file_id=?",
                         [(*topics, fid) for fid in file_ids])


def _load(conn, file_id: int) -> dict[str, tuple[str, dict]]:
    out = {}
    try:
        rows = conn.execute("SELECT topic, code, facts FROM reasons WHERE file_id=?", (file_id,)).fetchall()
    except Exception:  # noqa: BLE001 - an index too old to have the table
        return out
    for r in rows:
        try:
            out[r["topic"]] = (r["code"], json.loads(r["facts"] or "{}"))
        except ValueError:
            pass
    return out


# --- words ---------------------------------------------------------------------

def plural(n: int, one: str, many: str | None = None) -> str:
    return f"{n} {one if n == 1 else (many or one + 's')}"


def name(rel_path: str) -> str:
    return PurePosixPath(rel_path).stem


def level(v: float) -> str:
    """A brightness 0..1 as the 0-100 scale the help page explains."""
    return f"{round(max(0.0, min(1.0, v)) * 100)} of 100"


_SHARES = ((1 / 10, "a tenth"), (1 / 8, "an eighth"), (1 / 5, "a fifth"), (1 / 4, "a quarter"),
           (1 / 3, "a third"), (2 / 5, "two fifths"), (1 / 2, "half"), (3 / 5, "three fifths"),
           (2 / 3, "two thirds"), (3 / 4, "three quarters"), (4 / 5, "four fifths"), (9 / 10, "nine tenths"))


def share(x: float) -> str:
    """A share of the picture in words: "about a third"."""
    if x >= 0.95:
        return "nearly all"
    if x < 0.08:
        n = max(1, round(x * 100))
        return f"{n} in 100 parts"
    value, words = min(_SHARES, key=lambda s: abs(s[0] - x))
    return words if abs(value - x) < 0.01 else f"about {words}"


def stops(ev: float) -> str:
    a = abs(ev)
    if a < 0.15:
        return "very slightly"
    if a < 0.25:
        return "by a fifth of a stop"
    if a < 0.42:
        return "by about a third of a stop"
    if a < 0.58:
        return "by about half a stop"
    if a < 0.8:
        return "by about two thirds of a stop"
    if a < 1.15:
        return "by about a stop"
    return f"by about {a:.1f} stops"


def ev_text(ev: float) -> str:
    """Exposure as the editor's slider shows it, short: +0.3, -0.35."""
    s = f"{ev:+.2f}".rstrip("0").rstrip(".")
    return "0" if s in ("+0", "-0") else s


def slider(v: float) -> str:
    """Contrast, highlights, shadows as the editor shows them: -45, +30."""
    n = round(v * 100)
    return f"{n:+d}" if n else "0"


def _span(seconds: float | None) -> str:
    if seconds is None:
        return ""
    if seconds < 1.5:
        return " taken within a second"
    if seconds < 90:
        return f" taken within {round(seconds)} seconds"
    return f" taken within {round(seconds / 60)} minutes"


def _faces_line(faces: int, closed: int, unknown: int) -> str:
    """How the eyes are in a photo with faces, short."""
    if not faces:
        return "no faces in it"
    if closed:
        who = "one person has their eyes closed" if closed == 1 else f"{closed} people have their eyes closed"
        return f"{who} ({closed} of {faces} faces)"
    if unknown:
        return (f"eyes open on {faces - unknown} of {plural(faces, 'face')}; "
                f"{'one is' if unknown == 1 else f'{unknown} are'} too small or turned away to tell")
    return "the person's eyes are open" if faces == 1 else f"everyone's eyes are open ({faces} faces)"


# --- groups: which shot is kept --------------------------------------------------

def _lost_words(f: dict, winner: str) -> str:
    """Why one shot lost to `winner`, as the end of a sentence."""
    code = f.get("lost_on")
    if code == "darker":
        return (f"it is much darker than the others (about {round(f.get('luma_ratio', 0) * 100)} % of the "
                "brightest shot's brightness): the flash probably did not fire")
    if code == "blinked":
        c = f.get("closed", 1)
        if f.get("best_closed"):
            return (f"{'one more person has' if c == 1 else f'{c} more people have'} their eyes closed than in "
                    f"{winner}")
        return "someone blinked" if c == 1 else f"{c} people have their eyes closed"
    if code == "fewer_faces":
        return (f"fewer faces were found in it ({f.get('faces')} against {f.get('best_faces')}): "
                "someone turned away or was hidden")
    if code == "eyes_unclear":
        return "the eyes could not be read on every face (too small or turned away)"
    if code == "worse_faces":
        return "the faces came out worse overall (eyes closed, or a face missing)"
    if code == "less_sharp":
        r = f.get("sharp_ratio")
        what = "its faces are" if f.get("by_faces") else "it is"
        if r is not None and r < 0.75:
            return f"{what} less sharp (about {round(r * 100)} % of the sharpness of {winner})"
        return f"{what} a little less sharp than {winner}"
    if code == "smaller":
        return f"it is smaller than {winner}"
    return f"it is no different in any way the app can measure, and {winner} came first"


def _won_words(f: dict) -> str:
    """Why the kept shot won, as the end of a sentence."""
    if not f.get("faces"):
        return "there are no faces to judge, and it is the sharpest"
    faces, closed, unknown = f["faces"], f.get("closed", 0), f.get("unknown", 0)
    if closed:
        eyes = f"it has the fewest closed eyes ({closed} of {faces} faces)"
    elif unknown:
        eyes = (f"eyes are open on {faces - unknown} of {faces} faces (on "
                f"{'one' if unknown == 1 else unknown} the eyes are too small or turned away to tell)")
    else:
        eyes = "the person's eyes are open" if faces == 1 else f"everyone's eyes are open ({faces} faces)"
    if f.get("by") == "sharp":
        return f"{eyes}, and its faces are the sharpest"
    return eyes


_LOST_SHORT = {"darker": "much darker: the flash probably did not fire", "blinked": "more eyes closed",
               "fewer_faces": "a face missing or turned away", "eyes_unclear": "eyes that could not be read",
               "worse_faces": "faces worse overall", "less_sharp": "less sharp", "smaller": "smaller",
               "tie": "no different, taken later"}


def _others_words(others: list[dict], winner: str) -> str:
    """The shots set aside in favour of the kept one, gathered by reason."""
    if not others:
        return ""
    by: dict[str, list[str]] = {}
    for o in others:
        by.setdefault(o.get("lost_on") or "tie", []).append(o["name"])
    parts = []
    for code, names in by.items():
        shown = ", ".join(names[:3]) + (f" and {len(names) - 3} more" if len(names) > 3 else "")
        why = _LOST_SHORT.get(code, "")
        if code == "blinked" and len(names) == 1 and len(others) == 1:
            why = "someone blinked"
        parts.append(f"{shown} ({why})")
    return " Set aside: " + "; ".join(parts) + "."


def group_line(kind: str, f: dict) -> str:
    """The one line shown at the head of a group on the Review tab."""
    if kind in ("near", "scene") and f.get("winner"):
        shots, winner = f.get("shots", 0), f["winner"]
        what = "shots of the same scene" if kind == "scene" else "shots"
        head = f"{plural(shots, 'shot') if kind != 'scene' else str(shots) + ' ' + what}{_span(f.get('span'))}"
        if kind == "scene" and not f.get("set_aside"):
            return (f"{head}: different pictures of one moment, so all are kept. "
                    f"Suggested best: {winner}, because {_won_words(f)}.")
        why = _won_words(f)
        counts = []
        for code, words in (("blinked", "with eyes closed"), ("darker", "much darker"),
                            ("less_sharp", "less sharp"), ("fewer_faces", "with a face missing")):
            n = sum(1 for o in f.get("others", []) if o.get("lost_on") == code)
            if n:
                counts.append(f"{n} {words}")
        rest = f" The others: {', '.join(counts)}." if counts else ""
        return f"Best of {head}: {winner} is kept, because {why}.{rest}"
    if kind == "exact":
        return f"The same file {plural(f.get('copies', 2), 'time')}, byte for byte. {f.get('keeper', '')} is kept."
    if kind == "resized":
        return f"The same picture at different sizes or qualities. The largest, {f.get('keeper', '')}, is kept."
    if kind == "video":
        return f"The same video more than once. {f.get('keeper', '')} is kept (the largest)."
    if kind == "raw_jpeg":
        return "A RAW and the camera's JPEG of one shot: both are kept."
    if kind == "raw_jpeg_policy":
        return f"A RAW and the camera's JPEG of one shot: only the {f.get('keep', 'RAW')} is kept."
    if kind == "undecided":
        return "Shots that look alike. The best one is chosen when the scan finishes."
    return ""


def _exact_words(f: dict) -> str:
    why = f.get("why")
    return {"backup": "this one sits in a folder whose name suggests a backup or a copy",
            "copy_name": "this one's name looks like a copy (it has \"copy\" or a number in brackets in it)",
            "deeper": "this one is in a deeper subfolder",
            "longer": "this one has the longer name",
            }.get(why, "both are the same; the first by name is kept")


def _scan_said(topic: str, code: str, f: dict) -> tuple[str, bool]:
    """(what the scan decided about a photo in a group, whether it kept it)."""
    winner = f.get("winner", "")
    shots, span = f.get("shots", 0), _span(f.get("span"))
    if topic == "cross":
        return f"Set aside: an identical copy of this file is kept in another folder, {f.get('kept_in')}.", False
    if topic == "exact":
        if code == "keep":
            return (f"Kept: this file is in the folder {plural(f.get('copies', 2), 'time')}, byte for byte, "
                    "and this copy has the plainest name and place."), True
        return (f"Set aside: an identical copy of {f.get('keeper')}, which is kept. As the two are the same, "
                f"{_exact_words(f)}."), False
    if code in ("resized_keep", "video_keep"):
        thing = "video" if code.startswith("video") else "picture"
        return f"Kept: the same {thing} is in the folder more than once, and this is the largest.", True
    if code in ("resized_copy", "video_copy"):
        thing = "video" if code.startswith("video") else "picture"
        mp = (f" ({f['keeper_mp']} against {f['mp']} megapixels)" if f.get("mp") and f.get("keeper_mp") else "")
        return f"Set aside: the same {thing} as {f.get('keeper')}, which is larger{mp}.", False
    if code == "raw_jpeg":
        return "Kept: the RAW and the camera's JPEG of one shot are both kept.", True
    if code == "raw_jpeg_policy":
        return f"The RAW and the camera's JPEG of one shot: only the {f.get('keep', 'RAW')} is kept.", True
    scene = topic == "scene"
    of = "shots of the same scene" if scene else "shots"
    if code == "best":
        if scene and not f.get("set_aside"):
            return (f"Suggested as the best of {shots} {of}{span}, because {_won_words(f)}. These are different "
                    "pictures of one moment, not copies, so all of them are kept."), True
        return (f"Kept as the best of {shots} {of}{span}: {_won_words(f)}."
                + _others_words(f.get("others", []), winner or "the kept shot")), True
    if scene and not f.get("set_aside"):
        return (f"Kept: one of {shots} {of}{span}. {winner} is suggested as the best; this one is less good "
                f"because {_lost_words(f, winner)}. Nothing in a same-scene group is set aside unless you "
                "choose to."), True
    return (f"Set aside: one of {shots} {of}{span}, and {winner} was kept instead, because "
            f"{_lost_words(f, winner)}."), False


def _group_sentence(topic: str, code: str, f: dict, role: str, by_hand: bool) -> tuple[str, str]:
    """(sentence, short hover text) for a photo's place in a group, as it
    stands now: a pick made by hand overrules the scan, and both are said."""
    said, scan_kept = _scan_said(topic, code, f)
    kept = role != "move"
    body = said.split(": ", 1)[-1] if said.startswith(("Kept", "Set aside")) else said
    if kept and not scan_kept:
        said = ("You chose to keep this one. " if by_hand else "Kept. ") + "The scan had set it aside: " + body
    elif scan_kept and not kept:
        said = ("You set this one aside. " if by_hand else "Set aside. ") + "The scan had kept it: " + body
    elif by_hand and not kept:
        said = "You set this one aside, as the scan had: " + body
    elif by_hand:
        said = said + " You chose the same."
    return said, said


# --- worth a second look ---------------------------------------------------------

def flag_sentence(code: str, f: dict) -> str:
    if code == "blurry":
        r = f.get("ratio")
        tail = (f" It has about {round(r * 100)} % of the fine detail of a typical photo in this folder."
                if r is not None else "")
        return ("Pointed out as possibly blurry: it is much less sharp than the rest of this folder." + tail
                + " A missed focus or a moving camera looks like this; so can a soft background or a plain wall. "
                "Only a suggestion: it is kept unless you set it aside.")
    if code == "dark":
        return (f"Pointed out as nearly black: its average brightness is {level(f.get('mean', 0))}"
                + (f", and {share(f['dark'])} of it is black" if f.get("dark") else "")
                + ". Possibly taken by accident. Only a suggestion: it is kept unless you set it aside.")
    if code == "bright":
        return (f"Pointed out as blown out: {share(f.get('bright', 0))} of the picture is pure white. "
                "Only a suggestion: it is kept unless you set it aside.")
    if code == "blank":
        return ("Pointed out as blank: its brightness hardly changes across the frame (a lens cap, a pocket, a "
                "plain surface). Only a suggestion: it is kept unless you set it aside.")
    if code == "screenshot":
        return ("Pointed out as a screenshot or a graphic: "
                + ("its name says so." if f.get("by") == "name" else "it is a PNG with no camera recorded.")
                + " Only a suggestion: it is kept unless you set it aside.")
    if code == "short":
        return (f"Pointed out as a very short video ({f.get('seconds', 0):.1f} seconds): possibly recorded by "
                "accident. Only a suggestion: it is kept unless you set it aside.")
    return ""


# --- tone (auto adjust) ----------------------------------------------------------

def _scene_words(f: dict, value: str, unit_own: str) -> str:
    """How the scene's shared value relates to this photo's own."""
    n = f.get("scene_n", 1)
    if n < 2 or not f.get("from_scene") or "scene_value" in f:   # the last is said by tone_sentence
        return ""
    own = f.get("own", 0.0)
    if f.get("burst_n"):   # shadows and faces: shared by the frames of a burst only (auto.run)
        n = f["burst_n"]
        if abs(own) < 1e-6:
            return (f" This photo got none on its own (no face in shade was found in it); it shares the value of "
                    f"the {n} shots taken within seconds of each other, so they match.")
        if abs(f.get("value", 0.0)) < 1e-6:
            return (f" On its own it would have got {unit_own}, but the {n} shots taken within seconds of each "
                    "other mostly needed none, and they are kept alike.")
        return (f" On its own it would have got {unit_own}; it has the middle value of the {n} shots taken "
                "within seconds of each other instead, so they match.")
    if abs(own) < 1e-6:
        return (f" This photo needed none on its own; it shares the value of the {n} shots of its scene "
                "(taken within a minute and a half of each other), so they match.")
    if abs(f.get("value", 0.0)) < 1e-6:
        return (f" On its own it would have got {unit_own}, but most of the {n} shots of its scene needed "
                "none, and shots taken together are kept alike.")
    return (f" On its own it would have got {unit_own}; it has the middle value of the {n} shots of its "
            "scene instead, so they match.")


def tone_sentence(topic: str, code: str, f: dict) -> tuple[str, bool]:
    """(sentence, whether anything was changed) for one auto adjust decision."""
    text, did = _tone_sentence(topic, code, f)
    if topic == "exposure" and "scene_value" in f and f.get("faces") is not None:
        # Its scene's exposure was held back for this photo's own faces (auto._for_faces).
        sv, v, faces = f["scene_value"], f.get("value", 0.0), level(f["faces"])
        if sv < 0:
            text += (f" The other shots of its scene were darkened {stops(sv)}; this one was not, "
                     f"because its faces ({faces}) would get too dark.")
        elif abs(v) < 1e-6:
            text += (f" The other shots of its scene were brightened {stops(sv)}; this one was not, "
                     f"because its faces ({faces}) are already well lit.")
        else:
            text += (f" The other shots of its scene were brightened {stops(sv)}; this one less, "
                     f"so its faces ({faces}) are not lifted past well lit.")
    return text, did


def _tone_sentence(topic: str, code: str, f: dict) -> tuple[str, bool]:
    v = f.get("value", 0.0)
    changed = abs(v) >= 1e-6
    if changed and topic != "angle" and abs(f.get("own", v)) < 1e-6:
        # Nothing of its own: the value is its scene's, and that is the whole reason.
        shown = ev_text(v) if topic == "exposure" else slider(v)
        return f"{topic.capitalize()} {shown}." + _scene_words(f, shown, "0"), True
    if not changed and topic != "angle" and abs(f.get("own", 0.0)) >= 1e-6:
        # It needed some on its own, but its scene did not: the scene's reason is the one that counts.
        own = ev_text(f["own"]) if topic == "exposure" else slider(f["own"])
        return f"{topic.capitalize()} left alone." + _scene_words(f, "0", own), False
    if topic == "exposure":
        own = ev_text(f.get("own", 0.0))
        mid = level(f["mid"]) if "mid" in f else None
        faces = f.get("faces")
        if changed:
            up = v > 0
            head = f"Exposure {ev_text(v)}: {'brightened' if up else 'darkened'} {stops(v)}."
            if code == "backlit" and up:
                top = f.get("top", faces)
                why = (" The faces are in shade against a lighter background"
                       + (f" (the lightest face at {level(top)}, a typical spot at {mid})" if top is not None and mid else "")
                       + ": brightened for the faces, with bright areas held down so the background stays as it was.")
            elif code == "dark" or (up and code not in ("bright",)):
                why = (f" The picture was dark overall (a typical spot at {mid}; about 40 looks normal)." if mid else "")
                held = []
                if f.get("halved"):
                    held.append("lamps or windows in it are already bright")
                if f.get("faces_capped") and faces is not None:
                    held.append(f"the faces, at {level(faces)}, are not lifted past well lit")
                if f.get("capped"):
                    held.append("two thirds of a stop is the most auto adjust ever brightens")
                if held:
                    why += " Held back: " + "; ".join(held) + "."
            elif code == "bright" or not up:
                why = (" The picture was very bright overall"
                       + (f" (a typical spot at {mid})" if mid else "") + ", with parts gone pure white.")
            else:
                why = ""
            return head + why + _scene_words(f, ev_text(v), own), True
        if code == "dark_faces_lit":
            return (f"Exposure left alone: the picture is dark overall ({mid}), but the faces are already well lit "
                    f"({level(faces or 0)}). Dark clothes or a dark room are not a reason to brighten.") + \
                _scene_words(f, "0", own), False
        if code == "bright_faces":
            return (f"Exposure left alone: the picture is bright overall, but the faces ({level(faces or 0)}) "
                    "would get too dark.") + _scene_words(f, "0", own), False
        if code == "small":
            return "Exposure left alone: the change it would need is too small to notice." + \
                _scene_words(f, "0", own), False
        return (f"Exposure left alone: the picture is neither dark nor bright enough to need it (a typical spot "
                f"at {mid}; below 30 it is brightened, above 66 darkened)." if mid
                else "Exposure left alone: the brightness is already normal.") + _scene_words(f, "0", own), False
    if topic == "contrast":
        if changed:
            low, high = f.get("low"), f.get("high")
            span = f" (its darkest parts at {round(low * 100)} and brightest at {round(high * 100)} of 100)" \
                if low is not None and high is not None else ""
            return (f"Contrast {slider(v)}: the picture was flat, with its darkest and brightest parts close together"
                    f"{span}.") + _scene_words(f, slider(v), slider(f.get("own", 0.0))), True
        return "Contrast left alone: there is already a full range from dark to light." + \
            _scene_words(f, "0", slider(f.get("own", 0.0))), False
    if topic == "highlights":
        sh = f.get("share")
        if changed and code == "backlit":
            return (f"Highlights {slider(v)}: the exposure was raised for faces in shade; bright areas are brought "
                    "down to match, so the background stays as it was.") + \
                _scene_words(f, slider(v), slider(f.get("own", 0.0))), True
        if changed:
            what = (f"{share(sh)} of the picture is bright surroundings (a window, a white wall, a lamp or a screen)"
                    if sh is not None else "a large part of the picture is bright")
            tail = " and had gone nearly white" if (f.get("top") or 0) >= 0.95 else " and close to white"
            return (f"Highlights {slider(v)}: {what}{tail}. Brought down so detail shows there again.") + \
                _scene_words(f, slider(v), slider(f.get("own", 0.0))), True
        if code == "not_white":
            return ("Highlights left alone: much of the picture is light, but nothing in it reaches white, so "
                    "bringing it down would only make it greyer.") + \
                _scene_words(f, "0", slider(f.get("own", 0.0))), False
        return "Highlights left alone: little of the picture is bright enough to need it." + \
            _scene_words(f, "0", slider(f.get("own", 0.0))), False
    if topic == "shadows":
        if changed:
            fl = f.get("face")
            return ((f"Shadows {slider(v)}: the faces were in shade ({level(fl)} after the exposure change; about "
                     "40 looks well lit). The dark areas around them are lifted; dark clothes stay dark.")
                    if fl is not None else f"Shadows {slider(v)}: the dark areas are lifted.") + \
                _scene_words(f, slider(v), slider(f.get("own", 0.0))), True
        if code == "faces_lit" and f.get("face", 1) < 0.40:
            return (f"Shadows left alone: the faces are nearly well lit ({level(f['face'])}; about 40 is well lit), "
                    "too close to be worth lifting." + _scene_words(f, "0", slider(f.get("own", 0.0)))), False
        if code == "faces_lit":
            return (f"Shadows left alone: the faces are already well lit ({level(f.get('face', 0))})."
                    + _scene_words(f, "0", slider(f.get("own", 0.0)))), False
        return ("Shadows left alone: there are no faces in shade, and dark clothes and rooms are meant to stay dark."
                + _scene_words(f, "0", slider(f.get("own", 0.0)))), False
    if topic == "faces":
        fl = f.get("face")
        if changed:
            return ((f"Faces {slider(v)}: the faces were still in shade ({level(fl)} with the other changes; about "
                     "40 looks well lit). Only the people's faces and bare skin are brightened, so the rest of the picture stays as it is.")
                    if fl is not None else f"Faces {slider(v)}: the people's faces and bare skin are brightened.") + \
                _scene_words(f, slider(v), slider(f.get("own", 0.0))), True
        if code == "lit" and fl is not None:
            return (f"Faces left alone: the lightest face is lit well enough ({level(fl)})."
                    + _scene_words(f, "0", slider(f.get("own", 0.0)))), False
        return "Faces left alone: no faces were found." + _scene_words(f, "0", slider(f.get("own", 0.0))), False
    if topic == "angle":
        if code == "kept" and f.get("basis") == "cropped":
            return ("Leveling left as it was: the photo is cropped, and turning it now would move what the crop "
                    "holds."), False
        if code == "kept":
            return "", False   # leveled before auto adjust: said by what leveled it
        if changed:
            by = {"upright": "the upright lines in it (walls, door frames, posts)",
                  "level": "the lines across it (a horizon, a table edge)",
                  "both": "both the upright lines and the lines across it",
                  "people": "the people standing in it"}.get(f.get("basis"), "the lines in it")
            way = "clockwise" if v > 0 else "anticlockwise"
            return (f"Turned {abs(v):.1f}° {way} to level it, judged from {by}. The edges are trimmed a little."), True
        if f.get("basis") == "level_already":
            return "Not turned: it leans by less than is worth turning.", False
        if f.get("basis") == "faces":
            return ("Not turned: it leans a little, but turning it would trim into a face "
                    "near the edge."), False
        return "Not turned: nothing in it is clear enough to level by.", False
    return "", False


# --- colour and the RAW source --------------------------------------------------

def _pct_change(log_gain: float) -> int:
    import math
    return round((math.exp(log_gain) - 1) * 100)


def wb_sentence(code: str, f: dict) -> tuple[str, bool]:
    if code == "mono":
        return "Colour left as shot: it is black and white.", False
    if code == "unjudged":
        return ("Colour left as shot: the colour of the light could not be judged (too dark, too bright, or too "
                "little colour in it)."), False
    if code == "neutral":
        if f.get("skin_hold") is not None:
            return ("Colour left as shot: the faces look natural in the camera's colour, so the change the "
                    "picture seemed to need was held back, as it would have pulled them grey."), False
        return "Colour left as shot: the camera's white balance was already right.", False
    if code == "developed":
        return ("White balance worked out from the sensor data, as this RAW is converted by the app itself."), True
    r, b = f.get("r", 0.0), f.get("b", 0.0)
    warm = r - b
    pr, pb = _pct_change(r), _pct_change(b)
    size = lambda x: "a touch" if abs(x) < 0.05 else "a little" if abs(x) < 0.12 else "clearly"   # noqa: E731
    if abs(warm) >= 0.02:
        what = (f"made {size(warm)} warmer (it was on the blue side)" if warm > 0
                else f"made {size(warm)} cooler (it was on the yellow side)")
    else:
        what = f"made {size(r + b)} " + ("less green" if r + b > 0 else "less pink")
    figures = f" Red {pr:+d} %, blue {pb:+d} %." if pr or pb else ""
    if f.get("auto_wb"):
        how = (" The camera was on automatic white balance; its choice is trusted, so this goes only part of "
               "the way.")
    else:
        setting = f.get("wb_mode") or "a fixed white balance"
        if f.get("by") == "measured":
            how = (f" The camera was set to {setting}, but it also measured the light itself: that measurement "
                   "is used in place of the setting.")
        elif f.get("by") == "daylight":
            how = (f" The camera was set to {setting}; the colour of the light was judged from the picture "
                   "instead, and kept between the camera's Daylight and Shade settings, as this was taken by "
                   "daylight.")
        elif f.get("by") == "line":
            how = (f" The camera was set to {setting}; the colour of the light was judged from the picture "
                   "instead, and kept to light the camera's own settings cover, from Tungsten to Shade.")
        else:
            how = f" The camera was set to {setting}; the colour of the light was judged from the picture instead."
    if f.get("jpeg"):
        how += " A JPEG can only be nudged, so large corrections are held back."
    scene = (f" Evened out with the other {plural(f['scene_n'] - 1, 'photo')} of this scene, so they match."
             if f.get("scene_n", 1) >= 2 else "")
    if f.get("skin_hold") is not None:
        whose = ("the faces in it look" if f.get("skin_faces")
                 else "the faces in the other photos of this scene look")
        scene += (f" Only {round(f['skin_hold'] * 100)} % of the change the picture seemed to need: {whose} "
                  "natural in the camera's colour, and more would pull them grey.")
    return f"Colour {what}.{figures}{how}{scene}", True


HDR_SENTENCE = ("Taken in HDR by the phone: what it shows brighter than white on an HDR screen (lamps, sky, "
                "sunlight) is kept in the copy, corrected or not.")


def engine_words(code: str, f: dict) -> str:
    """Why RawTherapee converts this RAW: the end of "because ..."."""
    if code == "exposure":
        return (f"the exposure is changed {stops(f.get('ev', 0.0))}: the camera's JPEG would show noise and "
                "banding when stretched that far")
    if code == "darken_blown":
        return (f"it is darkened and {share(f.get('blown', 0.0))} of the camera's JPEG had gone pure white; "
                "the sensor data still holds detail there")
    if code == "highlights_blown":
        return (f"bright areas are brought down (Highlights {slider(f.get('hl', 0.0))}) and "
                f"{share(f.get('blown', 0.0))} of the camera's JPEG had gone pure white: that detail is only in "
                "the sensor data")
    if code == "wb":
        return "the colour is changed a long way, further than a JPEG takes cleanly"
    return "it needs a large correction"


def engine_short(code: str, f: dict) -> str:
    """The same, short, for the editor's note under the picture."""
    return {"exposure": f"exposure changed {stops(f.get('ev', 0.0))}",
            "darken_blown": "darkened, with blown highlights to bring back",
            "highlights_blown": "bright areas brought down, with blown highlights to bring back",
            "wb": "large white balance correction"}.get(code, "a large correction")


def source_sentence(code: str, f: dict) -> tuple[str, bool]:
    if code == "engine_auto":
        return ("Developed from the RAW's sensor data by RawTherapee, because "
                f"{engine_words(f.get('why', ''), f)}."), True
    if code == "engine_own":
        return "Developed from the RAW's sensor data by RawTherapee, as you chose for this photo.", True
    if code == "engine_folder":
        return "Developed from the RAW's sensor data by RawTherapee: the choice for this whole folder.", True
    if code == "camera_auto":
        return ("Made from the camera's own picture inside the RAW: it is changed too little to need the sensor "
                "data (used from half a stop of exposure, a large colour change, or bright areas brought down "
                "where the picture has gone pure white)."), False
    if code == "camera_own":
        return "Made from the camera's own picture inside the RAW, as you chose for this photo.", False
    if code == "camera_missing":
        return ("Made from the camera's own picture inside the RAW: developing from the sensor data was chosen, "
                "but RawTherapee is not installed."), False
    if code == "develop":
        return ("This RAW has no full-size picture from the camera inside, so it is converted by the app's own "
                "simple converter."), True
    return ("Made from the camera's own picture inside the RAW (the folder's choice): quick, with the camera's "
            "colour and noise reduction."), False


# --- one photo -------------------------------------------------------------------

_HELP = {"cross": "picks", "exact": "picks", "near": "picks", "scene": "scenes", "flag": "flags",
         "source": "raw", "wb": "colour", "hdr": "hdr", "look": "looks", "exposure": "tone", "contrast": "tone", "highlights": "tone",
         "shadows": "tone", "faces": "tone", "angle": "level"}
_TOPIC_LABEL = {"cross": "Kept or set aside", "exact": "Kept or set aside", "near": "Kept or set aside",
                "scene": "Same scene", "flag": "Second look", "source": "From the RAW", "wb": "Colour", "hdr": "HDR",
                "look": "Look",
                "exposure": "Exposure", "contrast": "Contrast", "highlights": "Highlights",
                "shadows": "Shadows", "faces": "Faces", "angle": "Level"}
_ADJ_LABEL = {"amount": "White balance correction", "temp": "Warmth", "tint": "Tint", "exposure": "Exposure",
              "contrast": "Contrast", "highlights": "Highlights", "shadows": "Shadows",
              "faces": "Faces", "saturation": "Saturation", "angle": "Level", "turn": "Rotation",
              "flip": "Mirror"}


def _adj_text(key: str, v: float) -> str:
    if key == "amount":
        return f"{round(v * 100)} %"
    if key == "exposure":
        return ev_text(v)
    if key == "angle":
        return f"{v:+.1f}°"
    if key == "turn":
        return ["", "a quarter turn right", "upside down", "a quarter turn left"][int(v) % 4]
    return slider(v)


def crop_sentence(adj: dict) -> str:
    """'You cropped it: 72 % of the picture is kept (cut 10 % from the left and 20 % from the top).'"""
    cut = [(adj.get(k, 0.0), side) for k, side in zip(("crop_l", "crop_t", "crop_r", "crop_b"),
                                                       ("the left", "the top", "the right", "the bottom"))]
    kept = (1 - cut[0][0] - cut[2][0]) * (1 - cut[1][0] - cut[3][0])
    parts = [f"{max(1, round(v * 100))} % from {side}" for v, side in cut if v >= 1e-6]
    listed = parts[0] if len(parts) == 1 else ", ".join(parts[:-1]) + " and " + parts[-1]
    return f"You cropped it: {round(kept * 100)} % of the picture is kept (cut {listed})."


def look_words(values: dict) -> str:
    """'Warmth +20, Contrast +10 and Saturation -15' for a look's settings."""
    parts = [f"{_ADJ_LABEL.get(k, k)} {_adj_text(k, v)}" for k, v in values.items()]
    return parts[0] if len(parts) == 1 else ", ".join(parts[:-1]) + " and " + parts[-1]


def look_sentence(code: str, f: dict, held: dict) -> str:
    """What a look, or a sync from another photo, set on this one and it still has."""
    words = look_words(held)
    if code == "sync":
        return f"Copied from {f.get('source') or 'another photo'}: {words}."
    return f"The look \"{f.get('name') or 'unnamed'}\" set {words}."


def _roles(conn, file_id: int) -> list[dict]:
    return [dict(r) for r in conn.execute(
        "SELECT g.id, g.kind, gm.role FROM group_members gm JOIN groups g ON g.id=gm.group_id "
        "WHERE gm.file_id=?", (file_id,))]


def for_file(conn, root: Path | None, file_id: int, live: bool = True) -> dict:
    """Everything decided about one photo, as a list of items in the order the
    panel shows them: {topic, label, text, did (something was changed or
    decided), help (section of the help page), act (what its button does)}.

    With `live`, how the copy is made (colour and RAW source) is worked out now,
    as the editor does; that needs the photo's scene and can take a moment the
    first time."""
    from photofocus import adjust

    f = conn.execute("SELECT id, rel_path, kind FROM files WHERE id=?", (file_id,)).fetchone()
    if f is None:
        return {"items": [], "known": False}
    reasons = _load(conn, file_id)
    roles = _roles(conn, file_id)
    hand = conn.execute("SELECT role FROM decisions WHERE file_id=?", (file_id,)).fetchone()
    by_hand = hand is not None
    role = "move" if any(r["role"] == "move" for r in roles) else "keeper"
    items: list[dict] = []

    def add(topic, text, did, act=None, label=None):
        items.append({"topic": topic, "label": label or _TOPIC_LABEL.get(topic, topic), "text": text,
                      "did": did, "help": _HELP.get(topic, "picks"), "act": act})

    pick_act = ({"do": "keep"} if role == "move" else {"do": "aside"})
    kinds = {r["kind"] for r in roles}
    told = False
    for topic in GROUP_TOPICS:
        if topic not in reasons:
            continue
        kind_now = {"near": {"near", "raw_jpeg"}}.get(topic, {topic})
        if not kinds & kind_now:
            continue   # the groups changed since (a rescan with other settings); not true any more
        code, facts = reasons[topic]
        text, _ = _group_sentence(topic, code, facts, role, by_hand)
        acts = [pick_act] + ([{"do": "auto_pick"}] if by_hand else [])
        add(topic, text, True, acts)
        told = True
    if not told:
        if by_hand and hand["role"] == "move":
            add("near", "You set this one aside by hand.", True, [{"do": "keep"}, {"do": "auto_pick"}],
                label="Kept or set aside")
        elif by_hand:
            add("near", "You chose to keep this one.", True, [{"do": "aside"}, {"do": "auto_pick"}],
                label="Kept or set aside")
        elif roles and any(r["kind"] in ("near", "exact", "scene", "cross") for r in roles):
            reason = conn.execute(
                "SELECT g.reason FROM groups g JOIN group_members gm ON gm.group_id=g.id WHERE gm.file_id=? "
                "AND g.kind IN ('near','exact','scene','cross')", (file_id,)).fetchone()
            add("near", ("Set aside. " if role == "move" else "Kept. ") + (reason["reason"] or "")
                + " (Scan again for the full reason.)", True, [pick_act])
        elif f["kind"] != "video":
            add("near", "Kept: nothing else in the folder looks like it.", False, None)
    if f["kind"] == "video":
        from photofocus import neardup
        if file_id in neardup.companion_videos(conn):
            add("near", "The moving part of a Live Photo: it goes wherever its still photo goes.", False)
    if "flag" in reasons and "cull" in kinds:
        code, facts = reasons["flag"]
        add("flag", flag_sentence(code, facts), True, [pick_act])

    if role == "move" or f["kind"] == "video":
        return {"items": items, "known": True, "role": role, "by_hand": by_hand}

    # How the copy is made: the RAW source and the colour.
    adj = adjust.load(conn).get(file_id)
    current = adjust.normalise(adj) if adj else dict(adjust.DEFAULT)
    told_wb: set = set()
    # What a look (or a sync from another photo) set and the photo still has.
    from photofocus import looks
    look_code, look_facts = reasons.get("look", ("", {}))
    by_look = {k: v for k, v in looks.held_of(look_facts, current).items()
               if abs(v - adjust.DEFAULT[k]) >= 1e-6}
    if live and root is not None:
        try:
            for topic, code, facts in copy_reasons(conn, root, file_id, current):
                if topic == "source":
                    text, did = source_sentence(code, facts)
                    act = ([{"do": "source", "to": ""}] if code in ("engine_own", "camera_own")
                           else [{"do": "source", "to": "camera"}] if code in ("engine_auto", "engine_folder")
                           else None)
                else:
                    text, did = wb_sentence(code, facts)
                    act = [{"do": "set", "key": "amount", "to": 0.0}] if code == "corrected" else None
                    if abs(current.get("amount", 1.0) - 1.0) > 1e-6 and code == "corrected" and "amount" not in by_look:
                        text += f" You set the correction to {round(current['amount'] * 100)} %."
                        act = [{"do": "set", "key": "amount", "to": 1.0}]
                    told_wb.add("amount")
                add(topic, text, did, act)
        except Exception:  # noqa: BLE001 - the panel says what it can
            pass
        from photofocus import hdr
        if f["kind"] == "image" and hdr.carried(root / f["rel_path"]):
            add("hdr", HDR_SENTENCE, False)

    # Tone: auto adjust's reasons, where the slider still holds what it set.
    explained = set(told_wb) - set(by_look)
    for code, facts, mine in looks.layers(look_code, look_facts, current):   # the newest look first
        mine = {k: v for k, v in mine.items() if k in by_look and k not in explained}
        if mine:
            before = facts.get("before") or {}
            add("look", look_sentence(code, facts, mine), True,
                [{"do": "set_many", "to": {k: before.get(k, adjust.DEFAULT[k]) for k in mine}}])
            explained |= set(mine)
    for topic in TONE:
        if topic not in reasons or topic in by_look:
            continue
        code, facts = reasons[topic]
        if abs(current.get(topic, 0.0) - facts.get("value", 0.0)) > 1e-4:
            continue   # changed by hand since
        text, did = tone_sentence(topic, code, facts)
        if not text:
            continue
        explained.add(topic)
        before = facts.get("before", adjust.DEFAULT[topic])
        add(topic, text, did, [{"do": "set", "key": topic, "to": before}] if did else None)
    # What the user set themselves.
    for key, default in adjust.DEFAULT.items():
        v = current.get(key, default)
        if key in explained or key in adjust.CROP or abs(v - default) < 1e-6:
            continue
        text = ("You mirrored it left to right." if key == "flip"
                else f"You set {_ADJ_LABEL.get(key, key)} to {_adj_text(key, v)}.")
        add("you", text, True, [{"do": "set", "key": key, "to": default}], label="By you")
    if adjust.cropped(current):
        add("you", crop_sentence(current), True, [{"do": "set_many", "to": {k: 0.0 for k in adjust.CROP}}],
            label="By you")
    return {"items": items, "known": True, "role": role, "by_hand": by_hand}


def copy_reasons(conn, root: Path, file_id: int, adj: dict) -> list[tuple[str, str, dict]]:
    """How a kept photo's copy is made, with this adjustment: [(topic, code,
    facts)] for the RAW source and the colour. Worked out the way fix.py
    works it out, from the photo's scene."""
    from photofocus import fix

    found = fix.scene_item(conn, root, file_id)
    if found is None:
        return []
    it = found[0]
    out = []
    if it["kind"] == "raw":
        out.append(("source", *fix.source_reason(conn, it, adj)))
    out.append(("wb", *fix.wb_reason(it, adj)))
    return out


def short(conn, file_id: int) -> str:
    """One line for hovering over a photo in a group: why it is kept or set aside."""
    reasons = _load(conn, file_id)
    roles = _roles(conn, file_id)
    role = "move" if any(r["role"] == "move" for r in roles) else "keeper"
    by_hand = conn.execute("SELECT 1 FROM decisions WHERE file_id=?", (file_id,)).fetchone() is not None
    kinds = {r["kind"] for r in roles}
    for topic in GROUP_TOPICS:
        if topic in reasons and kinds & ({"near", "raw_jpeg"} if topic == "near" else {topic}):
            code, facts = reasons[topic]
            return _group_sentence(topic, code, facts, role, by_hand)[1]
    if "flag" in reasons and "cull" in kinds:
        return flag_sentence(*reasons["flag"])
    if by_hand:
        return "You set this one aside by hand." if role == "move" else "You chose to keep this one."
    return ""


# --- summaries ---------------------------------------------------------------------

def _rows(conn, topics) -> list:
    marks = ",".join("?" * len(topics))
    try:
        return conn.execute(f"SELECT r.file_id, r.topic, r.code, r.facts FROM reasons r WHERE r.topic IN ({marks})",
                            list(topics)).fetchall()
    except Exception:  # noqa: BLE001 - an index too old to have the table
        return []


def scan_summary(conn) -> list[dict]:
    """What the scan decided, in lines that each name the photos they are about:
    [{text, ids, sub}]. A line with `sub` belongs under the one before it."""
    roles: dict[int, str] = {}
    for r in conn.execute("SELECT file_id, role FROM group_members"):
        if r["role"] == "move" or r["file_id"] not in roles:
            roles[r["file_id"]] = r["role"]
    lines = []
    rows = _rows(conn, (*GROUP_TOPICS, "flag"))
    by = {}
    for r in rows:
        by.setdefault((r["topic"], r["code"]), []).append((r["file_id"], json.loads(r["facts"] or "{}")))

    kept = [fid for fid, _ in by.get(("near", "best"), [])]
    lost = by.get(("near", "lost"), [])
    if kept:
        lines.append({"text": f"{plural(len(kept), 'group')} of similar shots: the best of each kept, "
                              f"{plural(len(lost), 'shot')} set aside.",
                      "ids": kept + [fid for fid, _ in lost]})
        for code, words in (("blinked", "someone blinked"), ("fewer_faces", "a face was missing or turned away"),
                            ("darker", "{it} much darker than the rest (the flash did not fire)"),
                            ("less_sharp", "{it} less sharp"), ("eyes_unclear", "the eyes could not be read"),
                            ("smaller", "{it} smaller"), ("worse_faces", "the faces came out worse")):
            ids = [fid for fid, fa in lost if fa.get("lost_on") == code]
            if ids:
                why = words.format(it="it was" if len(ids) == 1 else "they were")
                lines.append({"text": f"{plural(len(ids), 'shot')} set aside because {why}.", "ids": ids, "sub": True})
        ids = [fid for fid, fa in lost if fa.get("lost_on") in ("tie", None)]
        if ids:
            lines.append({"text": f"{plural(len(ids), 'shot')} set aside with nothing to choose between them "
                                  "and the kept one.", "ids": ids, "sub": True})
    copies = [fid for fid, _ in by.get(("exact", "copy"), [])]
    if copies:
        lines.append({"text": f"{plural(len(copies), 'exact copy', 'exact copies')} of other files set aside.",
                      "ids": copies})
    sized = [fid for fid, _ in by.get(("near", "resized_copy"), []) + by.get(("near", "video_copy"), [])]
    if sized:
        lines.append({"text": f"{plural(len(sized), 'smaller copy', 'smaller copies')} of the same picture or video "
                              "set aside.", "ids": sized})
    sb = by.get(("scene", "best"), [])
    so = by.get(("scene", "lost"), [])
    if sb:
        aside = [fid for fid, _ in so if roles.get(fid) == "move"]
        best_only = any(fa.get("set_aside") for _, fa in sb)
        lines.append({"text": f"{plural(len(sb), 'group')} of different shots of the same scene: the best of each "
                              + ("kept, " if best_only else "suggested, ")
                              + (f"{plural(len(aside), 'shot')} set aside." if aside
                                 else "nothing set aside (they are not copies)."),
                      "ids": [fid for fid, _ in sb] + [fid for fid, _ in so]})
    if not lines:
        grouped = conn.execute("SELECT COUNT(*) FROM groups WHERE kind IN ('near','exact','scene')").fetchone()[0]
        lines.append({"text": f"{plural(grouped, 'group')} of duplicates or similar shots. Scan again to see what was "
                              "decided in each and why." if grouped
                      else "No duplicates or repeated shots: every photo is kept.", "ids": []})
    cross = [fid for fid, _ in by.get(("cross", "copy"), [])]
    if cross:
        lines.append({"text": f"{plural(len(cross), 'file')} also kept in another folder, set aside here.",
                      "ids": cross})
    words = {"blurry": "look blurry", "dark": "are nearly black", "bright": "are blown out to white",
             "blank": "are blank", "screenshot": "are screenshots or graphics", "short": "are very short videos"}
    flags = [(code, [fid for fid, _ in by.get(("flag", code), [])]) for code in words]
    flags = [(c, ids) for c, ids in flags if ids]
    if flags:
        total = sorted({i for _, ids in flags for i in ids})
        them = "it" if len(total) == 1 else "them"
        lines.append({"text": f"{plural(len(total), 'photo')} worth a second look, kept unless you set {them} aside:",
                      "ids": total})
        for code, ids in flags:
            one = {"look blurry": "looks blurry", "are nearly black": "is nearly black",
                   "are blown out to white": "is blown out to white", "are blank": "is blank",
                   "are screenshots or graphics": "is a screenshot or graphic",
                   "are very short videos": "is a very short video"}[words[code]]
            lines.append({"text": f"{len(ids)} {one if len(ids) == 1 else words[code]}.", "ids": ids, "sub": True})
    return lines


def auto_summary(conn, root: Path | None = None) -> list[dict]:
    """What auto adjust did to the photos that still have what it set:
    [{text, ids, sub}]."""
    from photofocus import adjust, auto

    now = adjust.load(conn)
    applied = auto.applied(conn)
    rows = _rows(conn, TONE)
    if not rows:
        return []
    facts: dict[int, dict[str, tuple[str, dict]]] = {}
    for r in rows:
        facts.setdefault(r["file_id"], {})[r["topic"]] = (r["code"], json.loads(r["facts"] or "{}"))

    def holds(fid, topic):
        code_f = facts.get(fid, {}).get(topic)
        if code_f is None or fid not in applied:
            return None
        v = code_f[1].get("value", 0.0)
        cur = adjust.normalise(now[fid]).get(topic, 0.0)
        return code_f if abs(cur - v) <= 1e-4 and abs(v) >= 1e-6 else None

    looked = [fid for fid in facts if fid in applied or fid not in now]
    changed = sorted(applied & set(facts))
    lines = [{"text": f"{plural(len(changed), 'photo')} adjusted"
                      + (f", {plural(len(looked) - len(changed), 'other')} needed nothing" if len(looked) > len(changed) else "")
                      + ".", "ids": changed}]
    groups = [
        ("highlights", lambda f: f["value"] < 0, "had bright windows, walls or lamps brought down", None),
        ("shadows", lambda f: f["value"] > 0, "had faces in shade lifted", None),
        ("faces", lambda f: f["value"] > 0, "had the people themselves brightened (faces and bare skin)", None),
        ("exposure", lambda f: f["value"] > 0 and f.get("top") is not None,
         "had faces against a lighter background brightened", "had faces against a lighter background brightened"),
        ("exposure", lambda f: f["value"] > 0 and f.get("top") is None, "were brightened", "was brightened"),
        ("exposure", lambda f: f["value"] < 0, "were darkened", "was darkened"),
        ("contrast", lambda f: f["value"] > 0, "were flat and got more contrast", "was flat and got more contrast"),
        ("angle", lambda f: f.get("basis") not in ("cropped", "leveled"), "were turned level", "was turned level"),
    ]
    for topic, test, many, one in groups:
        # Highlights held down for a backlit lift are said with the lift.
        ids = [fid for fid in changed if (h := holds(fid, topic)) and test(h[1])
               and not (topic == "highlights" and h[0] == "backlit")]
        if ids:
            lines.append({"text": f"{len(ids)} {(one or many) if len(ids) == 1 else many}.", "ids": ids, "sub": True})
    shared = [fid for fid in changed if any((h := holds(fid, t)) and h[1].get("from_scene") for t in TONE[:5])]
    if shared:
        its = "its" if len(shared) == 1 else "their"
        lines.append({"text": f"{plural(len(shared), 'photo')} got the value of {its} scene rather than {its} own, "
                              "so shots taken together match.", "ids": shared, "sub": True})
    if root is not None:
        try:
            from photofocus import fix
            raws = fix.engine_bound(conn, changed)
            if raws:
                lines.append({"text": f"{plural(len(raws), 'RAW photo')} will be developed from the sensor data "
                                      "when copies are written, for "
                                      f"{'its' if len(raws) == 1 else 'their'} exposure or bright areas.",
                              "ids": raws, "sub": True})
        except Exception:  # noqa: BLE001
            pass
    return lines


# --- set aside: the line kept with the move, and WHY.txt --------------------------

def aside_line(conn, file_id: int) -> str:
    """Why a file is being moved to _dupes or _rejected, in one line, kept with
    the record of the move (the index forgets the file at the next scan)."""
    hand = conn.execute("SELECT role FROM decisions WHERE file_id=?", (file_id,)).fetchone()
    text = short(conn, file_id)
    if hand is not None and hand["role"] == "move":
        reasons = _load(conn, file_id)
        extra = ""
        if "flag" in reasons:
            extra = " The app had pointed it out: " + flag_sentence(*reasons["flag"]).split(": ", 1)[-1].split(
                " Only a suggestion")[0]
        elif text and not text.startswith("You set"):
            extra = " " + text
        if text.startswith("You set"):
            return text + extra
        return "You set this aside by hand." + extra
    return text or "Set aside by the scan."


def write_why_files(conn, root: Path) -> None:
    """Write WHY.txt into _dupes and _rejected, listing every file there and
    why, from the records of the moves; remove it from a folder with nothing
    left in it."""
    from datetime import datetime

    from photofocus.media import DUPES_DIRNAME, REJECTED_DIRNAME

    for folder, who in ((DUPES_DIRNAME, "the scan"), (REJECTED_DIRNAME, "you")):
        base = root / folder
        rows = [r for r in conn.execute(
            "SELECT from_path, to_path, applied_at, why FROM moves WHERE to_path LIKE ? ORDER BY to_path",
            (folder + "/%",)) if (root / r["to_path"]).is_file()]
        target = base / WHY_NAME
        if not rows:
            try:
                target.unlink(missing_ok=True)
                if base.is_dir() and not any(base.iterdir()):
                    base.rmdir()
            except OSError:
                pass
            continue
        lines = [f"Why these files are in {folder}",
                 "",
                 f"Written by Photo Focus. Each file here was set aside by {who} and moved here by \"Move aside\".",
                 "Nothing has been deleted. To put a file back, open this folder in Photo Focus, go to Review,",
                 f"and choose \"{'By the scan, in _dupes' if folder == DUPES_DIRNAME else 'By you, in _rejected'}\".",
                 "This list is brought up to date whenever files are moved here or put back.",
                 ""]
        for r in rows:
            when = datetime.fromtimestamp(r["applied_at"]).strftime("%d %b %Y %H:%M") if r["applied_at"] else ""
            rel = r["to_path"][len(folder) + 1:]
            lines.append(f"{rel}" + (f"   (moved {when})" if when else ""))
            lines.append("    " + (r["why"] or "Moved before Photo Focus recorded reasons."))
            lines.append("")
        try:
            base.mkdir(parents=True, exist_ok=True)
            target.write_text("\n".join(lines), encoding="utf-8")
        except OSError:
            pass
