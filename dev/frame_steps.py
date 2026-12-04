"""Write the steps file that drives the app through turning, mirroring,
leveling and cropping: open, scan, automatic RAW source; on the Edit tab tick
three photos, "Rotate right", "Rotate left", "Flip" and back; "Level all" with
its dialog, "Undo leveling", "Level all" again; "Auto adjust all"; then the
editor on one photo: Flip, Crop (the frame dragged by a corner, a shape
chosen, "Turn frame", moved), Done, Rotate right with the crop on, the Why
lines and their Undo; then "Write corrected copies".

    frame_steps.py <scratch> <folder name under scratch> <photo to crop> [<photo to rotate> ...]

Writes <scratch>\\<name>-frame.json. See "Driving the app" in CLAUDE.md. The
frame is dragged with made-up pointer events, not a real mouse."""
import json
import sys
from pathlib import Path

S = Path(sys.argv[1])
name, crop_photo = sys.argv[2], sys.argv[3]
turn_photos = sys.argv[4:] or [crop_photo]
folder = str(S / name)
J = json.dumps


def done(action):
    return ("new Promise((r) => { const t = setInterval(() => { "
            f"if (S.job && S.job.action === {J(action)} && S.job.id && !busy()) {{ clearInterval(t); setTimeout(() => "
            "r({ action: S.job.action, state: S.job.state, seconds: S.job.seconds, log: (S.job.log || []).slice(-6), "
            "error: S.job.error }), 1200); } }, 300); })")


click = lambda text: (f"(() => {{ const b = [...document.querySelectorAll('button')].find((x) => x.textContent.trim() === {J(text)}); "
                      "if (!b) return 'no such button'; if (b.disabled) return 'disabled'; b.click(); return 'clicked'; })()")
starts = lambda text: (f"(() => {{ const b = [...document.querySelectorAll('button')].find((x) => x.textContent.trim().startsWith({J(text)})); "
                       "if (!b) return 'no such button'; if (b.disabled) return 'disabled'; const said = b.textContent.trim(); b.click(); return said; })()")
photos = "api(`/api/photos?${query({ root: S.root })}`).then((d) => d.photos)"
edit_tab = "setTab('colour'); new Promise((r) => { const t = setInterval(() => { if (S.photos) { clearInterval(t); r(S.photos.length); } }, 100); })"
frame_of = ("(a) => a ? { turn: a.turn || 0, flip: a.flip || 0, angle: a.angle || 0, "
            "crop: [a.crop_l || 0, a.crop_t || 0, a.crop_r || 0, a.crop_b || 0] } : null")
some = lambda names: f"{photos}.then((ps) => ps.filter((p) => {J(names)}.some((n) => p.rel_path.startsWith(n))).map((p) => [p.rel_path, ({frame_of})(p.adj), p.auto]))"
tick = (f"(() => {{ let n = 0; for (const s of document.querySelectorAll('.shot')) {{ if ({J(turn_photos)}.some((x) => s.title.startsWith(x))) "
        "{ const t = s.querySelector('.tick'); if (t && !t.checked) { t.click(); n += 1; } } } "
        "return { ticked: n, bar: document.querySelector('.selbar').innerText.slice(0, 160) }; })()")
angles = photos + ".then((ps) => ({ photos: ps.length, turned: ps.filter((p) => p.adj && p.adj.angle).length, " \
                  "angles: ps.filter((p) => p.adj && p.adj.angle).map((p) => `${p.rel_path} ${p.adj.angle}`) }))"
open_photo = (f"(() => {{ const i = S.photos.findIndex((p) => p.rel_path.startsWith({J(crop_photo)})); S.editing = i; render(); "
              f"return {{ index: i, frame: ({frame_of})(S.photos[i].adj) }}; }})()")
note = "(() => { const n = document.querySelector('.editor-panel .editor-row + .crop-tools + span'); return n ? n.textContent : null; })()"
layer = ("(() => { const l = document.querySelector('.crop-layer'), b = document.querySelector('.crop-box'), i = document.querySelector('.editor-stage .pane:last-child img'); "
         "const r = (e) => { const x = e.getBoundingClientRect(); return [Math.round(x.left), Math.round(x.top), Math.round(x.width), Math.round(x.height)]; }; "
         "return { hidden: l.hidden, layer: r(l), box: r(b), picture: [i.naturalWidth, i.naturalHeight] }; })()")


