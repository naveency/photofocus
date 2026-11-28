'use strict';

// ---------------------------------------------------------------- helpers
const $ = (id) => document.getElementById(id);

/** Build an element. Text is always set as text, never as HTML. */
function h(tag, attrs, ...kids) {
  const el = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs || {})) {
    if (v === null || v === undefined || v === false) continue;
    if (k === 'class') el.className = v;
    else if (k.startsWith('on')) el.addEventListener(k.slice(2), v);
    else if (k === 'dataset') Object.assign(el.dataset, v);
    else if (k in el && k !== 'list') el[k] = v;
    else el.setAttribute(k, v);
  }
  for (const kid of kids.flat()) {
    if (kid === null || kid === undefined || kid === false) continue;
    el.append(kid.nodeType ? kid : document.createTextNode(String(kid)));
  }
  return el;
}

function bytes(n) {
  let f = Number(n) || 0;
  for (const unit of ['B', 'KB', 'MB', 'GB', 'TB']) {
    if (f < 1024 || unit === 'TB') return unit === 'B' ? `${f} B` : `${f.toFixed(1)} ${unit}`;
    f /= 1024;
  }
  return '';
}
const plural = (n, one, many) => `${n} ${n === 1 ? one : (many || one + 's')}`;

const S = {
  base: '', token: '', stamp: Date.now(),
  folders: [], root: null, tab: 'overview',
  summary: null, groups: null, photos: null, photoMeta: null,
  filter: 'all', editing: null, job: null,
  across: false, pairs: null, layout: 'year/month', rename: false,
};

async function api(path, body) {
  const res = await fetch(S.base + path, {
    method: body ? 'POST' : 'GET',
    headers: body ? { 'X-Token': S.token, 'Content-Type': 'application/json' } : { 'X-Token': S.token },
    body: body ? JSON.stringify(body) : undefined,
  });
  const data = await res.json().catch(() => ({}));
  if (!res.ok) throw new Error(data.error || `request failed (${res.status})`);
  return data;
}
const query = (o) => new URLSearchParams(o).toString();
const imgUrl = (kind, id, extra) =>
  `${S.base}/img?${query({ root: S.root, id, kind, t: S.token, v: S.stamp, ...(extra || {}) })}`;
const fileUrl = (id) => `${S.base}/file?${query({ root: S.root, id, t: S.token })}`;

let toastTimer = 0;
function toast(message) {
  $('toast').textContent = message;
  $('toast').hidden = false;
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => { $('toast').hidden = true; }, 4500);
}

/** A confirmation dialog. Resolves true only when the action button is pressed. */
function ask({ title, body, ok, danger, info }) {
  return new Promise((resolve) => {
    $('modal-title').textContent = title;
    $('modal-body').replaceChildren(body);   // text, or an element
    $('modal-ok').textContent = ok;
    $('modal-ok').className = `btn ${danger ? 'danger' : 'primary'}`;
    $('modal-cancel').hidden = !!info;       // an information box has nothing to cancel
    $('modal').hidden = false;
    const done = (answer) => {
      $('modal').hidden = true;
      $('modal-ok').onclick = $('modal-cancel').onclick = null;
      resolve(answer);
    };
    $('modal-ok').onclick = () => done(true);
    $('modal-cancel').onclick = () => done(false);
    (info ? $('modal-ok') : $('modal-cancel')).focus();
  });
}

function showAbout() {
  const body = h('div', {},
    h('p', {}, 'Cleans up a folder of photos and videos. The name spells out what it does:'),
    (S.acronym || []).map(([letter, text, done]) => h('div', { class: 'about-row' },
      h('b', {}, letter), h('span', {}, text, done ? null : h('span', { class: 'muted' }, '  (planned)')))),
    h('p', {}, `Version ${S.version}. Everything runs on this computer; no photo leaves it.`));
  ask({ title: 'Photo Focus', body, ok: 'Close', info: true });
}

// ---------------------------------------------------------------- library
async function loadLibrary() {
  S.folders = (await api('/api/library')).folders;
  renderFolders();
}

function renderFolders() {
  const nav = $('folders');
  nav.replaceChildren(...S.folders.map((f) => {
    const sub = !f.exists ? 'folder not found'
      : !f.indexed ? 'not scanned yet'
      : `${plural(f.files, 'file')}${f.to_move ? ` · ${f.to_move} to set aside` : ''}`;
    return h('button', {
      class: `folder${f.path === S.root ? ' on' : ''}${f.exists ? '' : ' missing'}`,
      title: f.path, onclick: () => selectFolder(f.path),
    }, h('span', { class: 'name' }, f.name), h('span', { class: 'sub' }, sub));
  }));
  if (!S.folders.length) nav.append(h('div', { class: 'side-foot' }, 'No folder open.'));
  $('across').hidden = S.folders.length < 2;
  $('across').classList.toggle('on', S.across);
}

async function addFolder() {
  const picked = await window.host.pickFolder();
  if (!picked) return;
  try {
    S.folders = (await api('/api/library/add', { path: picked })).folders;
    const added = S.folders.find((f) => f.path.toLowerCase() === picked.toLowerCase());
    await selectFolder(added ? added.path : picked);
  } catch (e) { toast(e.message); }
}

async function selectFolder(path) {
  S.across = false;
  S.root = path;
  S.tab = 'overview';
  S.summary = S.groups = S.photos = null;
  S.editing = null;
  S.filter = 'all';
  S.stamp = Date.now();
  renderFolders();
  await refresh();
}

async function refresh() {
  if (!S.root) return render();
  try {
    S.summary = await api(`/api/summary?${query({ root: S.root })}`);
  } catch (e) {
    S.summary = { indexed: false, error: e.message, usage: {} };
  }
  render();
}

