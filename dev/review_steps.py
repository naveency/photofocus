"""Write the steps files that drive the app through reviewing and picking the
work up again: <scratch>\\<name>-review-1.json to -5.json, one per
sitting. Run the app once with each, in order, on the same folder; the app is
closed between them, which is the point.

  1  open, scan, Review: "Looks right" on a group, a pick changed in another,
     Enter in the large view, the "Not reviewed" filter; Edit: three photos
     gone through in the editor, the grid's ticks, "Show not reviewed", two
     ticked and marked; then a photo left open in the editor.
  2  open: the Overview offers the editor's photo; "Continue"; then the
     Review tab is left showing "Not reviewed".
  3  open: the Overview offers the review; "Continue"; scan again (the ticks
     stay); "Mark all as reviewed"; RAW source, "Write corrected copies".
  4  (needs a dozen groups) ticks taken off groups 8 to 12 and the 10th ticked
     again, by the page's own function, so the folder is left mid-list.
  5  open: "Continue" comes to the 11th group, the first still to do after
     the one last worked on; the large view there, Enter, and a reviewed one.
"""
import json
import sys
from pathlib import Path

S = Path(sys.argv[1])
name = sys.argv[2]
folder = str(S / name)
J = json.dumps

wait = lambda cond, value="1": (  # noqa: E731
    f"new Promise((r) => {{ const t = setInterval(() => {{ if ({cond}) {{ clearInterval(t); r({value}); }} }}, 100); }})")
done = ("new Promise((r) => { const t = setInterval(() => { if (!busy()) { clearInterval(t); setTimeout(() => "
        "r({ action: S.job.action, state: S.job.state, seconds: S.job.seconds, error: S.job.error }), 1200); } }, 200); })")
opened = (f"api('/api/library/add', {{ path: {J(folder)} }}).then((r) => {{ S.folders = r.folders; "
          f"return selectFolder(r.folders.find((f) => samePath(f.path, {J(folder)})).path); }})"
          ".then(() => ({ indexed: S.summary.indexed, review: S.summary.review, place: S.summary.place, resume: S.resume }))")
row = "({ row: $('review-row') ? $('review-row').textContent : null, review: S.summary.review, at: S.at })"
heads = ("[...document.querySelectorAll('.group')].slice(0, 8).map((g) => g.querySelector('h3').textContent + ' | ' + "
         "(g.querySelector('.reviewed-mark') ? 'REVIEWED' : g.querySelector('.btn.ok') ? 'to do' : 'own'))")
key = lambda k: f"window.dispatchEvent(new KeyboardEvent('keydown', {{ key: {J(k)}, bubbles: true }})); 1"  # noqa: E731
seen = "({ seen: S.photos.filter((p) => p.seen).map((p) => p.rel_path), review: S.summary.review, bar: (document.querySelector('.seen-bar') || {}).textContent })"
top = ("(() => { const v = $('view').getBoundingClientRect(); const g = [...document.querySelectorAll('.group')].find((e) => e.getBoundingClientRect().bottom > v.top + 5); "
       "return { tab: S.tab, filter: S.filter, show: S.reviewShow, scroll: Math.round($('view').scrollTop), firstInView: g ? g.querySelector('h3').textContent + (g.querySelector('.reviewed-mark') ? ' REVIEWED' : ' to do') : null, "
       "index: g ? [...document.querySelectorAll('.group')].indexOf(g) : -1 }; })()")
stored = "api(`/api/summary?${query({ root: S.root })}`).then((s) => ({ place: s.place, review: s.review }))"

