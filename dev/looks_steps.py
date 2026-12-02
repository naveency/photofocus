"""Write the steps file that drives the app through looks and sync on a folder:
scan, auto adjust all, set two sliders on an auto-adjusted photo of a scene of
several, save them as a look, copy them to the rest of the scene, apply the
look to every kept photo, the Why panel's line and its undo, "Undo auto
adjust" under the look, auto adjust over the look, "Undo look", written
copies, a second look on photos ticked on All photos, a look from the editor's
list, "Undo look" pressed until nothing is left to undo, exporting the looks
to a file, removing a look and importing the file. (The file dialogs are not
reached: the file's path is given to the functions behind the buttons.)

    looks_steps.py <scratch> <folder name under scratch>

Writes <scratch>\\<name>-looks.json. See "Driving the app" in CLAUDE.md."""
import json
import sys
from pathlib import Path

S = Path(sys.argv[1])
name = sys.argv[2]
folder = str(S / name)
J = json.dumps


def done(action):
    return ("new Promise((r) => { const t = setInterval(() => { "
            f"if (S.job && S.job.action === {J(action)} && S.job.id && !busy()) {{ clearInterval(t); setTimeout(() => "
            "r({ action: S.job.action, state: S.job.state, seconds: S.job.seconds, log: (S.job.log || []).slice(-3), "
            "error: S.job.error }), 1200); } }, 300); })")


click = lambda text: (f"(() => {{ const b = [...document.querySelectorAll('button')].find((x) => x.textContent.trim().startsWith({J(text)})); "
                      "if (!b) return 'no such button: ' + " + J(text) + "; if (b.disabled) return 'disabled'; b.click(); return 'clicked ' + b.textContent; })()")
slider = lambda label, value: (
    f"(() => {{ const row = [...document.querySelectorAll('.slider')].find((r) => r.querySelector('label span').textContent.startsWith({J(label)})); "
    f"const input = row.querySelector('input'); input.value = {value}; input.dispatchEvent(new Event('input', {{ bubbles: true }})); "
    "return row.querySelector('.val').textContent; })()")
grid = "(() => { S.editing = null; render(); return 1; })()"
# What every kept photo has: counts by warmth, saturation, the tags, and the two undo buttons.
figures = ("api(`/api/photos?${query({ root: S.root })}`).then((d) => { const ps = d.photos; const n = (f) => ps.filter(f).length; "
           "const v = (p, k) => (p.adj && p.adj[k]) || 0; return { photos: ps.length, warm: n((p) => v(p, 'temp') === 0.2), "
           "sat: n((p) => v(p, 'saturation') === 0.1), bw: n((p) => v(p, 'saturation') === -1), "
           "exposure: ps.map((p) => v(p, 'exposure')).join(' '), shadows: ps.map((p) => v(p, 'shadows')).join(' '), "
           "angle: ps.map((p) => v(p, 'angle')).join(' '), "
           "auto: n((p) => p.auto), look: n((p) => p.look), looks: [...new Set(ps.map((p) => p.look).filter(Boolean))], "
           "stale: n((p) => p.fixed_stale), unwritten: n((p) => !p.fixed), auto_undoable: d.auto_undoable, look_undo: d.look_undo }; })")
dialog = ("(() => ({ hidden: $('modal').hidden, title: $('modal-title').textContent, "
          "rows: [...document.querySelectorAll('#modal-body .radio-row')].map((r) => `${r.querySelector('input').checked ? '[x]' : '[ ]'} ${r.innerText.replace(/\\n/g, ' | ')}`) }))()")
ok = "(() => { $('modal-ok').click(); return 1; })()"
pick = lambda text: (f"(() => {{ const r = [...document.querySelectorAll('#modal-body .radio-row')].find((x) => x.innerText.includes({J(text)})); "
                     "if (!r) return 'no such row'; r.querySelector('input').click(); return r.innerText; })()")
toast = "$('toast').hidden ? null : $('toast').textContent"
why = ("(() => [...document.querySelectorAll('.editor-panel .why-item')].map((x) => "
       "`${x.classList.contains('left') ? '(left) ' : ''}${x.querySelector('.why-label').firstChild.textContent}: "
       "${x.querySelector('.why-text').textContent} [${[...x.querySelectorAll('.why-acts button')].map((b) => b.textContent).join('|')}]`))()")