def drag(edge, dx, dy):
    """Drag the frame by one of its handles ('nw', 'e', ...) or by its inside
    ('move'), by this share of the layer's width and height."""
    target = "document.querySelector('.crop-box')" if edge == "move" else f"document.querySelector('.crop-handle.{edge}')"
    return (f"(() => {{ const l = document.querySelector('.crop-layer'), t = {target}; const lb = l.getBoundingClientRect(), tb = t.getBoundingClientRect(); "
            "const x = tb.left + tb.width / 2, y = tb.top + tb.height / 2; "
            "const ev = (type, px, py) => new PointerEvent(type, { bubbles: true, clientX: px, clientY: py, pointerId: 7, isPrimary: true }); "
            f"t.dispatchEvent(ev('pointerdown', x, y)); const ex = x + {dx} * lb.width, ey = y + {dy} * lb.height; "
            "for (let k = 1; k <= 5; k++) l.dispatchEvent(ev('pointermove', x + (ex - x) * k / 5, y + (ey - y) * k / 5)); "
            "l.dispatchEvent(ev('pointerup', ex, ey)); const b = document.querySelector('.crop-box').getBoundingClientRect(); "
            "return { box: [Math.round(b.left - lb.left), Math.round(b.top - lb.top), Math.round(b.width), Math.round(b.height)], "
            "layer: [Math.round(lb.width), Math.round(lb.height)], shape: (b.width / b.height).toFixed(3) }; })()")


shape = lambda value: ("(() => { const s = document.querySelector('.crop-tools select'); "
                       f"s.value = {J(value)}; s.dispatchEvent(new Event('change', {{ bubbles: true }})); "
                       "const b = document.querySelector('.crop-box').getBoundingClientRect(); return { shape: (b.width / b.height).toFixed(3) }; })()")
why = "document.body.innerText.split('\\n').filter((l) => /^(You |Turned|Not turned|Leveling)/.test(l.trim()))"
undo_crop = ("(() => { const item = [...document.querySelectorAll('.why-item')].find((e) => /You cropped it/.test(e.innerText)); "
             "if (!item) return 'no such line'; const b = item.querySelector('.why-acts button'); if (!b) return 'no button'; b.click(); return `clicked ${b.textContent}`; })()")