// ---------------------------------------------------------------- frame
function render() {
  const view = $('view');
  view.className = '';
  if (S.across) { viewAcross(view); return; }
  if (!S.root) {
    $('folder-name').textContent = 'Photo Focus';
    $('folder-path').textContent = '';
    $('tabs').hidden = true;
    view.replaceChildren(h('div', { class: 'empty' },
      h('h1', {}, 'Clean up a folder of photos'),
      h('p', {}, 'Find duplicates, keep the best shot of every burst, and write colour-corrected copies. ' +
        'Your original files are never changed, and nothing is deleted: duplicates are moved aside ' +
        'and can be put back.'),
      h('p', {}, 'Everything the app knows about a folder is kept inside that folder. When you close the app ' +
        'it remembers nothing; open the folder again and it picks up where you left off.'),
      h('button', { class: 'btn primary', onclick: addFolder }, 'Open a folder')));
    return;
  }
  const folder = S.folders.find((f) => f.path === S.root);
  $('folder-name').textContent = folder ? folder.name : S.root;
  $('folder-path').textContent = S.root;
  $('tabs').hidden = false;
  for (const b of $('tabs').children) b.classList.toggle('on', b.dataset.tab === S.tab);

  if (!S.summary) { view.replaceChildren(h('p', { class: 'muted' }, 'Loading…')); return; }
  if (S.summary.error) { view.replaceChildren(h('div', { class: 'empty' }, h('p', {}, S.summary.error))); return; }
  if (!S.summary.indexed && S.tab !== 'cleanup') {
    view.replaceChildren(h('div', { class: 'empty' },
      h('h1', {}, 'This folder has not been scanned'),
      h('p', {}, 'Scanning indexes the photos and videos, finds the duplicates and picks the best shot in ' +
        'each burst. It changes nothing in the folder apart from adding a .photofocus index.'),
      h('button', { class: 'btn primary', onclick: () => startJob('scan') }, 'Scan this folder')));
    return;
  }
  ({ overview: viewOverview, duplicates: viewDuplicates, colour: viewColour, cleanup: viewCleanup })[S.tab](view);
}

function setTab(tab) {
  S.tab = tab;
  S.editing = null;
  if (tab === 'duplicates') S.groups = null;   // always fresh: picks may have changed elsewhere
  if (tab === 'colour') S.photos = null;
  refresh();
}

// ---------------------------------------------------------------- jobs
const busy = () => S.job && S.job.state === 'running';

async function startJob(action, options) {
  if (busy()) { toast('Wait for the current job to finish, or stop it.'); return; }
  try {
    S.job = await api('/api/job', { root: S.root, action, options: options || {} });
  } catch (e) { toast(e.message); return; }
  pollJob();
}

function pollJob() {
  renderJob();
  if (!busy()) { jobEnded(); return; }
  setTimeout(async () => {
    try { S.job = await api(`/api/job?${query({ id: S.job.id })}`); } catch (e) { /* keep polling */ }
    pollJob();
  }, 350);
}

function renderJob() {
  const j = S.job;
  $('jobbar').hidden = !j;
  if (!j) return;
  const running = j.state === 'running';
  $('jobbar').classList.toggle('failed', j.state === 'failed');
  $('job-stop').hidden = !running;
  $('job-close').hidden = running;
  if (running) {
    $('job-stage').textContent = j.stage;
    $('job-count').textContent = j.total ? `${j.done} of ${j.total}` : '';
    $('job-fill').style.width = j.total ? `${Math.round(100 * j.done / j.total)}%` : '4%';
  } else {
    $('job-stage').textContent = { done: 'Done.', failed: 'Failed.', cancelled: 'Stopped.' }[j.state] || j.state;
    $('job-count').textContent = j.error || j.log.slice(-3).join('  ·  ');
    $('job-fill').style.width = '100%';
  }
}

async function jobEnded() {
  S.stamp = Date.now();
  S.groups = S.photos = null;
  S.editing = null;
  await loadLibrary().catch(() => {});
  if (S.job && S.job.root === S.root) await refresh();
}

// ---------------------------------------------------------------- across folders
function showAcross() {
  S.across = true;
  S.root = null;
  S.pairs = null;
  renderFolders();
  render();
}

async function loadPairs() {
  try { S.pairs = await api('/api/across'); } catch (e) { S.pairs = { pairs: [], error: e.message }; }
  if (S.across) render();
}