one = [
    {"name": "1-01-opened", "js": opened, "wait": 1200},
    {"js": "startJob('scan').then(() => 1)", "wait": 500},
    {"name": "1-02-scanned", "js": done, "wait": 1500},
    {"js": "({ review: S.summary.review, groups: S.summary.summary.groups, banner: document.querySelector('.next-banner').textContent, step2: document.querySelectorAll('.step')[1].textContent })", "wait": 100},
    {"js": "setTab('duplicates'); " + wait("S.groups", "S.groups.map((g) => `${g.category}:${g.members.length}${g.reviewed ? ' reviewed' : ''}`)"), "wait": 1500},
    {"name": "1-03-review-tab", "js": row, "wait": 300},
    {"js": "document.querySelector('.group .btn.ok').click(); 1", "wait": 1200},
    {"name": "1-04-looks-right", "js": row, "wait": 300},
    {"js": heads, "wait": 100},
    {"js": top, "wait": 100},
    # a pick changed in the first group still to do
    {"js": "(() => { const g = [...document.querySelectorAll('.group')].find((e) => e.querySelector('.btn.ok')); const b = [...g.querySelectorAll('.photo .btn')][0]; const t = b.textContent; b.click(); return t; })()", "wait": 1500},
    {"name": "1-05-pick-changed", "js": row, "wait": 300},
    {"js": heads, "wait": 100},
    # the large view on the next group to do, and Enter
    {"js": "(() => { const g = [...document.querySelectorAll('.group')].find((e) => e.querySelector('.btn.ok')); if (!g) return 'none left'; g.querySelector('.pic').click(); return $('viewer-cap').textContent + ' | ' + $('viewer-ok').textContent; })()", "wait": 1500},
    {"name": "1-06-viewer", "js": "1", "wait": 300},
    {"js": key("Enter"), "wait": 1500},
    {"name": "1-07-viewer-enter", "js": "$('viewer').hidden ? 'closed' : $('viewer-cap').textContent + ' | ' + $('viewer-ok').textContent", "wait": 300},
    {"js": key("Escape"), "wait": 800},
    {"js": row, "wait": 100},
    {"js": "[...document.querySelectorAll('#review-row .chip')].find((c) => c.textContent.startsWith('Not reviewed')).click(); 1", "wait": 1200},
    {"name": "1-08-not-reviewed", "js": heads, "wait": 300},
    {"js": "[...document.querySelectorAll('#review-row .chip')].find((c) => c.textContent.startsWith('Reviewed')).click(); 1", "wait": 1200},
    {"name": "1-09-reviewed", "js": heads, "wait": 300},
    # a tick taken off again, and put back
    {"js": "document.querySelector('.group .link-btn').click(); 1", "wait": 1000},
    {"js": row, "wait": 100},
    {"js": "document.querySelector('.group .btn.ok').click(); 1", "wait": 1000},
    {"js": row, "wait": 100},
    {"js": "[...document.querySelectorAll('#review-row .chip')].find((c) => c.textContent === 'All').click(); 1", "wait": 800},
    # Edit
    {"js": "setTab('colour'); " + wait("S.photos", "S.photos.length"), "wait": 2500},
    {"name": "1-10-edit-grid", "js": seen, "wait": 300},
    {"js": "document.querySelector('.grid .shot').click(); 1", "wait": 2500},
    {"name": "1-11-editor", "js": "document.querySelector('.editor-panel').textContent.slice(0, 220)", "wait": 300},
    {"js": "$('edit-next').click(); 1", "wait": 2500},
    {"js": "$('edit-next').click(); 1", "wait": 2500},
    {"name": "1-12-editor-third", "js": "document.querySelector('.editor-panel').textContent.slice(0, 220)", "wait": 300},
    {"js": key("Escape"), "wait": 2000},
    {"name": "1-13-grid-ticks", "js": seen, "wait": 300},
    {"js": "$('show-unseen').click(); 1", "wait": 1500},
    {"name": "1-14-show-not-reviewed", "js": "({ shown: document.querySelectorAll('.grid .shot').length, bar: document.querySelector('.only-bar').textContent })", "wait": 300},
    # two ticked and marked reviewed with the button
    {"js": "(() => { const t = [...document.querySelectorAll('.grid .shot .tick')].slice(0, 2); for (const x of t) x.click(); return t.length; })()", "wait": 500},
    {"js": "[...document.querySelectorAll('.selbar button')].find((b) => b.textContent.includes('Reviewed')).click(); 1", "wait": 1500},
    {"name": "1-15-marked-by-button", "js": "({ shown: document.querySelectorAll('.grid .shot').length, review: S.summary.review })", "wait": 300},
    {"js": "[...document.querySelectorAll('.only-bar button')].find((b) => b.textContent === 'Show every photo').click(); 1", "wait": 1000},
    # leave one open in the editor, and close the app
    {"js": "(() => { const s = [...document.querySelectorAll('.grid .shot')]; const el = s[Math.min(9, s.length - 1)]; el.click(); return el.title; })()", "wait": 2500},
    {"name": "1-16-left-open", "js": stored, "wait": 500},
]

two = [
    {"name": "2-01-opened", "js": opened, "wait": 1500},
    {"js": "({ bar: (document.querySelector('.resume-bar') || {}).textContent, step2: document.querySelectorAll('.step')[1].textContent.slice(0, 260), step5: [...document.querySelectorAll('.step')].find((s) => s.textContent.includes('Write corrected copies')).textContent.slice(0, 420) })", "wait": 100},
    # looking at the Overview is not a move: the place stays as it was left
    {"js": stored, "wait": 1000},
    {"js": "$('resume').click(); " + wait("S.photos && S.editing !== null", "({ tab: S.tab, open: S.photos[S.editing].rel_path })"), "wait": 3000},
    {"name": "2-02-continued-editor", "js": "document.querySelector('.editor-panel').textContent.slice(0, 220)", "wait": 300},
    {"js": "setTab('duplicates'); " + wait("S.groups", "S.groups.length"), "wait": 1500},
    {"js": "[...document.querySelectorAll('#review-row .chip')].find((c) => c.textContent.startsWith('Not reviewed')).click(); 1", "wait": 1500},
    {"name": "2-03-left-on-review", "js": row, "wait": 800},
    {"js": stored, "wait": 300},
]

