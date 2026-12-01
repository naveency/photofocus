"""Write the steps file that drives the app through the whole flow on any folder:
open, scan, automatic RAW source (when it has RAW files), "Auto adjust all" and
its dialog, "Write corrected copies", then the editor on the photos given the
most shadows and the most highlights.

    flow_steps.py <scratch> <folder name under scratch>

Writes <scratch>\\<name>-steps.json. See "Driving the app" in CLAUDE.md."""
import json
import sys
from pathlib import Path

S = Path(sys.argv[1])
name = sys.argv[2]
folder = str(S / name)
J = json.dumps


def done(action):
    """Resolves when the job `action` has ended (a job started by a click is
    not there yet when the next step runs, so the action is waited for too)."""
    return ("new Promise((r) => { const t = setInterval(() => { "
            f"if (S.job && S.job.action === {J(action)} && S.job.id && !busy()) {{ clearInterval(t); setTimeout(() => "
            "r({ action: S.job.action, state: S.job.state, seconds: S.job.seconds, log: (S.job.log || []).slice(-6), "
            "error: S.job.error }), 1200); } }, 300); })")


click = lambda text: (f"(() => {{ const b = [...document.querySelectorAll('button')].find((x) => x.textContent.trim() === {J(text)}); "
                      "if (!b) return 'no such button'; if (b.disabled) return 'disabled'; b.click(); return 'clicked'; })()")
photos = "api(`/api/photos?${query({ root: S.root })}`).then((d) => d.photos)"
editing = lambda pick: (f"(() => {{ const v = (p) => {pick}; let best = -1, at = 0; "
                        "S.photos.forEach((p, i) => { if (p.kind !== 'video' && v(p) > at) { at = v(p); best = i; } }); "
                        "if (best < 0) return null; S.editing = best; render(); "
                        "return { rel: S.photos[best].rel_path, adj: S.photos[best].adj, note: S.photos[best].fixed_note }; })()")

steps = [
    {"name": "01-opened", "js": f"api('/api/library/add', {{ path: {J(folder)} }}).then((r) => {{ S.folders = r.folders; return selectFolder(r.folders.find((f) => samePath(f.path, {J(folder)})).path); }}).then(() => 1)", "wait": 1500},
    {"name": "scan-start", "js": click("Scan this folder"), "wait": 500},
    {"name": "02-scanned", "js": done("scan"), "wait": 1500},
    {"name": "summary", "js": "({ files: S.summary.files, raw: S.summary.raw, to_write: S.summary.to_write })", "wait": 100},
    {"name": "03-raw-source", "js": "(() => { const s = [...document.querySelectorAll('select')].find((x) => [...x.options].some((o) => o.value === 'auto')); "
                                    "if (!s) return 'no RAW choice shown'; s.value = 'auto'; s.dispatchEvent(new Event('change', { bubbles: true })); return 'auto chosen'; })()", "wait": 2000},
    {"name": "raw", "js": "S.summary.raw", "wait": 100},
    {"name": "edit-tab", "js": "setTab('colour'); new Promise((r) => { const t = setInterval(() => { if (S.photos) { clearInterval(t); r(S.photos.length); } }, 100); })", "wait": 3000},
    {"name": "04-edit-before", "js": "1", "wait": 500},
    {"name": "auto-click", "js": click("Auto adjust all"), "wait": 600},
    {"name": "05-auto-dialog", "js": "({ title: $('modal-title').textContent, hidden: $('modal').hidden })", "wait": 300},
    {"name": "auto-ok", "js": "$('modal-ok').click(); 1", "wait": 500},
    {"name": "06-auto-done", "js": done("auto"), "wait": 3000},
    {"name": "auto-figures", "js": photos + ".then((ps) => { const n = (k, f) => ps.filter((p) => p.adj && f(p.adj[k] || 0)).length; "
                                   "return { photos: ps.length, auto: ps.filter((p) => p.auto).length, brighter: n('exposure', (v) => v > 0), darker: n('exposure', (v) => v < 0), "
                                   "contrast: n('contrast', (v) => v), highlights: n('highlights', (v) => v), shadows: n('shadows', (v) => v), "
                                   "shadows_full: n('shadows', (v) => v >= 0.5), leveled: n('angle', (v) => v) }; })", "wait": 200},
    {"name": "auto-card", "js": "[...document.querySelectorAll('.card')].filter((c) => /auto adjust did/i.test(c.textContent)).map((c) => c.innerText.slice(0, 1500))", "wait": 200},
    {"name": "write-click", "js": click("Write corrected copies"), "wait": 500},
    {"name": "07-written", "js": done("fix"), "wait": 3000},
    {"name": "written-figures", "js": photos + ".then((ps) => { const by = {}; ps.forEach((p) => { const k = !p.fixed ? 'NOT WRITTEN' : /RawTherapee/.test(p.fixed_note || '') ? 'RawTherapee' : 'other'; "
                                      "by[k] = (by[k] || 0) + 1; }); return { by, stale: ps.filter((p) => p.fixed_stale).length, "
                                      "not_written: ps.filter((p) => !p.fixed).map((p) => p.rel_path).slice(0, 20) }; })", "wait": 200},
    {"name": "08-overview", "js": "setTab('overview'); refresh().then(() => ({ to_write: S.summary.to_write, fixed: S.summary.fixed }))", "wait": 2500},
    {"name": "edit-again", "js": "setTab('colour'); new Promise((r) => { const t = setInterval(() => { if (S.photos) { clearInterval(t); r(S.photos.length); } }, 100); })", "wait": 3000},
    {"name": "09-most-shadows", "js": editing("(p.adj && p.adj.shadows) || 0"), "wait": 9000},
    {"name": "10-most-highlights", "js": editing("-((p.adj && p.adj.highlights) || 0)"), "wait": 9000},
    {"name": "11-grid", "js": "S.editing = null; render(); 1", "wait": 2500},
]
out = S / f"{name}-steps.json"
out.write_text(json.dumps(steps, indent=1), encoding="utf-8")
print(len(steps), "steps ->", out)
