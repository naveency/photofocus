"""Write the steps file that drives the app through the flow with the Faces
slider in view: open, scan, automatic RAW source, "Auto adjust all" and its
dialog, the editor on the photo given the most Faces (its sliders and Why
lines), the Faces slider moved by hand on another photo, "Write corrected
copies", and the Overview.

    faces_steps.py <scratch> <folder name under scratch> <photo to set by hand>

Writes <scratch>\\<name>-steps.json. See "Driving the app" in CLAUDE.md."""
import json
import sys
from pathlib import Path

S = Path(sys.argv[1])
name, by_hand = sys.argv[2], sys.argv[3]
folder = str(S / name)
J = json.dumps


def done(action):
    return ("new Promise((r) => { const t = setInterval(() => { "
            f"if (S.job && S.job.action === {J(action)} && S.job.id && !busy()) {{ clearInterval(t); setTimeout(() => "
            "r({ action: S.job.action, state: S.job.state, seconds: S.job.seconds, log: (S.job.log || []).slice(-6), "
            "error: S.job.error }), 1200); } }, 300); })")


click = lambda text: (f"(() => {{ const b = [...document.querySelectorAll('button')].find((x) => x.textContent.trim() === {J(text)}); "
                      "if (!b) return 'no such button'; if (b.disabled) return 'disabled'; b.click(); return 'clicked'; })()")
photos = "api(`/api/photos?${query({ root: S.root })}`).then((d) => d.photos)"
edit_tab = "setTab('colour'); new Promise((r) => { const t = setInterval(() => { if (S.photos) { clearInterval(t); r(S.photos.length); } }, 100); })"
most_faces = ("(() => { let best = -1, at = 0; S.photos.forEach((p, i) => { const v = (p.adj && p.adj.faces) || 0; "
              "if (v > at) { at = v; best = i; } }); if (best < 0) return null; S.editing = best; render(); "
              "return { rel: S.photos[best].rel_path, adj: S.photos[best].adj }; })()")
sliders = ("[...document.querySelectorAll('.slider')].map((r) => `${r.querySelector('label span').textContent}: "
           "${r.querySelector('.val').textContent}${r.classList.contains('changed') ? ' *' : ''}`)")
why = "document.body.innerText.split('\\n').filter((l) => /^(Faces|Shadows|Exposure|You set)/.test(l.trim()))"
slider = lambda label, value: (
    f"(() => {{ const row = [...document.querySelectorAll('.slider')].find((r) => r.querySelector('label span').textContent === {J(label)}); "
    f"if (!row) return 'no such slider'; const input = row.querySelector('input'); input.value = {value}; "
    "input.dispatchEvent(new Event('input', { bubbles: true })); "
    "return { shown: row.querySelector('.val').textContent, min: input.min, max: input.max }; })()")
open_photo = (f"(() => {{ const i = S.photos.findIndex((p) => p.rel_path.startsWith({J(by_hand)})); S.editing = i; render(); "
              "return { index: i, adj: S.photos[i].adj || null }; })()")

steps = [
    {"name": "01-opened", "js": f"api('/api/library/add', {{ path: {J(folder)} }}).then((r) => {{ S.folders = r.folders; return selectFolder(r.folders.find((f) => samePath(f.path, {J(folder)})).path); }}).then(() => 1)", "wait": 1500},
    {"name": "scan-start", "js": click("Scan this folder"), "wait": 500},
    {"name": "02-scanned", "js": done("scan"), "wait": 1500},
    {"name": "03-raw-source", "js": "(() => { const s = [...document.querySelectorAll('select')].find((x) => [...x.options].some((o) => o.value === 'auto')); "
                                    "if (!s) return 'no RAW choice shown'; s.value = 'auto'; s.dispatchEvent(new Event('change', { bubbles: true })); return 'auto chosen'; })()", "wait": 2000},
    {"name": "edit-tab", "js": edit_tab, "wait": 3000},
    {"name": "auto-click", "js": click("Auto adjust all"), "wait": 600},
    {"name": "04-auto-dialog", "js": "({ title: $('modal-title').textContent, text: $('modal').innerText.slice(0, 600) })", "wait": 300},
    {"name": "auto-ok", "js": "$('modal-ok').click(); 1", "wait": 500},
    {"name": "05-auto-done", "js": done("auto"), "wait": 3000},
    {"name": "auto-figures", "js": photos + ".then((ps) => { const n = (k, f) => ps.filter((p) => p.adj && f(p.adj[k] || 0)).length; "
                                   "return { photos: ps.length, auto: ps.filter((p) => p.auto).length, brighter: n('exposure', (v) => v > 0), darker: n('exposure', (v) => v < 0), "
                                   "highlights: n('highlights', (v) => v), shadows: n('shadows', (v) => v), faces: n('faces', (v) => v), "
                                   "with_faces: ps.filter((p) => p.adj && p.adj.faces).map((p) => `${p.rel_path} ${p.adj.faces}`) }; })", "wait": 200},
    {"name": "auto-card", "js": "[...document.querySelectorAll('.card')].filter((c) => /auto adjust did/i.test(c.textContent)).map((c) => c.innerText.slice(0, 1500))", "wait": 200},
    {"name": "06-most-faces", "js": most_faces, "wait": 9000},
    {"name": "sliders", "js": sliders, "wait": 100},
    {"name": "why", "js": why, "wait": 100},
    {"name": "07-by-hand-before", "js": open_photo, "wait": 6000},
    {"name": "faces-slider", "js": slider("Faces (brighten people only)", 0.6), "wait": 6000},
    {"name": "08-by-hand-after", "js": sliders, "wait": 500},
    {"name": "why-by-hand", "js": why, "wait": 100},
    {"name": "09-grid", "js": "S.editing = null; render(); 1", "wait": 3000},
    {"name": "saved", "js": photos + f".then((ps) => ps.filter((p) => p.rel_path.startsWith({J(by_hand)})).map((p) => ({{ adj: p.adj, auto: p.auto }})))", "wait": 200},
    {"name": "write-click", "js": click("Write corrected copies"), "wait": 500},
    {"name": "10-written", "js": done("fix"), "wait": 3000},
    {"name": "written-figures", "js": photos + ".then((ps) => { const by = {}; ps.forEach((p) => { const k = !p.fixed ? 'NOT WRITTEN' : /RawTherapee/.test(p.fixed_note || '') ? 'RawTherapee' : 'other'; "
                                      "by[k] = (by[k] || 0) + 1; }); return { by, stale: ps.filter((p) => p.fixed_stale).length }; })", "wait": 200},
    {"name": "11-overview", "js": "setTab('overview'); refresh().then(() => ({ to_write: S.summary.to_write, fixed: S.summary.fixed }))", "wait": 2500},
    {"name": "edit-again", "js": edit_tab, "wait": 3000},
    {"name": "12-written-most-faces", "js": most_faces, "wait": 9000},
]
out = S / f"{name}-steps.json"
out.write_text(json.dumps(steps, indent=1), encoding="utf-8")
print(len(steps), "steps ->", out)