function viewAcross(view) {
  $('folder-name').textContent = 'Duplicates across folders';
  $('folder-path').textContent = 'Files that are byte-for-byte identical in two of your folders';
  $('tabs').hidden = true;
  if (!S.pairs) { view.replaceChildren(h('p', { class: 'muted' }, 'Comparing folders…')); loadPairs(); return; }
  const d = S.pairs;
  const name = (p) => (S.folders.find((f) => f.path === p) || { name: p }).name;
  if (!d.pairs.length) {
    view.replaceChildren(h('div', { class: 'empty' },
      h('h1', {}, 'No file is in two folders'),
      h('p', {}, d.error || (d.scanned < d.folders
        ? `Only scanned folders are compared: ${d.scanned} of ${d.folders} have been scanned.`
        : 'Each scanned folder holds different files, or the shared ones are already set aside.'))));
    return;
  }
  const resolve = async (keep, aside, files, size) => {
    const ok = await ask({
      title: `Set aside ${plural(files, 'copy', 'copies')} in ${name(aside)}?`,
      body: `Every file in "${name(aside)}" that also exists in "${name(keep)}" is marked to be set aside ` +
        `(${bytes(size)}). Nothing moves yet: open "${name(aside)}" to review them under Duplicates, ` +
        'then press "Move duplicates" there.',
      ok: 'Mark them',
    });
    if (!ok) return;
    try {
      const r = await api('/api/across/resolve', { keep, aside });
      toast(`${plural(r.marked, 'file')} marked in ${name(aside)}. Open that folder to move them.`);
    } catch (e) { toast(e.message); }
    S.pairs = null;
    await loadLibrary().catch(() => {});
    render();
  };
  view.replaceChildren(
    h('p', { class: 'muted' }, 'Choose which folder keeps its copies. The other folder\'s copies are marked ' +
      'to be set aside; they only move when you press "Move duplicates" in that folder.'),
    ...d.pairs.map((p) => h('div', { class: 'card' },
      h('h2', {}, `${name(p.a)}  ↔  ${name(p.b)}`),
      h('div', {}, `${plural(p.shared, 'identical file')} in both.`),
      h('div', { class: 'pair-examples' }, p.examples.map((x) => h('div', {}, `${x.a}   =   ${x.b}`)),
        p.shared > p.examples.length ? h('div', {}, `… and ${p.shared - p.examples.length} more`) : null),
      h('div', { class: 'editor-row' },
        h('button', { class: 'btn', onclick: () => resolve(p.a, p.b, p.b_files, p.b_bytes) },
          `Keep in ${name(p.a)}, set aside in ${name(p.b)} (${bytes(p.b_bytes)})`),
        h('button', { class: 'btn', onclick: () => resolve(p.b, p.a, p.a_files, p.a_bytes) },
          `Keep in ${name(p.b)}, set aside in ${name(p.a)} (${bytes(p.a_bytes)})`)))));
}

// ---------------------------------------------------------------- overview
function viewOverview(view) {
  const s = S.summary, sum = s.summary, kinds = sum.by_kind;
  const count = (k) => (kinds[k] ? kinds[k].count : 0);
  const tile = (num, label) => h('div', { class: 'tile' }, h('div', { class: 'num' }, num), h('div', { class: 'label' }, label));
  const tiles = h('div', { class: 'tiles' },
    tile(sum.total_files, `files · ${bytes(sum.total_bytes)} · ${plural(count('image'), 'photo')}, ${count('raw')} RAW, ${plural(count('video'), 'video')}`),
    tile(sum.groups, 'groups of duplicates or similar shots'),
    tile(s.to_move.files, `files to set aside · ${bytes(s.to_move.bytes)}`),
    tile(s.fixed, 'corrected copies written to _fixed'));

  const step = (n, title, text, ...acts) => h('div', { class: 'step' },
    h('div', { class: 'n' }, n),
    h('div', { class: 'what grow' }, h('b', {}, title), h('span', { class: 'muted' }, text)),
    h('div', { class: 'acts' }, acts));

  const hand = s.picks_by_hand ? ` ${plural(s.picks_by_hand, 'pick')} changed by you.` : '';
  const steps = h('div', { class: 'steps' },
    step(1, 'Scan', 'Index the folder again after adding or removing photos. Your own picks are kept.',
      h('button', { class: 'btn', onclick: () => startJob('scan') }, 'Scan again')),
    step(2, 'Review the picks',
      `${plural(sum.groups, 'group')} to look through.${hand}` +
      (sum.undecided_groups ? ` ${sum.undecided_groups} still undecided.` : ''),
      h('button', { class: 'btn', onclick: () => setTab('duplicates') }, 'Review duplicates')),
    step(3, 'Move duplicates aside',
      s.to_move.files
        ? `${plural(s.to_move.files, 'file')} (${bytes(s.to_move.bytes)}) will move to the _dupes folder. Nothing is deleted.`
        : (s.moved_aside ? `${plural(s.moved_aside, 'file')} already moved to _dupes.` : 'Nothing to move.'),
      s.undoable ? h('button', { class: 'btn', onclick: undoMoves }, `Undo last move (${s.undoable})`) : null,
      h('button', { class: 'btn primary', disabled: !s.to_move.files, onclick: applyMoves }, 'Move duplicates')),
    organiseStep(step, s),
    step(5, 'Write corrected copies',
      'Colour-corrected copies of every kept photo, plus the kept videos, go to _fixed: the set to upload. ' +
      (s.adjusted ? `${plural(s.adjusted, 'photo')} adjusted by hand.` : 'Adjust individual photos under Colour.'),
      count('raw') ? rawChoice(s.raw) : null,
      h('button', { class: 'btn', onclick: () => setTab('colour') }, 'Adjust colour'),
      h('button', { class: 'btn primary', onclick: () => startJob('fix') }, 'Write copies')));

  view.replaceChildren(tiles, steps);

  const st = s.settings;
  if (st) {
    const card = h('div', { class: 'card' }, h('h2', {},
      `Camera settings · ${plural(st.photos, 'photo')} · ${st.flags.length ? `${st.flags.length} unusual` : 'nothing unusual'}`));
    if (st.flags.length) {
      card.append(h('table', {}, h('tr', {}, h('th', {}, 'Photos'), h('th', {}, 'Unusual setting'), h('th', {}, 'Files')),
        st.flags.map((f) => h('tr', {}, h('td', { class: 'num' }, f.count), h('td', {}, f.issue),
          h('td', { class: 'muted' }, f.count === 1 ? f.first : `${f.first} … ${f.last}`)))));
    }
    card.append(h('table', {}, st.counts.map((c) => h('tr', {}, h('td', {}, c.setting),
      h('td', { class: 'muted' }, c.values.slice(0, 8).map((v) => `${v.value} (${v.count})`).join(', '))))));
    view.append(card);
  }
}