sliders = "Object.fromEntries([...document.querySelectorAll('.slider')].map((r) => [r.querySelector('label span').textContent.split(' (')[0], r.querySelector('.val').textContent]))"
name_it = lambda text: (f"(() => {{ const i = document.querySelector('#modal-body input[type=text]'); i.value = {J(text)}; "
                        "i.dispatchEvent(new Event('input', { bubbles: true })); return i.value; })()")
to_look_box = "(() => { [...document.querySelectorAll('.editor-panel .why-head')].find((x) => x.textContent === 'Looks and sync').scrollIntoView({ block: 'center' }); return 1; })()"
edit_tab = "setTab('colour'); new Promise((r) => { const t = setInterval(() => { if (S.photos) { clearInterval(t); r(S.photos.length); } }, 100); })"

# An auto-adjusted photo in a scene of several, to work on by hand.
first = ("(() => { const many = (p) => S.photos.filter((x) => x.scene === p.scene).length > 1; "
         "let i = S.photos.findIndex((p) => many(p) && p.auto); if (i < 0) i = S.photos.findIndex(many); if (i < 0) i = 0; "
         "window.FIRST = S.photos[i].file_id; S.editing = i; render(); "
         "return { rel: S.photos[i].rel_path, adj: S.photos[i].adj, auto: S.photos[i].auto, scene: S.photos.filter((x) => x.scene === S.photos[i].scene).length }; })()")
open_where = lambda test: (f"(() => {{ const i = S.photos.findIndex((p) => {test}); if (i < 0) return 'no such photo'; S.editing = i; render(); "
                           "return { rel: S.photos[i].rel_path, adj: S.photos[i].adj, auto: S.photos[i].auto, look: S.photos[i].look }; })()")
to_why = "(() => { [...document.querySelectorAll('.editor-panel .why-head')].find((x) => x.textContent === 'Why it looks like this').scrollIntoView({ block: 'start' }); return 1; })()"
apply_all = [
    {"js": click("Apply a look"), "wait": 1000},
    {"js": pick("Every kept photo"), "wait": 200},
    {"js": ok, "wait": 3000},
    {"js": toast, "wait": 100},
]

