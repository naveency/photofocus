"""Write <scratch>/why_steps.json, which drives the app through the Why panel,
the summaries, hover text and WHY.txt on <scratch>/set16 (a copy of raw16):
scan, review, scene pick, auto adjust, editor, All photos, move aside, copies."""
import json
import sys
from pathlib import Path

S = Path(sys.argv[1])
folder = str(S / "set16")
J = json.dumps

done = ("new Promise((r) => { const t = setInterval(() => { if (!busy()) { clearInterval(t); setTimeout(() => "
        "r({ action: S.job.action, state: S.job.state, seconds: S.job.seconds, log: S.job.log.slice(-6), error: S.job.error }), 1500); } }, 200); })")
until = lambda cond: f"new Promise((r) => {{ const t = setInterval(() => {{ if ({cond}) {{ clearInterval(t); r(1); }} }}, 100); }})"
why_text = ("(() => [...document.querySelectorAll({sel} + ' .why-item')].map((x) => "
            "`${{x.classList.contains('left') ? '(left) ' : ''}}${{x.querySelector('.why-label').firstChild.textContent}}: "
            "${{x.querySelector('.why-text').textContent}} [${{[...x.querySelectorAll('.why-acts button')].map((b) => b.textContent).join('|')}}]`))()")
edit = lambda name: (f"(() => {{ const i = S.photos.findIndex((p) => p.rel_path.startsWith({J(name)})); S.editing = i; render(); return i; }})()")
scroll_why = "(() => { const w = document.querySelector('.editor-panel .why-fold'); w.scrollIntoView({ block: 'start' }); return 1; })()"
did_lines = "(() => [...document.querySelectorAll('.what-did .did-line')].map((d) => d.textContent))()"