// How this folder's RAW files become pictures. The choice is kept in the folder.
function rawChoice(raw) {
  const options = [
    ['camera', 'RAW: camera\'s own picture', 'The full-size JPEG the camera stores inside every RAW. Fast, with the camera\'s colour and noise reduction.'],
    ['engine', 'RAW: develop from sensor data', raw.engine
      ? 'Converted by RawTherapee: best for big exposure or colour corrections and blown highlights. About 6 seconds a photo.'
      : 'Needs RawTherapee, which is not installed on this computer.'],
  ];
  if (raw.source === 'develop') options.push(['develop', 'RAW: plain built-in converter', 'Basic conversion, kept for cameras with no picture inside the RAW.']);
  const current = options.find((o) => o[0] === raw.source) || options[0];
  return h('select', {
    title: current[2],
    onchange: async (e) => {
      try {
        S.summary.raw = (await api('/api/option', { root: S.root, key: 'raw_source', value: e.target.value })).raw;
        S.photos = null;   // previews depend on the choice
        S.stamp = Date.now();
        toast('Copies already written will be redone the next time you write copies.');
      } catch (err) { toast(err.message); }
      render();
    },
  }, options.map(([value, label, title]) => h('option', {
    value, title, selected: value === raw.source, disabled: value === 'engine' && !raw.engine,
  }, label)));
}

function organiseStep(step, s) {
  const layout = h('select', { title: 'Folder layout', onchange: (e) => { S.layout = e.target.value; } },
    [['year/month', '2026 / 05'], ['year/month/day', '2026 / 05 / 01'], ['year', '2026']]
      .map(([value, label]) => h('option', { value, selected: value === S.layout }, label)));
  const rename = h('input', { type: 'checkbox', checked: S.rename, onchange: (e) => { S.rename = e.target.checked; } });
  return step(4, 'Organise into dated folders',
    'Move the kept photos and videos into folders by capture date. Recorded, so it can be undone.',
    s.organise_undoable ? h('button', { class: 'btn', onclick: undoOrganise }, `Undo last organise (${s.organise_undoable})`) : null,
    layout, h('label', { class: 'check', title: 'e.g. 20260501_101500_IMG_1234.JPG' }, rename, 'Date in file names'),
    h('button', { class: 'btn', onclick: organise }, 'Organise…'));
}

async function organise() {
  if (busy()) { toast('Wait for the current job to finish, or stop it.'); return; }
  let plan;
  try {
    plan = await api(`/api/organise/plan?${query({ root: S.root, layout: S.layout, rename: S.rename ? '1' : '0' })}`);
  } catch (e) { toast(e.message); return; }
  const notes = [
    plan.in_place ? `${plural(plan.in_place, 'file')} already in place.` : '',
    plan.undated ? `${plural(plan.undated, 'file')} with no capture date will stay where they are.` : '',
    plan.conflicts ? `${plural(plan.conflicts, 'file')} would collide with an existing name and will stay.` : '',
  ].filter(Boolean).join(' ');
  if (!plan.files) { toast(`Nothing to move. ${notes}`); return; }
  const body = h('div', {},
    h('div', {}, `${plural(plan.files, 'file')} will move into ${plural(plan.folders, 'folder')} inside this folder. ` +
      `Nothing is deleted, and "Undo last organise" puts them back. ${notes}`),
    h('div', { class: 'plan-list' }, plan.examples.map((m) => h('div', {}, `${m.from}  →  ${m.to}`)),
      plan.files > plan.examples.length ? h('div', {}, `… and ${plan.files - plan.examples.length} more`) : null));
  if (await ask({ title: `Organise ${plural(plan.files, 'file')}?`, body, ok: 'Organise' })) {
    startJob('organise', { layout: S.layout, rename: S.rename });
  }
}

async function undoOrganise() {
  const ok = await ask({
    title: `Put ${plural(S.summary.organise_undoable, 'file')} back?`,
    body: 'The files moved by the last "Organise" go back to where they were, with their old names.',
    ok: 'Put them back',
  });
  if (ok) startJob('organise_undo');
}

async function applyMoves() {
  const t = S.summary.to_move;
  const ok = await ask({
    title: `Move ${plural(t.files, 'file')} to _dupes?`,
    body: `${bytes(t.bytes)} of duplicates will be moved into the _dupes folder inside this folder, ` +
      'keeping their sub-folders. Nothing is deleted, and "Undo last move" puts them back.',
    ok: 'Move duplicates',
  });
  if (ok) startJob('apply');
}

async function undoMoves() {
  const ok = await ask({
    title: `Put ${plural(S.summary.undoable, 'file')} back?`,
    body: 'The files moved by the last "Move duplicates" go back to where they were.',
    ok: 'Put them back',
  });
  if (ok) startJob('undo');
}

// ---------------------------------------------------------------- duplicates
const ROLE_LABEL = { keeper: 'Keep', keep_both: 'Keep (RAW + JPEG)', move: 'Set aside', undecided: 'Undecided' };
const KIND_LABEL = {
  near: 'Similar shots', exact: 'Exact copies', raw_jpeg: 'RAW + JPEG', video: 'Similar videos',
  cross: 'Copies in another folder', cull: 'Worth a second look',
};
const groupEls = new Map();

async function loadGroups() {
  try {
    S.groups = (await api(`/api/groups?${query({ root: S.root })}`)).groups;
  } catch (e) { S.groups = []; toast(e.message); }
  if (S.tab === 'duplicates') render();
}

function shownGroups() {
  return S.groups.filter((g) => S.filter === 'all' ? true
    : S.filter === 'hand' ? g.members.some((m) => m.by_hand)
    : g.category === S.filter);
}

