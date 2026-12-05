"""Write the steps file that drives the app through the flow on a folder of
iPhone photos, with HDR in view: scan, "Auto adjust all", two photos ticked
and turned with "Rotate right", one mirrored with the editor's "Flip", one
cropped (the crop is saved the way the editor saves it, its frame is not
dragged), the editor's Why lines on a photo taken in HDR and the help page
behind its HDR line, "Write corrected copies", and what the copies' notes say.

    hdr_steps.py <scratch> <folder name under scratch>

Writes <scratch>\\<name>-hdr.json. See "Driving the app" in CLAUDE.md. Check the
copies afterwards with hdr_check.py."""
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
            "r({ action: S.job.action, state: S.job.state, seconds: S.job.seconds, log: (S.job.log || []).slice(-6), "
            "error: S.job.error }), 1200); } }, 300); })")


click = lambda text: (f"(() => {{ const b = [...document.querySelectorAll('button')].find((x) => x.textContent.trim() === {J(text)} || x.textContent.trim().endsWith(' ' + {J(text)})); "
                      "if (!b) return 'no such button'; if (b.disabled) return 'disabled'; b.click(); return 'clicked'; })()")
photos = "api(`/api/photos?${query({ root: S.root })}`).then((d) => d.photos)"
edit_tab = "setTab('colour'); new Promise((r) => { const t = setInterval(() => { if (S.photos) { clearInterval(t); r(S.photos.length); } }, 100); })"
# The photos taken in HDR are found first, by the HDR line of their Why panel
# (their ids go to window.HDR). The last two of them are turned, the one
# before mirrored, the one before that cropped.
find_hdr = ("(async () => { window.HDR = []; const all = S.photos.filter((p) => /[.]hei[cf]$/i.test(p.rel_path)); "
            "for (const p of all) { const w = await api(`/api/why?${query({ root: S.root, id: p.file_id })}`); "
            "if ((w.items || []).some((i) => i.topic === 'hdr')) window.HDR.push(p.file_id); } "
            "return { heic: all.length, in_hdr: window.HDR.length, "
            "without: all.filter((p) => !window.HDR.includes(p.file_id)).map((p) => p.rel_path) }; })()")
mine = "S.photos.filter((p) => window.HDR.includes(p.file_id))"
tick = (f"(() => {{ const names = {mine}.slice(-2).map((p) => p.rel_path.split('/').pop()); let n = 0; "
        "for (const s of document.querySelectorAll('.shot')) { if (names.some((x) => s.title.startsWith(x))) "
        "{ const t = s.querySelector('.tick'); if (t && !t.checked) { t.click(); n += 1; } } } "
        "return { ticked: n, names, bar: document.querySelector('.selbar').innerText.slice(0, 160) }; })()")
open_nth = lambda n: (f"(() => {{ const p = {mine}.slice(-{n})[0]; if (!p) return null; S.editing = S.photos.indexOf(p); render(); "
                      "return { rel: p.rel_path, adj: p.adj }; })()")
why = ("(() => [...document.querySelectorAll('.editor-panel .why-item')].map((x) => "
       "`${x.querySelector('.why-label').firstChild.textContent}: ${x.querySelector('.why-text').textContent}`))()")
crop = (f"(() => {{ const p = {mine}.slice(-4)[0]; if (!p) return null; "
        "const adj = Object.assign({}, p.adj || {}, { crop_l: 0.2, crop_t: 0.1, crop_r: 0.05, crop_b: 0 }); "
        "return api('/api/adjust', { root: S.root, file_ids: [p.file_id], adj }).then(() => p.rel_path); })()")
help_hdr = ("(() => { const item = [...document.querySelectorAll('.editor-panel .why-item')].find((x) => x.querySelector('.why-label').firstChild.textContent === 'HDR'); "
            "if (!item) return 'no HDR line'; item.querySelector('.why-how').click(); const s = document.querySelector('#help section.on'); "
            "return s ? s.innerText : 'no help section shown'; })()")

steps = [
    {"name": "01-opened", "js": f"api('/api/library/add', {{ path: {J(folder)} }}).then((r) => {{ S.folders = r.folders; return selectFolder(r.folders.find((f) => samePath(f.path, {J(folder)})).path); }}).then(() => 1)", "wait": 1500},
    {"name": "scan-start", "js": click("Scan this folder"), "wait": 500},
    {"name": "02-scanned", "js": done("scan"), "wait": 1500},
    {"name": "summary", "js": "({ files: S.summary.files, to_write: S.summary.to_write })", "wait": 100},
    {"name": "edit-tab", "js": edit_tab, "wait": 3000},
    {"name": "auto-click", "js": click("Auto adjust all"), "wait": 600},
    {"name": "auto-ok", "js": "$('modal-ok').click(); 1", "wait": 500},
    {"name": "03-auto-done", "js": done("auto"), "wait": 3000},
    {"name": "hdr-photos", "js": find_hdr, "wait": 300},
    {"name": "tick", "js": tick, "wait": 500},
    {"name": "04-rotate", "js": click("Rotate right"), "wait": 2500},
    {"name": "flip-open", "js": open_nth(3), "wait": 5000},
    {"name": "05-flip", "js": click("Flip"), "wait": 3000},
    {"name": "crop", "js": crop, "wait": 1000},
    {"name": "grid", "js": "S.editing = null; render(); 1", "wait": 1000},
    {"name": "edit-again", "js": "S.photos = null; render(); new Promise((r) => { const t = setInterval(() => { if (S.photos) { clearInterval(t); r(S.photos.length); } }, 100); })", "wait": 2500},
    {"name": "frames", "js": mine + ".slice(-4).map((p) => [p.rel_path, p.adj && [p.adj.turn, p.adj.flip, p.adj.angle, p.adj.crop_l]])", "wait": 100},
    {"name": "06-editor", "js": open_nth(1), "wait": 6000},
    {"name": "why", "js": why, "wait": 200},
    {"name": "07-help", "js": help_hdr, "wait": 1200},
    {"name": "help-close", "js": "(() => { $('help').hidden = true; S.editing = null; render(); return 1; })()", "wait": 1500},
    {"name": "to-write", "js": "setTab('overview'); refresh().then(() => ({ to_write: S.summary.to_write }))", "wait": 2000},
    {"name": "edit-third", "js": edit_tab, "wait": 2500},
    {"name": "write-click", "js": click("Write corrected copies"), "wait": 500},
    {"name": "08-written", "js": done("fix"), "wait": 3000},
    {"name": "notes", "js": photos + ".then((ps) => { const by = {}; ps.forEach((p) => { const k = !p.fixed ? 'NOT WRITTEN' : /HDR kept/.test(p.fixed_note || '') ? 'corrected, HDR kept' "
                            ": /copied unchanged/.test(p.fixed_note || '') ? 'copied as it is' : 'corrected, no HDR'; by[k] = (by[k] || 0) + 1; }); "
                            "return { by, stale: ps.filter((p) => p.fixed_stale).length }; })", "wait": 200},
    {"name": "09-overview", "js": "setTab('overview'); refresh().then(() => ({ to_write: S.summary.to_write, fixed: S.summary.fixed }))", "wait": 2500},
    {"name": "write-again", "js": "startJob('fix', {}); 1", "wait": 500},
    {"name": "10-written-again", "js": done("fix"), "wait": 1500},
]
out = S / f"{name}-hdr.json"
out.write_text(json.dumps(steps, indent=1), encoding="utf-8")
print(len(steps), "steps ->", out)