steps = [
    {"name": "01-opened", "js": f"api('/api/library/add', {{ path: {J(folder)} }}).then((r) => {{ S.folders = r.folders; return selectFolder(r.folders.find((f) => samePath(f.path, {J(folder)})).path); }}).then(() => 1)", "wait": 1200},
    {"js": "startJob('scan').then(() => 1)", "wait": 500},
    {"js": done, "wait": 2500},
    {"name": "02-overview-after-scan", "js": did_lines, "wait": 500},
    # RAW source: camera's picture, sensor data where needed
    {"js": "(() => { const s = [...document.querySelectorAll('select')].find((x) => [...x.options].some((o) => o.value === 'auto')); s.value = 'auto'; s.dispatchEvent(new Event('change', { bubbles: true })); return 1; })()", "wait": 1500},
    # Review: group lines and hover text
    {"js": "setTab('duplicates'); " + until("S.groups && document.querySelector('.group')"), "wait": 1500},
    {"name": "03-review", "js": "[...document.querySelectorAll('.group')].map((g) => ({ reason: g.querySelector('.reason').textContent, hover: [...g.querySelectorAll('.photo')].map((p) => p.title) }))", "wait": 500},
    {"js": "(() => { const g = S.groups.find((x) => x.category === 'scene'); openViewer(shownGroups(), g, g.members[g.members.length - 1]); return g.members.map((m) => m.rel_path); })()", "wait": 3500},
    {"name": "04-viewer-why", "js": why_text.format(sel=J("#viewer-why")), "wait": 300},
    {"js": "closeViewer(); startJob('scenes', { scene_pick: 'best' }).then(() => 1)", "wait": 500},
    {"js": done, "wait": 1500},
    {"js": "setTab('duplicates'); " + until("S.groups && document.querySelector('.group')"), "wait": 1500},
    {"name": "05-review-best-only", "js": "[...document.querySelectorAll('.group')].map((g) => ({ reason: g.querySelector('.reason').textContent, hover: [...g.querySelectorAll('.photo')].map((p) => p.title) }))", "wait": 500},
    {"js": "(() => { const g = S.groups.find((x) => x.category === 'scene'); const m = g.members.find((x) => x.role === 'move'); openViewer(shownGroups(), g, m); return m.rel_path; })()", "wait": 3500},
    {"name": "06-viewer-set-aside", "js": why_text.format(sel=J("#viewer-why")), "wait": 300},
    # "Keep this" from the panel (the viewer's own keep), then the panel again
    {"js": "(() => { const b = [...document.querySelectorAll('#viewer-why .why-acts button')].find((x) => x.textContent === 'Keep this'); b.click(); return 1; })()", "wait": 3000},
    {"name": "07-viewer-kept-by-hand", "js": why_text.format(sel=J("#viewer-why")), "wait": 300},
    {"js": "closeViewer(); 1", "wait": 300},
    # Edit: auto adjust all
    {"js": "setTab('colour'); " + until("S.photos"), "wait": 1500},
    {"js": "startJob('auto').then(() => 1)", "wait": 500},
    {"js": done, "wait": 3000},
    {"name": "08-edit-after-auto", "js": did_lines, "wait": 500},
    {"js": "(() => { const l = [...document.querySelectorAll('.what-did .did-line')].find((d) => d.textContent.includes('bright windows')); l.querySelector('button').click(); return 1; })()", "wait": 2500},
    {"name": "09-edit-narrowed", "js": "[...document.querySelectorAll('.grid .shot .name')].map((n) => n.textContent)", "wait": 300},
    {"js": "S.editIds = null; " + edit("7C2A1305"), "wait": 2000},
    {"js": until("document.querySelector('.editor-panel .why-item')") + ".then(() => 1)", "wait": 3500},
    {"name": "10-editor-1305", "js": scroll_why, "wait": 800},
    {"js": why_text.format(sel=J(".editor-panel")), "wait": 200},
    # Undo the highlights from the panel: the slider must follow, and the panel say so
    {"js": "(() => { const it = [...document.querySelectorAll('.editor-panel .why-item')].find((x) => x.querySelector('.why-label').firstChild.textContent === 'Highlights'); it.querySelector('.why-acts button').click(); return 1; })()", "wait": 6000},
    {"name": "11-editor-highlights-undone", "js": "(() => ({ slider: [...document.querySelectorAll('.slider')].find((r) => r.querySelector('label span').textContent.startsWith('Highlights')).querySelector('.val').textContent, why: " + why_text.format(sel=J(".editor-panel")) + " }))()", "wait": 500},
    {"js": scroll_why, "wait": 300},
    {"name": "12-help", "js": "(() => { document.querySelector('.editor-panel .why-how').click(); return document.querySelector('#help section.on h2').textContent; })()", "wait": 800},
    {"js": "$('help').hidden = true; 1", "wait": 200},
    {"js": edit("179A1253"), "wait": 1500},
    {"js": until("document.querySelector('.editor-panel .why-item')") + ".then(() => 1)", "wait": 3500},
    {"name": "13-editor-1253", "js": scroll_why, "wait": 800},
    {"js": why_text.format(sel=J(".editor-panel")), "wait": 200},
    {"js": edit("7C2A1280"), "wait": 1500},
    {"js": until("document.querySelector('.editor-panel .why-item')") + ".then(() => 1)", "wait": 3500},
    {"name": "14-editor-1280", "js": scroll_why, "wait": 800},
    {"js": why_text.format(sel=J(".editor-panel")), "wait": 200},
    # The editor's own Auto adjust on one photo, after Reset
    {"js": edit("7C2A1295"), "wait": 2000},
    {"js": "(() => { [...document.querySelectorAll('.editor-panel button')].find((b) => b.textContent === 'Reset').click(); return 1; })()", "wait": 2500},
    {"js": "(() => { [...document.querySelectorAll('.editor-panel button')].find((b) => b.textContent === 'Auto adjust').click(); return 1; })()", "wait": 7000},
    {"name": "14b-editor-own-auto", "js": scroll_why, "wait": 800},
    {"js": why_text.format(sel=J(".editor-panel")), "wait": 200},
    {"js": "S.editing = null; render(); 1", "wait": 800},
    # All photos: a large photo with its Why, and one set aside by hand
    {"js": "setTab('photos'); " + until("S.all && document.querySelector('.grid .shot')"), "wait": 1200},
    {"js": "(() => { [...document.querySelectorAll('.grid .shot')].find((s) => s.title.includes('7C2A1343')).click(); return 1; })()", "wait": 3000},
    {"name": "15-all-photos-large", "js": why_text.format(sel=J("#modal")), "wait": 300},
    {"js": "closeModal(); api('/api/role', { root: S.root, file_ids: [S.all.find((p) => p.rel_path.startsWith('179A1232')).file_id], role: 'move' }).then(() => 1)", "wait": 500},
    # Move aside (the confirmation dialog is skipped: the job is started directly)
    {"js": "startJob('apply').then(() => 1)", "wait": 500},
    {"js": done, "wait": 1500},
    {"js": "S.filter = 'aside'; setTab('duplicates'); " + until("S.aside && S.groups"), "wait": 2500},
    {"name": "16-in-dupes", "js": "[...document.querySelectorAll('.shot.aside')].map((s) => s.title)", "wait": 300},
    {"js": "(() => { document.querySelector('.shot.aside').click(); return 1; })()", "wait": 2000},
    {"name": "17-dupes-large", "js": "document.querySelector('#modal .why') && document.querySelector('#modal .why').textContent", "wait": 300},
    {"js": "closeModal(); setTab('overview'); 1", "wait": 300},
    {"js": "startJob('fix').then(() => 1)", "wait": 500},
    {"js": done, "wait": 2000},
    {"name": "18-overview-end", "js": "({ did: " + did_lines + ", to_write: S.summary.to_write, fixed: S.summary.fixed })", "wait": 800},
]
(S / "why_steps.json").write_text(json.dumps(steps, indent=1), encoding="utf-8")
print(len(steps), "steps")