function viewDuplicates(view) {
  if (!S.groups) { view.replaceChildren(h('p', { class: 'muted' }, 'Loading…')); loadGroups(); return; }
  const chip = (key, label, n) => h('button', {
    class: `chip${S.filter === key ? ' on' : ''}`, onclick: () => { S.filter = key; render(); },
  }, `${label} (${n})`);
  const bar = h('div', { class: 'toolbar' }, chip('all', 'All', S.groups.length));
  for (const [key, label] of Object.entries(KIND_LABEL)) {
    const n = S.groups.filter((g) => g.category === key).length;
    if (n) bar.append(chip(key, label, n));
  }
  const mine = S.groups.filter((g) => g.members.some((m) => m.by_hand)).length;
  if (mine) bar.append(chip('hand', 'Changed by me', mine));
  bar.append(h('span', { class: 'muted small-text' },
    'Click a photo to view it large. Green is kept, red is set aside. Use the buttons to change a pick.'));

  const list = h('div', {});
  view.replaceChildren(bar, list);
  groupEls.clear();
  const groups = shownGroups();
  if (!groups.length) { list.append(h('p', { class: 'muted' }, 'No duplicate groups here.')); return; }

  // Groups are added as they scroll into reach, so a large library opens at once.
  let next = 0;
  const sentinel = h('div', {});
  const more = () => {
    for (const g of groups.slice(next, next + 15)) list.insertBefore(groupEl(g, groups), sentinel);
    next += 15;
    if (next >= groups.length) { watcher.disconnect(); sentinel.remove(); }
  };
  const watcher = new IntersectionObserver((entries) => {
    if (entries.some((e) => e.isIntersecting)) more();
  }, { root: view, rootMargin: '800px' });
  list.append(sentinel);
  more();
  watcher.observe(sentinel);
}

function eyesText(m) {
  if (m.faces === null || m.faces === undefined) return null;
  if (m.faces === 0) return h('span', { class: 'muted' }, 'no faces');
  const open = m.faces - (m.eyes_closed || 0) - (m.eyes_unknown || 0);
  const bits = [];
  if (m.eyes_closed) bits.push(h('span', { class: 'bad' }, `${m.eyes_closed} eyes closed`));
  if (open) bits.push(h('span', { class: 'good' }, `${open} eyes open`));
  if (m.eyes_unknown) bits.push(h('span', { class: 'muted' }, `${m.eyes_unknown} unreadable`));
  return h('span', {}, `${plural(m.faces, 'face')}: `, bits.flatMap((b, i) => (i ? [', ', b] : [b])));
}

function groupEl(g, groups) {
  const kept = g.members.filter((m) => m.role !== 'move').length;
  const aside = g.members.length - kept;
  const canChange = g.members.filter((m) => !m.moved);
  const el = h('section', { class: `group${kept ? '' : ' nokeep'}` },
    h('div', { class: 'group-head' },
      h('h3', {}, `${KIND_LABEL[g.category] || g.category} · ${plural(g.members.length, 'file')} · ${aside} set aside`),
      h('span', { class: 'reason grow' }, kept ? (g.reason || '') : 'Nothing is kept from this group.'),
      aside && canChange.length ? h('button', {
        class: 'btn small', title: 'These are not duplicates: keep every file',
        onclick: () => setRole(g, canChange.filter((m) => m.role === 'move'), 'keeper'),
      }, 'Keep all') : null,
      g.members.some((m) => m.by_hand) ? h('button', {
        class: 'btn small', title: 'Forget my changes in this group and pick automatically again',
        onclick: () => startJob('repick', { file_ids: g.members.map((m) => m.file_id) }),
      }, 'Back to automatic') : null),
    h('div', { class: 'photos' }, g.members.map((m) => photoEl(g, m, groups))));
  groupEls.set(g.id, el);
  el._groups = groups;
  return el;
}

function photoEl(g, m, groups) {
  const dims = m.width && m.height ? `${m.width}×${m.height} · ` : '';
  const pic = h('div', { class: 'pic', onclick: () => openViewer(groups, g, m) },
    h('img', { loading: 'lazy', src: imgUrl('thumb', m.file_id), alt: '' }));
  pic.firstChild.addEventListener('error', () => { pic.replaceChildren(h('div', { class: 'muted' }, 'no preview')); });
  return h('div', { class: `photo ${m.role}` },
    pic,
    h('div', { class: 'row' },
      h('span', { class: `tag ${m.role}` }, m.moved ? 'Moved to _dupes' : ROLE_LABEL[m.role] || m.role),
      m.by_hand ? h('span', { class: 'tag hand', title: 'You chose this' }, 'by you') : null,
      m.file_kind === 'video' ? h('span', { class: 'tag plain' }, 'video') : null),
    h('div', { class: 'name' }, m.rel_path),
    h('div', { class: 'muted' }, `${dims}${bytes(m.size)}`),
    h('div', {}, eyesText(m)),
    m.moved ? null : h('div', { class: 'row' },
      m.role === 'move'
        ? h('button', { class: 'btn small', onclick: () => setRole(g, [m], 'keeper') }, 'Keep this')
        : h('button', { class: 'btn small', onclick: () => setRole(g, [m], 'move') }, 'Set aside')));
}

async function setRole(g, members, role) {
  if (busy()) { toast('Wait for the current job to finish.'); return; }
  if (!members.length) return;
  try {
    await api('/api/role', { root: S.root, file_ids: members.map((m) => m.file_id), role });
  } catch (e) { toast(e.message); return; }
  for (const m of members) { m.role = role; m.by_hand = true; }
  const old = groupEls.get(g.id);
  if (old) old.replaceWith(groupEl(g, old._groups));
  if (!$('viewer').hidden) renderViewer();
  api(`/api/summary?${query({ root: S.root })}`).then((s) => { S.summary = s; }).catch(() => {});
  loadLibrary().catch(() => {});   // the folder list shows how many files are set aside
}

// ---------------------------------------------------------------- viewer
const V = { groups: [], gi: 0, mi: 0 };