steps = [
    {"name": "01-opened", "js": f"api('/api/library/add', {{ path: {J(folder)} }}).then((r) => {{ S.folders = r.folders; return selectFolder(r.folders.find((f) => samePath(f.path, {J(folder)})).path); }}).then(() => 1)", "wait": 1500},
    {"js": click("Scan this folder"), "wait": 500},
    {"js": done("scan"), "wait": 1500},
    {"js": "(() => { const s = [...document.querySelectorAll('select')].find((x) => [...x.options].some((o) => o.value === 'auto')); "
           "if (!s) return 'no RAW choice shown'; s.value = 'auto'; s.dispatchEvent(new Event('change', { bubbles: true })); return 'auto chosen'; })()", "wait": 2000},
    {"js": edit_tab, "wait": 2500},
    # No looks yet: the button explains how to make one.
    {"js": click("Apply a look"), "wait": 800},
    {"name": "02-no-looks", "js": dialog, "wait": 600},
    {"js": ok, "wait": 300},
    {"js": click("Auto adjust all"), "wait": 600},
    {"js": ok, "wait": 500},
    {"js": done("auto"), "wait": 2500},
    {"name": "03-after-auto", "js": figures, "wait": 600},
    # One photo: warmth and saturation by hand, on top of what auto adjust gave it.
    {"js": first, "wait": 3000},
    {"js": slider("Warmth", 0.2), "wait": 300},
    {"js": slider("Saturation", 0.1), "wait": 1500},
    {"js": to_look_box, "wait": 600},
    {"name": "04-editor-look-box", "js": click("Save as look"), "wait": 1500},
    {"name": "05-save-dialog", "js": dialog, "wait": 600},
    {"js": name_it("Warm evening"), "wait": 200},
    {"js": ok, "wait": 1200},
    {"js": toast, "wait": 100},
    {"js": "S.looks", "wait": 100},
    # Sync: the same two settings to the rest of its scene.
    {"js": to_look_box, "wait": 300},
    {"js": click("Copy to other photos"), "wait": 1500},
    {"name": "06-sync-dialog", "js": dialog, "wait": 600},
    {"js": ok, "wait": 2500},
    {"js": toast, "wait": 100},
    {"name": "07-after-sync", "js": figures, "wait": 600},
    {"js": grid, "wait": 2000},
    # The look to every kept photo.
    {"js": click("Apply a look"), "wait": 1000},
    {"name": "08-apply-dialog", "js": dialog, "wait": 600},
    {"js": pick("Every kept photo"), "wait": 200},
    {"js": ok, "wait": 3000},
    {"js": toast, "wait": 100},
    {"name": "09-look-on-all", "js": figures, "wait": 800},
    # The Why panel on an auto-adjusted photo that got the look, and its Undo.
    {"js": open_where("p.auto && p.look === 'Warm evening'"), "wait": 4000},
    {"js": to_why, "wait": 600},
    {"name": "10-why-look", "js": why, "wait": 600},
    {"js": sliders, "wait": 100},
    {"js": "(() => { const it = [...document.querySelectorAll('.editor-panel .why-item')].find((x) => x.querySelector('.why-label').firstChild.textContent === 'Look'); "
           "it.querySelector('.why-acts button').click(); return 1; })()", "wait": 3500},
    {"name": "11-why-look-undone", "js": why, "wait": 600},
    {"js": sliders, "wait": 100},
    {"js": grid, "wait": 1500},
    {"js": figures, "wait": 300},
    # Undo auto adjust while the look is on: the look stays, and can still be undone.
    {"js": click("Undo auto adjust"), "wait": 500},
    {"js": done("auto_undo"), "wait": 2000},
    {"name": "12-auto-undone-under-look", "js": figures, "wait": 600},
    # Auto adjust over the look: photos with only a look on them are adjusted, and keep it.
    {"js": click("Auto adjust all"), "wait": 600},
    {"name": "13-auto-dialog-over-look", "js": "$('modal-title').textContent + ' / ' + $('modal-body').innerText", "wait": 600},
    {"js": ok, "wait": 500},
    {"js": done("auto"), "wait": 2500},
    {"name": "14-auto-over-look", "js": figures, "wait": 600},
    # Undo look: the look goes, auto adjust's values and its undo stay.
    {"js": click("Undo look"), "wait": 2500},
    {"js": toast, "wait": 100},
    {"name": "15-look-undone", "js": figures, "wait": 600},
    *apply_all,
    {"js": figures, "wait": 300},
    {"js": click("Write corrected copies"), "wait": 500},
    {"js": done("fix"), "wait": 2500},
    {"name": "16-written", "js": figures, "wait": 600},
    # A second look, saved from a photo nothing has been done to by hand, for photos ticked on All photos.
    {"js": open_where("p.file_id !== window.FIRST && p.look === 'Warm evening' && !p.auto"), "wait": 3000},
    {"js": slider("Saturation", -1), "wait": 300},
    {"js": slider("Warmth", 0), "wait": 300},
    {"js": slider("Contrast", 0.2), "wait": 1500},
    {"js": to_look_box, "wait": 300},
    {"js": click("Save as look"), "wait": 1500},
    {"name": "17-save-second", "js": dialog, "wait": 600},
    {"js": name_it("Black and white"), "wait": 200},
    {"js": ok, "wait": 1200},
    {"js": "S.looks", "wait": 100},
    {"js": grid, "wait": 500},
    {"js": "setTab('photos'); new Promise((r) => { const t = setInterval(() => { if (S.all) { clearInterval(t); r(S.all.length); } }, 100); })", "wait": 2000},
    {"js": "(() => { const ts = [...document.querySelectorAll('.shot .tick')].slice(4, 7); ts.forEach((t) => t.click()); return [...S.allSel]; })()", "wait": 500},
    {"js": click("Apply a look"), "wait": 1000},
    {"name": "18-ticked-dialog", "js": dialog, "wait": 600},
    {"js": pick("Black and white"), "wait": 200},
    {"js": ok, "wait": 3000},
    {"js": toast, "wait": 100},
    {"js": "({ ticked: S.allSel.size, bar: document.querySelector('.selbar').firstChild.textContent })", "wait": 100},
    {"js": edit_tab, "wait": 2500},
    {"name": "19-grid-two-looks", "js": figures, "wait": 800},
    {"js": "[...document.querySelectorAll('.grid .shot')].map((s) => `${s.querySelector('.name').textContent}: ${s.querySelector('.tag') ? s.querySelector('.tag').textContent : ''}`)", "wait": 100},
    # A look from the editor's own list, on one photo that has the other look.
    {"js": open_where("p.auto && p.look === 'Warm evening'"), "wait": 3000},
    {"js": to_look_box, "wait": 300},
    {"js": "(() => { const s = [...document.querySelectorAll('.editor-panel select')].find((x) => [...x.options].some((o) => o.textContent === 'Black and white')); "
           "s.value = [...s.options].find((o) => o.textContent === 'Black and white').value; s.dispatchEvent(new Event('change', { bubbles: true })); return [...s.options].map((o) => o.textContent); })()", "wait": 4000},
    {"js": toast, "wait": 100},
    {"name": "20-editor-look", "js": sliders, "wait": 600},
    {"js": to_why, "wait": 600},
    {"name": "21-editor-look-why", "js": why, "wait": 600},
    {"js": grid, "wait": 1500},
    {"js": click("Write corrected copies"), "wait": 500},
    {"js": done("fix"), "wait": 2500},
    {"name": "22-written-again", "js": figures, "wait": 600},
    {"js": "setTab('overview'); refresh().then(() => ({ to_write: S.summary.to_write, fixed: S.summary.fixed }))", "wait": 2000},
    # Undo look, again and again: each look and copy applied, newest first, until none is left.
    {"js": edit_tab, "wait": 2000},
    {"js": figures, "wait": 300},
    *[s for i in range(1, 7) for s in (
        {"js": "(() => { const b = [...document.querySelectorAll('button')].find((x) => x.textContent.trim().startsWith('Undo look')); return b ? b.textContent + ' / ' + b.title : 'no button'; })()", "wait": 100},
        {"js": click("Undo look"), "wait": 2500},
        {"js": toast, "wait": 100},
        {"name": f"23-undo-{i}", "js": figures, "wait": 600})],
    # Export the folder's looks to a file (the path given, not chosen in the dialog).
    {"js": click("Apply a look"), "wait": 1000},
    {"name": "24-dialog-export-import", "js": "[...document.querySelectorAll('#modal-body button')].map((b) => b.textContent)", "wait": 600},
    {"js": f"exportLooks({J(str(S / 'exported looks.json'))})", "wait": 1500},
    {"js": toast, "wait": 100},
    {"js": "(() => { $('modal-cancel').click(); return 1; })()", "wait": 500},
    # Removing a look: the photos that have it keep their settings.
    {"js": click("Apply a look"), "wait": 1000},
    {"js": "(() => { const r = [...document.querySelectorAll('#modal-body .radio-row')].find((x) => x.innerText.includes('Black and white')); r.querySelector('button').click(); return 1; })()", "wait": 1200},
    {"name": "25-look-removed", "js": dialog, "wait": 600},
    {"js": "(() => { const r = document.querySelector('#modal-body .radio-row'); r.querySelector('button').click(); return $('modal').hidden; })()", "wait": 1200},
    {"js": figures, "wait": 300},
    # None left: the box says so and offers the import. Then the exported file brings both back.
    {"js": click("Apply a look"), "wait": 1000},
    {"name": "26-none-left", "js": "$('modal-title').textContent + ' / ' + $('modal-body').innerText", "wait": 600},
    {"js": ok, "wait": 400},
    {"js": f"importLooks({J(str(S / 'exported looks.json'))}).then(() => S.looks)", "wait": 1500},
    {"js": toast, "wait": 100},
    {"js": click("Apply a look"), "wait": 1000},
    {"name": "27-imported", "js": dialog, "wait": 600},
    {"js": f"importLooks({J(str(S / 'exported looks.json'))}).then(() => S.looks.length)", "wait": 1500},
    {"js": toast, "wait": 100},
    {"js": "(() => { $('modal-cancel').click(); return 1; })()", "wait": 500},
    {"name": "28-help", "js": "(() => { showHelp('looks'); return document.querySelector('#help section.on') ? document.querySelector('#help section.on').innerText.slice(0, 60) : 'no section'; })()", "wait": 800},
]
out = S / f"{name}-looks.json"
out.write_text(json.dumps(steps, indent=1), encoding="utf-8")
print(len(steps), "steps ->", out)