steps = [
    {"name": "01-opened", "js": f"api('/api/library/add', {{ path: {J(folder)} }}).then((r) => {{ S.folders = r.folders; return selectFolder(r.folders.find((f) => samePath(f.path, {J(folder)})).path); }}).then(() => 1)", "wait": 1500},
    {"name": "scan-start", "js": click("Scan this folder"), "wait": 500},
    {"name": "02-scanned", "js": done("scan"), "wait": 1500},
    {"name": "raw-source", "js": "(() => { const s = [...document.querySelectorAll('select')].find((x) => [...x.options].some((o) => o.value === 'auto')); "
                                 "if (!s) return 'no RAW choice shown'; s.value = 'auto'; s.dispatchEvent(new Event('change', { bubbles: true })); return 'auto chosen'; })()", "wait": 2000},
    {"name": "03-edit-tab", "js": edit_tab, "wait": 4000},
    # --- several at once, from the grid
    {"name": "04-ticked", "js": tick, "wait": 500},
    {"name": "rotate-right", "js": starts("⟳ Rotate right"), "wait": 2500},
    {"name": "05-rotated-right", "js": some(turn_photos), "wait": 1500},
    {"name": "rotate-left", "js": starts("⟲ Rotate left"), "wait": 2500},
    {"name": "rotated-back", "js": some(turn_photos), "wait": 300},
    {"name": "flip", "js": starts("⇄ Flip"), "wait": 2500},
    {"name": "06-flipped", "js": some(turn_photos), "wait": 1500},
    {"name": "flip-back", "js": starts("⇄ Flip"), "wait": 2500},
    {"name": "flipped-back", "js": some(turn_photos), "wait": 300},
    {"name": "untick", "js": click("Untick all"), "wait": 500},
    # --- leveling the folder
    {"name": "level-click", "js": click("Level all"), "wait": 600},
    {"name": "07-level-dialog", "js": "({ title: $('modal-title').textContent, text: $('modal').innerText.slice(0, 700) })", "wait": 300},
    {"name": "level-ok", "js": "$('modal-ok').click(); 1", "wait": 500},
    {"name": "08-levelled", "js": done("level"), "wait": 3000},
    {"name": "level-figures", "js": angles, "wait": 200},
    {"name": "level-undo", "js": starts("Undo leveling"), "wait": 500},
    {"name": "09-level-undone", "js": done("level_undo"), "wait": 2500},
    {"name": "undone-figures", "js": angles, "wait": 200},
    {"name": "level-again", "js": click("Level all"), "wait": 600},
    {"name": "level-ok-2", "js": "$('modal-ok').click(); 1", "wait": 500},
    {"name": "levelled-again", "js": done("level"), "wait": 2500},
    # --- auto adjust on top: what Level turned stays, and both undos still work
    {"name": "auto-click", "js": click("Auto adjust all"), "wait": 600},
    {"name": "auto-ok", "js": "$('modal-ok').click(); 1", "wait": 500},
    {"name": "10-auto-done", "js": done("auto"), "wait": 3000},
    {"name": "auto-figures", "js": photos + ".then((ps) => ({ auto: ps.filter((p) => p.auto).length, turned: ps.filter((p) => p.adj && p.adj.angle).length }))", "wait": 200},
    {"name": "undo-bars", "js": "[...document.querySelectorAll('button')].map((b) => b.textContent.trim()).filter((t) => /^Undo/.test(t))", "wait": 200},
    # --- one photo: flip and crop in the editor
    {"name": "11-editor", "js": open_photo, "wait": 7000},
    {"name": "flip-one", "js": starts("⇄ Flip"), "wait": 5000},
    {"name": "12-flipped", "js": note, "wait": 300},
    {"name": "crop-on", "js": click("Crop"), "wait": 5000},
    {"name": "13-crop-frame", "js": layer, "wait": 300},
    {"name": "drag-corner", "js": drag("nw", 0.2, 0.1), "wait": 600},
    {"name": "drag-side", "js": drag("e", -0.15, 0.0), "wait": 600},
    {"name": "14-crop-dragged", "js": layer, "wait": 300},
    {"name": "shape-3-2", "js": shape("3:2"), "wait": 800},
    {"name": "drag-corner-shaped", "js": drag("se", -0.1, -0.02), "wait": 600},
    {"name": "turn-frame", "js": click("Turn frame"), "wait": 800},
    {"name": "15-crop-upright", "js": layer, "wait": 300},
    {"name": "drag-move", "js": drag("move", 0.1, 0.0), "wait": 600},
    {"name": "drag-past-edge", "js": drag("move", 2.0, 2.0), "wait": 600},
    {"name": "16-crop-moved", "js": note, "wait": 300},
    {"name": "crop-done", "js": click("Done"), "wait": 6000},
    {"name": "17-cropped", "js": "(() => { const i = document.querySelector('.editor-stage .pane:last-child img'); return { picture: [i.naturalWidth, i.naturalHeight], layer_hidden: document.querySelector('.crop-layer').hidden }; })()", "wait": 300},
    {"name": "why-cropped", "js": why, "wait": 300},
    {"name": "crop-undo", "js": undo_crop, "wait": 5000},
    {"name": "17b-crop-undone", "js": note, "wait": 300},
    {"name": "crop-on-2", "js": click("Crop"), "wait": 4000},
    {"name": "shape-square", "js": shape("1:1"), "wait": 800},
    {"name": "drag-corner-square", "js": drag("nw", 0.3, 0.3), "wait": 600},
    {"name": "17c-crop-square", "js": layer, "wait": 300},
    {"name": "crop-done-2", "js": click("Done"), "wait": 6000},
    {"name": "17d-cropped-square", "js": "(() => { const i = document.querySelector('.editor-stage .pane:last-child img'); return { picture: [i.naturalWidth, i.naturalHeight] }; })()", "wait": 300},
    {"name": "rotate-cropped", "js": starts("⟳ Rotate right"), "wait": 6000},
    {"name": "18-cropped-rotated", "js": "(() => { const i = document.querySelector('.editor-stage .pane:last-child img'); return { picture: [i.naturalWidth, i.naturalHeight] }; })()", "wait": 300},
    {"name": "rotate-cropped-back", "js": starts("⟲ Rotate left"), "wait": 5000},
    {"name": "19-grid", "js": "S.editing = null; render(); 1", "wait": 3500},
    {"name": "saved", "js": some([crop_photo]), "wait": 300},
    # --- auto adjust again: a cropped photo keeps its frame and its leveling
    {"name": "auto-click-2", "js": click("Auto adjust all"), "wait": 600},
    {"name": "auto-ok-2", "js": "$('modal-ok').click(); 1", "wait": 500},
    {"name": "20-auto-again", "js": done("auto"), "wait": 3000},
    {"name": "after-auto", "js": some([crop_photo]), "wait": 300},
    {"name": "21-editor-again", "js": open_photo, "wait": 7000},
    {"name": "why-after-auto", "js": why, "wait": 300},
    {"name": "22-grid", "js": "S.editing = null; render(); 1", "wait": 2500},
    {"name": "write-click", "js": click("Write corrected copies"), "wait": 500},
    {"name": "23-written", "js": done("fix"), "wait": 3000},
    {"name": "written-figures", "js": photos + ".then((ps) => { const by = {}; ps.forEach((p) => { const k = !p.fixed ? 'NOT WRITTEN' : /RawTherapee/.test(p.fixed_note || '') ? 'RawTherapee' : 'other'; "
                                      "by[k] = (by[k] || 0) + 1; }); return { by, stale: ps.filter((p) => p.fixed_stale).length }; })", "wait": 200},
    {"name": "24-overview", "js": "setTab('overview'); refresh().then(() => ({ to_write: S.summary.to_write, fixed: S.summary.fixed }))", "wait": 2500},
]
out = S / f"{name}-frame.json"
out.write_text(json.dumps(steps, indent=1), encoding="utf-8")
print(len(steps), "steps ->", out)