function openViewer(groups, g, m) {
  V.groups = groups;
  V.gi = groups.indexOf(g);
  V.mi = g.members.indexOf(m);
  $('viewer').hidden = false;
  renderViewer();
}

function closeViewer() {
  $('viewer').hidden = true;
  $('viewer-video').pause();
  const el = groupEls.get((V.groups[V.gi] || {}).id);
  if (el) el.scrollIntoView({ block: 'center' });
}

function renderViewer() {
  const g = V.groups[V.gi];
  if (!g) { closeViewer(); return; }
  V.mi = Math.max(0, Math.min(V.mi, g.members.length - 1));
  const m = g.members[V.mi];
  const img = $('viewer-img'), vid = $('viewer-video');
  $('viewer-stage').classList.remove('zoom');
  vid.pause();
  if (m.file_kind === 'video') {
    img.hidden = true; vid.hidden = false;
    vid.poster = imgUrl('thumb', m.file_id);
    vid.src = fileUrl(m.file_id);
  } else {
    vid.hidden = true; vid.removeAttribute('src'); img.hidden = false;
    img.src = imgUrl('view', m.file_id);
  }
  const dims = m.width && m.height ? ` · ${m.width}×${m.height}` : '';
  $('viewer-cap').replaceChildren(
    h('b', {}, `Group ${V.gi + 1} of ${V.groups.length}`), ` · ${V.mi + 1} of ${g.members.length} · `,
    h('span', { class: `tag ${m.role}` }, m.moved ? 'Moved to _dupes' : ROLE_LABEL[m.role] || m.role),
    ` ${m.rel_path}${dims} · ${bytes(m.size)} `, eyesText(m) || '');
  $('viewer-keep').disabled = $('viewer-move').disabled = !!m.moved;
  $('viewer-keep').classList.toggle('on', m.role !== 'move');
  $('viewer-move').classList.toggle('on', m.role === 'move');
  $('viewer-strip').replaceChildren(...g.members.map((x, i) => {
    const t = h('img', {
      src: imgUrl('thumb', x.file_id), title: x.rel_path,
      class: `${x.role}${i === V.mi ? ' sel' : ''}`, onclick: () => { V.mi = i; renderViewer(); },
    });
    return t;
  }));
  const sel = $('viewer-strip').children[V.mi];
  if (sel) sel.scrollIntoView({ block: 'nearest', inline: 'center' });
}

function viewerStep(n) {
  const g = V.groups[V.gi];
  V.mi += n;
  if (V.mi >= g.members.length) { V.gi = (V.gi + 1) % V.groups.length; V.mi = 0; }
  else if (V.mi < 0) {
    V.gi = (V.gi - 1 + V.groups.length) % V.groups.length;
    V.mi = V.groups[V.gi].members.length - 1;
  }
  renderViewer();
}
function viewerJump(n) {
  V.gi = (V.gi + n + V.groups.length) % V.groups.length;
  V.mi = 0;
  renderViewer();
}
function viewerRole(role) {
  const g = V.groups[V.gi], m = g.members[V.mi];
  if (!m.moved && (m.role === 'move') !== (role === 'move')) setRole(g, [m], role);
}

// ---------------------------------------------------------------- colour
const SLIDERS = [
  ['amount', 'White balance correction', 0.05, (v) => `${Math.round(v * 100)}%`],
  ['temp', 'Warmth (cooler ↔ warmer)', 0.02, (v) => signed(v * 100)],
  ['tint', 'Tint (green ↔ magenta)', 0.02, (v) => signed(v * 100)],
  ['exposure', 'Exposure', 0.05, (v) => `${v > 0 ? '+' : ''}${v.toFixed(2)} EV`],
  ['contrast', 'Contrast', 0.02, (v) => signed(v * 100)],
  ['saturation', 'Saturation', 0.02, (v) => signed(v * 100)],
];
const signed = (v) => `${v > 0 ? '+' : ''}${Math.round(v)}`;
const adjKey = (adj) => JSON.stringify(adj || {});

async function loadPhotos() {
  try {
    const d = await api(`/api/photos?${query({ root: S.root })}`);
    S.photos = d.photos;
    S.photoMeta = { defaults: d.defaults, ranges: d.ranges };
  } catch (e) { S.photos = []; toast(e.message); }
  if (S.tab === 'colour') render();
}

function viewColour(view) {
  if (!S.photos) { view.replaceChildren(h('p', { class: 'muted' }, 'Loading…')); loadPhotos(); return; }
  if (S.editing !== null && S.photos[S.editing]) { viewEditor(view); return; }
  const stale = S.photos.filter((p) => p.fixed_stale).length;
  const unwritten = S.photos.filter((p) => !p.fixed).length;
  const status = !S.photos.length ? 'No kept photos.'
    : `${plural(S.photos.length, 'kept photo')}, shown as the corrected copy will look. Click one to adjust it. ` +
      (unwritten ? `${unwritten} not written to _fixed yet. ` : '') +
      (stale ? `${stale} adjusted since ${stale === 1 ? 'it was' : 'they were'} written.` : '');
  const bar = h('div', { class: 'toolbar' },
    h('span', { class: 'muted grow' }, status),
    h('button', { class: 'btn primary', disabled: !S.photos.length, onclick: () => startJob('fix') }, 'Write corrected copies'));
  const grid = h('div', { class: 'grid' });
  view.replaceChildren(bar, grid);

  let next = 0, scene = null;
  const sentinel = h('div', {});
  const more = () => {
    for (let i = next; i < Math.min(next + 120, S.photos.length); i++) {
      const p = S.photos[i];
      if (p.scene !== scene) {
        scene = p.scene;
        grid.insertBefore(h('div', { class: 'scene-break' },
          `Scene ${p.scene + 1}${p.capture_time ? ` · ${p.capture_time.replace('T', ' ').slice(0, 16)}` : ''}`), sentinel);
      }
      grid.insertBefore(h('div', { class: 'shot', title: p.rel_path, onclick: () => { S.editing = i; render(); } },
        h('img', { loading: 'lazy', alt: '', src: imgUrl('fixed', p.file_id, { edge: 360, a: adjKey(p.adj) }) }),
        p.adj ? h('span', { class: 'tag hand' }, 'adjusted') : null,
        h('div', { class: 'name' }, p.rel_path.split('/').pop())), sentinel);
    }
    next += 120;
    if (next >= S.photos.length) { watcher.disconnect(); sentinel.remove(); }
  };
  const watcher = new IntersectionObserver((entries) => {
    if (entries.some((e) => e.isIntersecting)) more();
  }, { root: view, rootMargin: '800px' });
  grid.append(sentinel);
  more();
  watcher.observe(sentinel);
}