three = [
    {"name": "3-01-opened", "js": opened, "wait": 1500},
    {"js": "({ bar: (document.querySelector('.resume-bar') || {}).textContent })", "wait": 100},
    {"js": "$('resume').click(); " + wait("S.groups", "S.groups.length"), "wait": 2000},
    {"name": "3-02-continued-review", "js": top, "wait": 300},
    {"js": row, "wait": 100},
    # scan again: the ticks stay
    {"js": "startJob('scan').then(() => 1)", "wait": 500},
    {"js": done, "wait": 1500},
    {"js": "setTab('duplicates'); " + wait("S.groups", "S.groups.length"), "wait": 1500},
    {"name": "3-03-after-rescan", "js": row, "wait": 300},
    {"js": "[...document.querySelectorAll('#review-row button')].find((b) => b.textContent === 'Mark all as reviewed').click(); 1", "wait": 800},
    {"name": "3-04-mark-all-asked", "js": "$('modal').textContent.slice(0, 300)", "wait": 300},
    {"js": "$('modal-ok').click(); 1", "wait": 1500},
    {"name": "3-05-all-reviewed", "js": row, "wait": 300},
    {"js": "setTab('overview'); " + wait("S.summary && S.tab === 'overview'"), "wait": 1500},
    {"name": "3-06-overview", "js": "({ banner: document.querySelector('.next-banner').textContent, step2: document.querySelectorAll('.step')[1].textContent.slice(0, 260), resume: !!document.querySelector('.resume-bar') })", "wait": 300},
    # the rest of the flow: RAW source, copies
    {"js": "(() => { const s = [...document.querySelectorAll('select')].find((x) => [...x.options].some((o) => o.value === 'auto')); if (!s) return 'no RAW choice'; s.value = 'auto'; s.dispatchEvent(new Event('change', { bubbles: true })); return 'auto'; })()", "wait": 1500},
    {"js": "startJob('fix').then(() => 1)", "wait": 500},
    {"name": "3-07-written", "js": done, "wait": 1500},
    {"js": "refresh().then(() => ({ to_write: S.summary.to_write, fixed: S.summary.fixed, review: S.summary.review }))", "wait": 1500},
    {"name": "3-08-overview-end", "js": stored, "wait": 500},
]

# Left in the middle of the list: ticks taken off groups 8 to 12, then group 10
# ticked, which makes it the one last worked on.
four = [
    {"name": "4-01-opened", "js": opened, "wait": 1500},
    {"js": "setTab('duplicates'); " + wait("S.groups", "S.groups.length"), "wait": 1500},
    {"js": "[...document.querySelectorAll('#review-row .chip')].find((c) => c.textContent === 'All').click(); 1", "wait": 1000},
    {"js": "(async () => { for (const g of S.groups.slice(7, 12)) await markGroup(g, false); await markGroup(S.groups[9], true); return S.groups.map((g, i) => (g.reviewed ? '' : i)).filter((x) => x !== ''); })()", "wait": 1500},
    {"name": "4-02-left-in-the-middle", "js": stored, "wait": 500},
]
# "Continue" comes to the first group still to do after it (the 11th), and the large view opens on it.
five = [
    {"name": "5-01-opened", "js": opened, "wait": 1500},
    {"js": "({ bar: (document.querySelector('.resume-bar') || {}).textContent, banner: document.querySelector('.next-banner').textContent })", "wait": 100},
    {"js": "$('resume').click(); " + wait("S.groups", "S.groups.length"), "wait": 2500},
    {"name": "5-02-continued-in-the-middle", "js": top, "wait": 300},
    {"js": "(() => { const g = [...document.querySelectorAll('.group')].find((e) => e.querySelector('.btn.ok')); g.querySelector('.pic').click(); return $('viewer-cap').textContent + ' | ' + $('viewer-ok').textContent; })()", "wait": 2000},
    {"name": "5-03-viewer", "js": "1", "wait": 300},
    {"js": key("Enter"), "wait": 1500},
    {"name": "5-04-viewer-next", "js": "$('viewer-cap').textContent + ' | ' + $('viewer-ok').textContent", "wait": 300},
    {"js": key("ArrowUp"), "wait": 1200},
    {"name": "5-05-viewer-reviewed-one", "js": "$('viewer-cap').textContent + ' | ' + $('viewer-ok').textContent", "wait": 300},
    {"js": key("Escape"), "wait": 800},
    {"js": row, "wait": 100},
]

for n, steps in enumerate((one, two, three, four, five), 1):
    (S / f"{name}-review-{n}.json").write_text(json.dumps(steps, indent=1), encoding="utf-8")
    print(n, len(steps), "steps")
