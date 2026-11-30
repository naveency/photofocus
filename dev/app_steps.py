"""Write the steps file that drives the app through the RawTherapee flow."""
import json
import sys
from pathlib import Path

S = Path(sys.argv[1])
folder, tiffs = str(S / "set16c"), str(S / "set16c-tiff")
J = json.dumps

done = ("new Promise((r) => { const t = setInterval(() => { if (!busy()) { clearInterval(t); setTimeout(() => "
        "r({ action: S.job.action, state: S.job.state, seconds: S.job.seconds, log: S.job.log.slice(-4), error: S.job.error }), 1200); } }, 200); })")
edit = lambda name: (f"(() => {{ const i = S.photos.findIndex((p) => p.rel_path.startsWith({J(name)})); S.editing = i; render(); "
                     "return { index: i, source: S.photos[i].source, kind: S.photos[i].kind }; })()")
slider = lambda label, value: (
    f"(() => {{ const row = [...document.querySelectorAll('.slider')].find((r) => r.querySelector('label span').textContent === {J(label)}); "
    f"const input = row.querySelector('input'); input.value = {value}; input.dispatchEvent(new Event('input', {{ bubbles: true }})); "
    "return row.querySelector('.val').textContent; })()")
note = "(() => { const n = document.querySelector('.engine-note'); return n ? { hidden: n.hidden, text: n.textContent } : null; })()"

steps = [
    {"name": "01-opened", "js": f"api('/api/library/add', {{ path: {J(folder)} }}).then((r) => {{ S.folders = r.folders; return selectFolder(r.folders.find((f) => samePath(f.path, {J(folder)})).path); }}).then(() => 1)", "wait": 1200},
    {"js": "startJob('scan').then(() => 1)", "wait": 500},
    {"name": "02-scanned", "js": done, "wait": 1200},
    {"js": "(() => { const s = [...document.querySelectorAll('select')].find((x) => [...x.options].some((o) => o.value === 'auto')); return [...s.options].map((o) => `${o.value}${o.selected ? '*' : ''}: ${o.textContent}`); })()", "wait": 200},
    {"name": "03-auto-chosen", "js": "(() => { const s = [...document.querySelectorAll('select')].find((x) => [...x.options].some((o) => o.value === 'auto')); s.value = 'auto'; s.dispatchEvent(new Event('change', { bubbles: true })); return 1; })()", "wait": 1500},
    {"js": "S.summary.raw", "wait": 100},
    {"js": "setTab('colour'); new Promise((r) => { const t = setInterval(() => { if (S.photos) { clearInterval(t); r(S.photos.length); } }, 100); })", "wait": 2500},
    {"name": "04-editor-as-folder", "js": edit("179A1238"), "wait": 4000},
    {"js": "[...document.querySelectorAll('.editor-panel select option')].map((o) => `${o.value}${o.selected ? '*' : ''}: ${o.textContent}`).concat([...document.querySelectorAll('.editor-panel button')].map((b) => b.textContent))", "wait": 100},
    {"js": note, "wait": 100},
    {"js": slider("Exposure", 0.8), "wait": 300},
    {"name": "05-quick-preview", "js": note, "wait": 400},
    {"name": "06-developed-auto", "js": "1", "wait": 16000},
    {"js": note, "wait": 100},
    {"js": slider("Exposure", 0.2), "wait": 2500},
    {"name": "07-back-to-camera", "js": note, "wait": 500},
    {"js": slider("Exposure", 0.8), "wait": 1500},
    {"name": "08-own-source", "js": edit("7C2A1282"), "wait": 3000},
    {"js": "(() => { const s = document.querySelector('.editor-panel select'); s.value = 'engine'; s.dispatchEvent(new Event('change', { bubbles: true })); return 1; })()", "wait": 14000},
    {"name": "09-own-source-developed", "js": note, "wait": 300},
    {"js": "(() => { const p = S.photos[S.editing]; return { source: p.source, select: document.querySelector('.editor-panel select').value }; })()", "wait": 100},
    {"js": "S.editing = null; render(); 1", "wait": 1500},
    {"js": "startJob('fix').then(() => 1)", "wait": 500},
    {"name": "10-written", "js": done, "wait": 1500},
    {"js": "api(`/api/photos?${query({ root: S.root })}`).then((d) => d.photos.filter((p) => /RawTherapee|by hand/.test(p.fixed_note || '')).map((p) => `${p.rel_path}: ${p.fixed_note}${p.fixed_stale ? ' STALE' : ''}`))", "wait": 200},
    {"name": "11-overview", "js": "setTab('overview'); refresh().then(() => ({ to_write: S.summary.to_write, fixed: S.summary.fixed, raw: S.summary.raw.source }))", "wait": 2000},
    {"js": f"setTab('colour'); new Promise((r) => {{ const t = setInterval(() => {{ if (S.photos) {{ clearInterval(t); const i = S.photos.findIndex((p) => p.rel_path.startsWith('179A1238')); S.editing = i; render(); r(i); }} }}, 100); }})", "wait": 3000},
    {"js": f"startJob('tiff', {{ file_ids: [S.photos[S.editing].file_id], dest: {J(tiffs)} }}).then(() => 1)", "wait": 1500},
    {"name": "12-tiff-running", "js": "({ stage: S.job.stage, editing: S.editing })", "wait": 300},
    {"name": "13-tiff-done", "js": done, "wait": 1500},
    {"js": "({ stillEditing: S.editing, tab: S.tab })", "wait": 100},
    {"js": "S.editing = null; setTab('photos'); new Promise((r) => { const t = setInterval(() => { if (S.all) { clearInterval(t); r(S.all.length); } }, 100); })", "wait": 2500},
    {"name": "14-all-photos", "js": "[...document.querySelectorAll('.selbar button')].map((b) => `${b.textContent}${b.disabled ? ' (off)' : ''}`)", "wait": 500},
]
(S / "steps.json").write_text(json.dumps(steps, indent=1), encoding="utf-8")
print(len(steps), "steps")