function viewEditor(view) {
  view.className = 'flush';
  const index = S.editing, p = S.photos[index];
  const { defaults, ranges } = S.photoMeta;
  const adj = { ...defaults, ...(p.adj || {}) };
  const sceneMates = S.photos.filter((x) => x.scene === p.scene);

  const img = h('img', { alt: '' });
  const badge = h('div', { class: 'badge', hidden: true }, 'Original');
  let inFlight = false, queued = false, saveTimer = 0;

  const isDefault = () => Object.keys(defaults).every((k) => Math.abs(adj[k] - defaults[k]) < 1e-6);
  const show = () => {
    if (inFlight) { queued = true; return; }
    inFlight = true;
    const url = imgUrl('fixed', p.file_id, { edge: 1400, adj: JSON.stringify(adj) });
    const probe = new Image();
    probe.onload = probe.onerror = () => {
      if (S.editing === index) img.src = url;
      inFlight = false;
      if (queued) { queued = false; show(); }
    };
    probe.src = url;
  };
  const save = (ids) => api('/api/adjust', { root: S.root, file_ids: ids, adj })
    .then((r) => {
      const stored = isDefault() ? null : r.adj;
      for (const x of S.photos) if (ids.includes(x.file_id)) { x.adj = stored; x.fixed_stale = !!x.fixed; }
    }).catch((e) => toast(e.message));
  const changed = () => {
    show();
    clearTimeout(saveTimer);
    saveTimer = setTimeout(() => save([p.file_id]), 400);
  };

  const rows = SLIDERS.map(([key, label, step, fmt]) => {
    const val = h('span', { class: 'val' });
    const row = h('div', { class: 'slider' });
    const input = h('input', {
      type: 'range', min: ranges[key][0], max: ranges[key][1], step, value: adj[key],
      title: 'Double-click to reset',
    });
    const sync = () => {
      val.textContent = fmt(adj[key]);
      row.classList.toggle('changed', Math.abs(adj[key] - defaults[key]) > 1e-6);
    };
    input.addEventListener('input', () => { adj[key] = Number(input.value); sync(); changed(); });
    input.addEventListener('dblclick', () => { adj[key] = defaults[key]; input.value = adj[key]; sync(); changed(); });
    row.append(h('label', {}, h('span', {}, label), val), input);
    row._reset = () => { adj[key] = defaults[key]; input.value = adj[key]; sync(); };
    sync();
    return row;
  });

  const go = (i) => { clearTimeout(saveTimer); save([p.file_id]).then(() => { S.editing = i; render(); }); };
  const compare = h('button', { class: 'btn' }, 'Hold to see original');
  const press = () => { img.src = imgUrl('view', p.file_id); badge.hidden = false; };
  const release = () => { if (!badge.hidden) { badge.hidden = true; show(); } };
  compare.addEventListener('mousedown', press);
  compare.addEventListener('mouseup', release);
  compare.addEventListener('mouseleave', release);

  const wb = p.wb_mode ? `Camera white balance: ${p.wb_mode}` : 'Camera white balance not recorded';
  view.replaceChildren(h('div', { class: 'editor' },
    h('div', { class: 'editor-stage' }, img, badge),
    h('div', { class: 'editor-panel' },
      h('div', { class: 'editor-row' },
        h('button', { class: 'btn', onclick: () => go(null) }, '← All photos'),
        h('button', { class: 'btn', disabled: index === 0, onclick: () => go(index - 1) }, 'Previous'),
        h('button', { class: 'btn', disabled: index === S.photos.length - 1, onclick: () => go(index + 1) }, 'Next')),
      h('div', {}, h('b', {}, p.rel_path),
        h('div', { class: 'muted small-text' }, `${index + 1} of ${S.photos.length} · ${p.kind === 'raw' ? 'RAW' : 'photo'} · ${wb}`)),
      rows,
      h('div', { class: 'editor-row' },
        compare,
        h('button', { class: 'btn', onclick: () => { rows.forEach((r) => r._reset()); changed(); } }, 'Reset')),
      sceneMates.length > 1 ? h('button', {
        class: 'btn', title: 'Photos taken within 90 seconds of each other are one scene',
        onclick: () => { clearTimeout(saveTimer); save(sceneMates.map((x) => x.file_id)).then(() => toast(`Applied to ${sceneMates.length} photos of this scene.`)); },
      }, `Apply to all ${sceneMates.length} photos of this scene`) : null,
      h('div', { class: 'muted small-text' },
        'Changes are saved as you go and only affect the copy written to _fixed. The original file is never changed. ' +
        'Press "Write corrected copies" on the previous page when you are done.'))));
  show();
}

// ---------------------------------------------------------------- clean up
function viewCleanup(view) {
  const u = S.summary.usage || {};
  const size = (k) => (u[k] ? `${bytes(u[k].bytes)} · ${plural(u[k].files, 'file')}` : '');
  const has = (k) => u[k] && u[k].files > 0;
  const open = (k) => h('button', { class: 'btn small', disabled: !has(k), onclick: () => window.host.openFolder(u[k].path) }, 'Open folder');
  const row = (name, text, k, ...acts) => h('tr', {},
    h('td', {}, h('b', {}, name), h('div', { class: 'muted small-text' }, text)),
    h('td', { class: 'num' }, size(k)), h('td', {}, h('div', { class: 'editor-row' }, acts)));

  const removeCache = async () => {
    if (await ask({ title: 'Remove the cache?', body: 'Previews and thumbnails are rebuilt when they are next needed. Nothing else is affected.', ok: 'Remove cache' })) {
      startJob('clean', { parts: ['cache'] });
    }
  };
  const removeDupes = async () => {
    if (await ask({
      title: `Permanently delete ${plural(u.dupes.files, 'file')}?`,
      body: `Everything in _dupes (${bytes(u.dupes.bytes)}) will be deleted for good. ` +
        'These are the duplicates that were moved aside. This cannot be undone.',
      ok: 'Delete permanently', danger: true,
    })) startJob('clean', { parts: ['dupes'] });
  };
  const removeIndex = async () => {
    if (await ask({
      title: 'Remove the index?',
      body: 'The index, the cache, your own picks, your colour adjustments and the undo history for this folder are removed. ' +
        'Photos, _dupes and _fixed stay as they are, but "Undo last move" will no longer work.',
      ok: 'Remove index', danger: true,
    })) startJob('clean', { parts: ['index'] });
  };
  const forget = async () => {
    if (await ask({ title: 'Close this folder?', body: 'Nothing in the folder is touched. Its index stays inside it, so opening it again picks up where you left off.', ok: 'Close folder' })) {
      S.folders = (await api('/api/library/remove', { path: S.root })).folders;
      S.root = null; S.summary = null;
      renderFolders(); render();
    }
  };

  view.replaceChildren(
    h('div', { class: 'card' }, h('h2', {}, 'What the app has put in this folder'),
      h('table', {},
        row('Corrected copies (_fixed)', 'The result: the set to upload. Never removed by the app.', 'fixed', open('fixed')),
        row('Duplicates set aside (_dupes)', 'Files moved by "Move duplicates". Deleting them is the only permanent step.', 'dupes',
          open('dupes'), h('button', { class: 'btn small danger', disabled: !has('dupes'), onclick: removeDupes }, 'Delete permanently')),
        row('Cache', 'Previews and thumbnails. Always safe to remove.', 'cache',
          h('button', { class: 'btn small', disabled: !has('cache'), onclick: removeCache }, 'Remove')),
        row('Index (.photofocus)', 'The index, your picks and adjustments, and the undo history. Includes the cache.', 'index',
          h('button', { class: 'btn small', disabled: !has('index'), onclick: removeIndex }, 'Remove')))),
    h('div', { class: 'card' }, h('div', { class: 'editor-row' },
      h('button', { class: 'btn', onclick: () => window.host.openFolder(S.root) }, 'Open this folder in Explorer'),
      h('button', { class: 'btn', onclick: forget }, 'Close this folder'))));
}

// ---------------------------------------------------------------- wiring
window.addEventListener('keydown', (e) => {
  if (e.ctrlKey || e.altKey || e.metaKey) return;
  if (!$('modal').hidden) {
    if (e.key === 'Escape') ($('modal-cancel').hidden ? $('modal-ok') : $('modal-cancel')).click();
    return;
  }
  if (!$('viewer').hidden) {
    const k = e.key;
    if (k === 'Escape') closeViewer();
    else if (k === 'ArrowRight') viewerStep(1);
    else if (k === 'ArrowLeft') viewerStep(-1);
    else if (k === 'ArrowDown' || k === 'PageDown') viewerJump(1);
    else if (k === 'ArrowUp' || k === 'PageUp') viewerJump(-1);
    else if (k === 'k' || k === 'K') viewerRole('keeper');
    else if (k === 'x' || k === 'X') viewerRole('move');
    else return;
    e.preventDefault();
    return;
  }
  if (e.key === 'Escape' && S.tab === 'colour' && S.editing !== null) { S.editing = null; render(); }
});

async function init() {
  $('add-folder').onclick = addFolder;
  $('across').onclick = showAcross;
  for (const b of $('tabs').children) b.onclick = () => setTab(b.dataset.tab);
  $('job-stop').onclick = () => S.job && api('/api/job/cancel', { id: S.job.id }).catch(() => {});
  $('job-close').onclick = () => { S.job = null; renderJob(); };
  $('viewer-close').onclick = closeViewer;
  $('viewer-keep').onclick = () => viewerRole('keeper');
  $('viewer-move').onclick = () => viewerRole('move');
  $('viewer-stage').onclick = (e) => { if (e.target !== $('viewer-video')) $('viewer-stage').classList.toggle('zoom'); };

  const cfg = await window.host.config();
  S.base = `http://127.0.0.1:${cfg.port}`;
  S.token = cfg.token;
  $('version').textContent = `Version ${cfg.version} · runs entirely on this computer`;
  S.version = cfg.version;
  $('about').onclick = showAbout;
  try {
    await loadLibrary();
    const status = await api('/api/status');
    S.acronym = status.acronym;
    if (status.job) { S.job = status.job; pollJob(); }
  } catch (e) { toast(`Could not reach the engine: ${e.message}`); }
  if (cfg.openFolder) {
    try { S.folders = (await api('/api/library/add', { path: cfg.openFolder })).folders; } catch (e) { toast(e.message); }
  }
  const first = S.folders.find((f) => f.exists);
  if (first) await selectFolder(first.path); else render();
}

init();
