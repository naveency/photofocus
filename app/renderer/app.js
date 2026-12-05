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
  across: false, pairs: null, layout: 'year/month', naming: 'keep', prefix: '',   // the Organise step's choices
  help: new Set(),   // overview steps whose help is open
  sideBySide: false, // editor: as shot next to corrected
  all: null, allFilter: 'all', allCamera: '', allSearch: '', allSort: 'time',   // the All photos tab
  allType: 'all',      // its second filter: 'all', 'photo' or 'video'
  reviewType: 'all',   // the same second filter on the Review tab
  dest: null, uploadWhat: 'fixed',   // the Upload tab: destinations, and what to send
  looks: null,         // this folder's looks (loaded when first needed)
  allSel: new Set(),   // file ids ticked there
  info: false,         // the Details panel beside a large photo: open or closed
  infoGroups: new Set(),   // which of its groups are open
  whyOpen: true,       // the Why panel beside a large photo in the Review viewer
  allIds: null,        // All photos narrowed to some photos: { ids, label } (from a summary line)
  editIds: null,       // the same for the Edit tab's grid
  // Where the user was on each tab of the open folder, for coming back to it:
  place: {},           // how far down each screen was scrolled
  shownKey: null,      // the screen shown now ('duplicates', 'colour', 'colour:editor', ...)
  restoreTo: null,     // a scroll still to give back once the screen's photos are in
  lastEdit: null,      // the photo open in the editor when the Edit tab was left
  wantEdit: null,      // that photo, to open again once the Edit tab's photos are in
  // Reviewing, and picking the work up again (kept in the folder: review.py):
  reviewShow: 'all',   // the Review tab's third filter: 'all', 'todo' (not reviewed) or 'done'
  at: { group: null, photo: null },   // a photo of the group, and the photo, last worked on
  resume: null,        // where the folder was left, offered on the Overview until the user moves
  fresh: false,        // the folder was just opened: its place is still to be read
  groupFocus: null,    // Review: a group to bring into view ('next': the first not reviewed)
  editFocus: null,     // Edit: a photo to bring into view in the grid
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
// The same for a file that has been set aside, known by the record of its move.
const asideFileUrl = (move) => `${S.base}/file?${query({ root: S.root, move, t: S.token })}`;

let toastTimer = 0;
function toast(message) {
  $('toast').textContent = message;
  $('toast').hidden = false;
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => { $('toast').hidden = true; }, 4500);
}

/** A confirmation dialog. Resolves true only when the action button is pressed. */
function ask({ title, body, ok, danger, info, wide }) {
  return new Promise((resolve) => {
    $('modal').firstElementChild.classList.toggle('wide', !!wide);
    $('modal-title').textContent = title;
    $('modal-body').replaceChildren(body);   // text, or an element
    $('modal-ok').textContent = ok;
    $('modal-ok').className = `btn ${danger ? 'danger' : 'primary'}`;
    $('modal-cancel').hidden = !!info;       // an information box has nothing to cancel
    $('modal').hidden = false;
    const done = (answer) => {
      $('modal').hidden = true;
      $('modal-body').replaceChildren();   // a video in the box stops playing with it
      $('modal-ok').onclick = $('modal-cancel').onclick = null;
      resolve(answer);
    };
    $('modal-ok').onclick = () => done(true);
    $('modal-cancel').onclick = () => done(false);
    (info ? $('modal-ok') : $('modal-cancel')).focus();
  });
}

/** Close the dialog that is open, as its Cancel (or only) button would. */
function closeModal() {
  if (!$('modal').hidden) ($('modal-cancel').hidden ? $('modal-ok') : $('modal-cancel')).click();
}

function showAbout() {
  const body = h('div', {},
    h('p', {}, 'Cleans up a folder of photos and videos. The name spells out what it does:'),
    (S.acronym || []).map(([letter, text, done]) => h('div', { class: 'about-row' },
      h('b', {}, letter), h('span', {}, text, done ? null : h('span', { class: 'muted' }, '  (planned)')))),
    h('p', {}, `Version ${S.version}. Everything runs on this computer. No photo leaves it unless you upload it yourself, to a destination you set up.`),
    S.updateBox = h('div', { class: 'update-box' }));
  renderUpdate();
  ask({ title: 'Photo Focus', body, ok: 'Close', info: true }).then(() => { S.updateBox = null; });
}

// ---------------------------------------------------------------- updates
// The app's own updates. The state comes from the desktop side (updates.js);
// here it is shown in the About box and, when there is news, in the sidebar.
function updateAction(action) {
  window.host.update(action).then(setUpdate).catch((e) => toast(e.message));
}

function setUpdate(state) {
  S.update = state;
  const note = $('update-note');
  const news = state.state === 'available' || state.state === 'downloading' || state.state === 'ready';
  note.hidden = !news;
  note.textContent = state.state === 'ready' ? `Version ${state.version} is ready to install`
    : state.state === 'downloading' ? `Downloading the update… ${state.percent}%`
    : `Version ${state.version} is available`;
  renderUpdate();
}

function renderUpdate() {
  const box = S.updateBox;
  const u = S.update;
  if (!box || !u) return;
  if (u.state === 'off') {
    box.replaceChildren(h('p', { class: 'muted' }, 'Updates apply to the installed app. This copy is running from its source.'));
    return;
  }
  const when = u.checked ? ` Checked at ${new Date(u.checked).toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' })}.` : '';
  const line = {
    idle: 'Not checked for a newer version yet.',
    checking: 'Checking for a newer version…',
    current: `This is the newest version.${when}`,
    available: `Version ${u.version} is available. The download is about 300 MB.`,
    downloading: `Downloading version ${u.version}… ${u.percent}%`,
    ready: `Version ${u.version} is downloaded. It is installed when the app restarts or is next closed.`,
    error: u.message,
  }[u.state];
  const button = u.state === 'available' ? h('button', { class: 'btn primary small', onclick: () => updateAction('download') }, 'Download')
    : u.state === 'ready' ? h('button', { class: 'btn primary small', onclick: () => {
        if (busy()) { toast('Wait for the current job to finish, or stop it.'); return; }
        updateAction('install');
      } }, 'Restart and install')
    : (u.state === 'checking' || u.state === 'downloading') ? null
    : h('button', { class: 'btn small', onclick: () => updateAction('check') }, 'Check now');
  const fill = h('div', { class: 'update-fill' });
  fill.style.width = `${u.percent}%`;   // set as a property: the page allows no inline style text
  box.replaceChildren(...[
    h('div', { class: 'update-line' }, h('span', { class: u.state === 'error' ? 'update-error' : '' }, line), button),
    u.state === 'downloading' ? h('div', { class: 'bar' }, fill) : null,
    h('label', { class: 'update-auto' },
      h('input', { type: 'checkbox', checked: u.auto, onchange: (e) => updateAction(e.target.checked ? 'auto-on' : 'auto-off') }),
      'Check for a newer version when the app starts'),
    h('p', { class: 'muted small-text' }, 'Checking asks GitHub for the newest version number. Nothing about this computer or your photos is sent.')].filter(Boolean));
}

// ---------------------------------------------------------------- details
// Everything a file says about itself (camera, lens, exposure, dates, place and
// every other tag), read from the file when the panel is opened. `target` is
// { id } for a file in the folder or { move } for one in _dupes. Whether the
// panel and its groups are open is kept while the app runs, so stepping from
// photo to photo keeps the same view.
const infoCache = new Map();

function fillInfo(box, target) {
  const key = `${S.root}|${target.move ? `m${target.move}` : `f${target.id}`}`;
  box.dataset.key = key;
  const show = (info) => {
    if (box.dataset.key !== key) return;   // another photo was opened meanwhile
    const table = (rows) => h('table', { class: 'info-table' },
      rows.map(([k, v]) => h('tr', {}, h('th', {}, k), h('td', {}, v))));
    box.replaceChildren(...[
      h('div', { class: 'info-name' }, info.name),
      info.where !== info.name ? h('div', { class: 'info-where' }, `Now at ${info.where}`) : null,
      table(info.main),
      h('div', { class: 'info-more' }, 'Everything in the file'),
      ...info.groups.map((g) => {
        const d = h('details', { open: S.infoGroups.has(g.name) },
          h('summary', {}, `${g.name} (${g.tags.length})`), table(g.tags));
        d.addEventListener('toggle', () => { if (d.open) S.infoGroups.add(g.name); else S.infoGroups.delete(g.name); });
        return d;
      })].filter(Boolean));
  };
  if (infoCache.has(key)) { show(infoCache.get(key)); return; }
  box.replaceChildren(h('p', { class: 'info-wait' }, 'Reading the file…'));
  api(`/api/info?${query({ root: S.root, ...target })}`)
    .then((info) => { infoCache.set(key, info); show(info); })
    .catch((e) => { if (box.dataset.key === key) box.replaceChildren(h('p', { class: 'info-wait' }, e.message)); });
}

/** For the boxes that show one photo: a "Details" line that opens the panel under it. */
function infoSection(target) {
  const box = h('div', { class: 'info' });
  const d = h('details', { class: 'info-fold', open: S.info }, h('summary', {}, 'Details'), box);
  d.addEventListener('toggle', () => { S.info = d.open; if (d.open && !box.dataset.key) fillInfo(box, target); });
  if (S.info) fillInfo(box, target);
  return d;
}

// ---------------------------------------------------------------- why
// What the app decided about one photo and why, in sentences with the figures
// behind them (worded by the engine, explain.py), each next to the button that
// undoes or changes it. `ctx` says how the buttons act where the panel is:
//   set(key, value)  the editor sets a slider right there
//   source(to)       the editor gives the photo its own RAW source ('' = the folder's)
//   role(role)       the Review viewer keeps or sets aside through its own buttons
//   leave()          close the box or viewer the panel is in, before going elsewhere
// Without set/source, those lines offer to open the photo in the editor.
function whyBox(fileId, ctx) {
  ctx = ctx || {};
  const box = h('div', { class: 'why' }, h('p', { class: 'why-wait' }, 'Working out what was decided…'));
  box.reload = () => fillWhy(box, fileId, ctx);
  box.reload();
  return box;
}

async function setRoleOf(fileId, role) {
  if (busy()) { toast('Wait for the current job to finish, or stop it.'); return false; }
  try { await api('/api/role', { root: S.root, file_ids: [fileId], role }); } catch (e) { toast(e.message); return false; }
  toast(role === 'move' ? 'Marked to set aside. "Move aside" on the Overview moves it.' : 'Marked as kept.');
  S.groups = S.all = S.photos = null;
  S.editing = null;
  return true;
}

function fillWhy(box, fileId, ctx) {
  const key = `${S.root}|${fileId}|${Math.random()}`;
  box.dataset.key = key;
  api(`/api/why?${query({ root: S.root, id: fileId })}`).then((w) => {
    if (box.dataset.key !== key) return;   // another photo, or reloaded since
    const leave = () => { if (ctx.leave) ctx.leave(); };
    const button = (label, title, onclick) => h('button', { class: 'btn small', title, onclick }, label);
    const actsOf = (it) => (it.act || []).map((a) => {
      if (a.do === 'keep' || a.do === 'aside') {
        const role = a.do === 'keep' ? 'keeper' : 'move';
        return button(a.do === 'keep' ? 'Keep this' : 'Set aside', '', async () => {
          if (ctx.role) { ctx.role(role); return; }
          if (await setRoleOf(fileId, role)) { box.reload(); refresh(); }
        });
      }
      if (a.do === 'auto_pick') {
        return button('Back to automatic', 'Forget your pick and let the app choose again', () => {
          leave(); startJob('repick', { file_ids: [fileId] });
        });
      }
      if (a.do === 'set') {
        if (!ctx.set) return button('Change in Edit', 'Open this photo in the editor', () => { leave(); openInEditor(fileId); });
        const label = a.key === 'amount' ? (a.to === 0 ? 'Turn off' : 'Back to full') : 'Undo';
        return button(label, `Set ${a.key} back to what it was before`, () => ctx.set(a.key, a.to));
      }
      if (a.do === 'set_many') {
        if (!ctx.setMany) return button('Change in Edit', 'Open this photo in the editor', () => { leave(); openInEditor(fileId); });
        return button('Undo', 'Put these settings back to what they were before', () => ctx.setMany(a.to));
      }
      if (a.do === 'source') {
        if (!ctx.source) return button('Change in Edit', 'Open this photo in the editor', () => { leave(); openInEditor(fileId); });
        return button(a.to === 'camera' ? 'Use the camera\'s picture' : 'As the folder',
          a.to === 'camera' ? 'Quicker; the sensor data is not used for this photo' : 'Let the folder\'s choice decide again',
          () => ctx.source(a.to));
      }
      return null;
    }).filter(Boolean);
    const row = (it) => h('div', { class: `why-item${it.did ? '' : ' left'}` },
      h('div', { class: 'why-label' }, it.label,
        h('button', { class: 'why-how', title: 'How Photo Focus decides this', onclick: () => showHelp(it.help) }, 'How is this decided?')),
      h('div', { class: 'why-text' }, it.text),
      actsOf(it).length ? h('div', { class: 'why-acts' }, actsOf(it)) : null);
    const did = w.items.filter((i) => i.did), left = w.items.filter((i) => !i.did);
    box.replaceChildren(...[
      !w.known ? h('p', { class: 'why-wait' }, 'This file is not in the index (scan the folder again).') : null,
      ...did.map(row),
      w.known && !did.length ? h('p', { class: 'why-wait' }, 'Nothing was changed in this photo.') : null,
      left.length ? h('details', { class: 'why-left' }, h('summary', {}, `Looked at and left alone (${left.length})`), left.map(row)) : null,
    ].filter(Boolean));
  }).catch((e) => { if (box.dataset.key === key) box.replaceChildren(h('p', { class: 'why-wait' }, e.message)); });
}

// "How Photo Focus decides": the rules behind every sentence of the Why panel,
// in plain words, one section per kind of decision. The panel's "How is this
// decided?" opens it at its section.
const HELP = [
  ['scale', 'How figures are given', [
    'Brightness is given from 0 (black) to 100 (white). A face at 40 is well lit; a typical spot in a normal picture is somewhere between 30 and 66.',
    'A share of the picture is given as "a third", "a fifth" or "3 in 100 parts".',
    'Exposure is in stops, as on a camera: +0.3 is a third of a stop brighter, +1 twice as bright.',
    'Contrast, highlights, shadows and faces are given as on the sliders in Edit: -45 means the Highlights slider at -45.']],
  ['picks', 'Duplicates, and which shot is kept', [
    'Exact copies are files with the same bytes. The copy with the plainest name and place is kept: not in a folder called backup or copy, no "(1)" or "copy" in the name, the shallowest folder, the shortest name.',
    'The same picture at another size or quality: the largest is kept.',
    'Bursts and retakes: shots that look alike, taken by one camera within 4 seconds, or within 12 seconds when the same number of people is in them.',
    'In each group the best shot is chosen in this order. First, a frame much darker than the brightest one (under 70 % of its brightness, a flash that did not fire) is passed over. Then the frame with the fewest closed eyes wins; a face missing from a frame counts as half a closed pair of eyes, a face whose eyes cannot be read as a quarter. Then the sharpest faces (the sharpest picture when there are no faces), then the largest file, then the first.',
    'The others are marked "Set aside". Nothing moves until you press "Move aside", and every pick can be changed on the Review tab or in the Why panel.']],
  ['scenes', 'Same-scene groups', [
    'Different shots of the same subject taken moments apart: one camera, each shot within 45 seconds of the one before (120 with "wide"), similar colours, and the same number of people. Someone joining or leaving starts a new group.',
    'The best shot is suggested the same way as for duplicates. Unless you choose "keep only the best" on the Review tab, all of them are kept: they are different pictures, not copies.']],
  ['flags', 'Worth a second look', [
    'Blurry: less than a fifth of the sharpness of a typical photo in the same folder. A soft background or a plain wall can look the same, so look before setting it aside.',
    'Nearly black: average brightness under 6 of 100, or nine tenths of it black. Blown out: more than 60 in 100 parts pure white. Blank: brightness hardly changes across the frame.',
    'Screenshots: "screenshot" in the name, or a PNG with no camera recorded. Very short videos: under 1.5 seconds.',
    'These are only suggestions. They are never set aside for you.']],
  ['tone', 'Auto adjust: exposure, contrast, highlights, shadows, faces', [
    'Exposure. A picture whose typical spot is below 30 is brightened part of the way towards 40, by two thirds of a stop at most, and by half as much when lamps or windows in it are already white. When there are faces, it is brightened only if the faces are darker than 35, and never past 42. A picture above 66 with parts gone white is darkened, by half a stop at most, and only when its faces are brighter than 65. Darkening brings the middle of the picture down and leaves white where it is. A change under a fifth of a stop is not made.',
    'Contrast. When the darkest and brightest parts are less than 65 apart, contrast is added to close the gap, up to +30.',
    'Highlights. When more than 8 in 100 parts of the picture have bright surroundings (above 80: a window, a white wall, a lamp, a screen), they are brought down, more the more of them there is, to -50 at most. Only when the brightest parts reach white: a light picture that never gets there would only turn grey.',
    'Shadows. Lifted only for faces still darker than 40 after the exposure change, up to +50. Dark clothes and dark rooms are left dark.',
    'Faces. When the lightest face is still darker than 36 after all of that (people in shade in a bright scene, where Shadows does not reach them), the faces themselves are brightened part of the way to 42, by one stop at most (+65; in full from 30 down, less just under 36), and the rest of the picture is left as it is. Every face gets the same lift, so they keep their tones against each other; when one face is well lit already, none is touched. With each face goes the rest of that person\'s bare skin (neck, arms, hands) where it is the colour of the face and in the same shade; clothes and hair are left as they are.',
    'Photos of one scene (one camera, under 90 seconds apart) share the middle value of their own exposure, contrast and highlights, so they match. Shadows and Faces are each photo\'s own, since they are for its faces; only shots within 3 seconds of each other share theirs. One exception to the sharing: a photo is never brightened past what its own faces allow, nor darkened when its faces are not bright, even if the rest of its scene is. The Why panel says when a photo got its scene\'s value rather than its own.',
    'Every value is an ordinary slider in Edit. "Undo" beside a line puts that slider back; "Undo auto adjust" puts back every photo you have not changed since.']],
  ['looks', 'Looks and copied settings', [
    'A look is a set of slider values with a name. It carries only the settings that were ticked when it was saved. Applying it sets those on each photo and leaves the photo\'s other settings alone: a look of warmth and saturation goes over the exposure auto adjust gave each photo.',
    '"Copy to other photos" in Edit does the same without a name: the ticked settings of one photo go to its scene, to the ticked photos, or to every kept photo. Leveling, rotation, mirroring and crop are never part of either; they are each photo\'s own.',
    'A photo that has only a look on it is still auto adjusted by "Auto adjust all", and what the look set stays. A setting you move by hand afterwards is yours again.',
    '"Undo" beside the line puts this photo\'s settings back; "Undo look" on the Edit tab puts back every photo the last look or copy changed that you have not changed since. Press it again for the one before: up to 20 looks and copies back, newest first.',
    'Looks are kept with the folder they were made in. To use them on another shoot: "Apply a look", then "Export looks" writes them to a file, and "Import looks" in the other folder reads it. An imported look of a name the folder already has replaces that one.']],
  ['level', 'Leveling', [
    'The angle is read from the long straight lines in the picture: lines that stand (walls, door frames, posts) count most, then lines across it (a horizon, a table edge). When the lines alone do not settle it, the people standing in the picture are asked too. A photo is not turned when the trim would cut into a face near the edge.',
    'Turns up to 10 degrees either way; under 0.3 degrees is left alone. Turning trims the edges a little.',
    '"Level" on the Edit tab does this for the ticked photos, or for every kept photo when none is ticked, and changes nothing else about them. A photo that is already leveled, or cropped, is left as it is. "Undo leveling" takes it back.',
    'Rotate, Flip and Crop are in the editor; Rotate and Flip are also on the Edit tab for the ticked photos. A crop is drawn on the picture as it is once turned and leveled, and goes round with it when it is rotated or mirrored afterwards. None of this touches the original: like everything in Edit it shapes the copy written to _fixed.']],
  ['colour', 'Colour (white balance)', [
    'The colour of the light is judged from the picture: from surfaces that look neutral, and from the scene as a whole.',
    'When the camera was on automatic white balance, its choice is trusted and corrected only 60 % of the way. When it was set to a fixed setting (daylight, tungsten, a temperature), the setting is not trusted. Some cameras also measure the light themselves and store that in the photo whatever the setting was; that measurement is then used. Otherwise the light is judged from the picture, but kept to light the camera\'s own settings cover (tungsten to shade; daylight to shade for a photo taken in bright daylight), so a scene full of one colour, such as dry grass, is not mistaken for coloured light.',
    'A JPEG, including the camera\'s own picture inside a RAW, can only be nudged: corrections are held back. Photos taken together share most of their correction, so a burst does not change colour from frame to frame.',
    'Faces are a check. When the camera was on automatic white balance and the faces in its picture look like ordinary skin, the correction is cut short before it would pull them grey or cold: a strongly coloured backdrop can fool the judgement, the faces show it. Skin only ever holds a correction back, never adds one.',
    'The "White balance correction" slider in Edit sets how much of the correction is used; "Turn off" in the Why panel sets it to none.']],
  ['hdr', 'HDR photos from an iPhone', [
    'An iPhone photo taken in HDR holds, beside the picture every screen shows, a note of what may be shown brighter than white on an HDR screen: lamps, the sky, sunlight. That is why it glows on the phone.',
    'It is kept. A photo with nothing to correct is copied as it is. A corrected one is written as a JPEG that carries the same note, turned and cropped with the picture, in the form Google Photos, Android phones, Chrome and Apple\'s own programs read. On a screen or in a program that does not know it, the picture looks as it always did.',
    'The corrections themselves are made on the ordinary picture; the bright parts stay as much brighter than the rest as the phone meant them.']],
  ['raw', 'RAW: the camera\'s picture or the sensor data', [
    'Every RAW holds a full-size picture made by the camera. Using it is quick and keeps the camera\'s colour and noise reduction.',
    'Developing from the sensor data (RawTherapee) takes about 7 seconds a photo, and keeps detail a JPEG has lost. With "camera\'s picture, sensor data where needed", a photo is developed from the sensor data when its exposure is changed by half a stop or more, its red or blue by a fifth or more, or when it is darkened by a quarter stop, or its Highlights set to -30 or lower, while 1 in 100 parts or more of the camera\'s picture has gone pure white.',
    'Each RAW can be given a source of its own in Edit.']],
  ['aside', 'Set aside, _dupes and _rejected', [
    'What the scan sets aside goes to _dupes, what you set aside yourself to _rejected, when you press "Move aside". Nothing is deleted.',
    'Each of the two folders holds a WHY.txt listing every file in it and why it is there, so the reason is kept even outside the app. It is brought up to date when files are moved there or put back.']],
];

function showHelp(section) {
  const box = $('help');
  const body = h('div', { class: 'help-body' },
    h('h1', {}, 'How Photo Focus decides'),
    h('p', { class: 'muted' }, 'The rules behind what the app does to your photos. Your original files are never changed; everything here can be undone.'),
    HELP.map(([id, title, paras]) => h('section', { id: `help-${id}`, class: section === id ? 'on' : '' },
      h('h2', {}, title), paras.map((t) => h('p', {}, t)))));
  box.replaceChildren(h('div', { class: 'help-box' },
    h('div', { class: 'help-top' }, h('b', { class: 'grow' }, 'How Photo Focus decides'),
      h('button', { class: 'btn small', onclick: () => { box.hidden = true; } }, 'Close (Esc)')),
    body));
  box.hidden = false;
  const target = section && $(`help-${section}`);
  if (target) target.scrollIntoView({ block: 'start' });
}

// A small video-camera mark in the corner of a thumbnail, so a video can be told
// from a photo at a glance without the frame being covered.
const playMark = (isVideo) => (isVideo ? h('span', { class: 'play', title: 'Video', 'aria-label': 'Video' }) : null);

// ---------------------------------------------------------------- library
async function loadLibrary() {
  S.folders = (await api('/api/library')).folders;
  renderFolders();
}

const baseName = (p) => p.replace(/[\\/]+$/, '').split(/[\\/]/).pop() || p;
const pathKey = (p) => p.replace(/[\\/]+/g, '/').replace(/\/$/, '').toLowerCase();
const samePath = (a, b) => !!a && !!b && pathKey(a) === pathKey(b);

// A folder that was just chosen is shown as selected at once, in the sidebar
// and on the page, while the engine is still reading it (S.opening).
function waiting(view, title, path) {
  view.replaceChildren(h('div', { class: 'empty' },
    h('div', { class: 'spinner', role: 'status', 'aria-label': 'Working' }),
    h('h1', {}, title), h('p', {}, path)));
}

function renderFolders() {
  const nav = $('folders');
  const current = S.opening ? S.opening.path : S.root;
  nav.replaceChildren(...S.folders.map((f) => {
    const sub = S.opening && samePath(f.path, S.opening.path) ? 'opening…'
      : !f.exists ? 'folder not found'
      : !f.indexed ? 'not scanned yet'
      : `${plural(f.files, 'file')}${f.to_move ? ` · ${f.to_move} to set aside` : ''}`;
    return h('div', { class: `folder-row${samePath(f.path, current) ? ' on' : ''}` },
      h('button', {
        class: `folder${f.exists ? '' : ' missing'}`,
        title: f.path, onclick: () => selectFolder(f.path),
      }, h('span', { class: 'name' }, f.name), h('span', { class: 'sub' }, sub)),
      h('button', { class: 'folder-close', title: `Close ${f.name}`, 'aria-label': `Close ${f.name}`,
        onclick: () => closeFolder(f.path) }, '×'));
  }));
  if (S.opening && !S.folders.some((f) => samePath(f.path, S.opening.path))) {
    nav.append(h('div', { class: 'folder-row on' }, h('div', { class: 'folder', title: S.opening.path },
      h('span', { class: 'name' }, baseName(S.opening.path)), h('span', { class: 'sub' }, 'opening…'))));
  } else if (!S.folders.length) nav.append(h('div', { class: 'side-foot' }, 'No folder open.'));
  $('across').hidden = S.folders.length < 2;
  $('across').classList.toggle('on', S.across);
}

// Closing a folder takes it off the list and nothing else: the folder and the
// index inside it stay as they are, so opening it again carries on from there.
async function closeFolder(path) {
  const f = S.folders.find((x) => x.path === path);
  if (busy() && S.job.root === path) { toast('This folder has a job running. Wait for it to finish, or stop it.'); return; }
  if (!await ask({
    title: `Close ${f ? f.name : 'this folder'}?`,
    body: 'Nothing in the folder is touched. Its index stays inside it, so opening it again picks up where you left off.',
    ok: 'Close folder',
  })) return;
  try {
    S.folders = (await api('/api/library/remove', { path })).folders;
  } catch (e) { toast(e.message); return; }
  if (path !== S.root) { renderFolders(); return; }
  const next = S.folders.find((x) => x.exists);
  if (next) { await selectFolder(next.path); return; }
  S.root = null; S.summary = null;
  renderFolders(); render();
}

async function addFolder() {
  const picked = await window.host.pickFolder();
  if (!picked) return;
  S.opening = { path: picked, title: `Opening ${baseName(picked)}…` };
  renderFolders(); render();
  try {
    S.folders = (await api('/api/library/add', { path: picked })).folders;
    const added = S.folders.find((f) => samePath(f.path, picked));
    await selectFolder(added ? added.path : picked);
  } catch (e) {
    toast(e.message);
    if (S.opening) { S.opening = null; renderFolders(); render(); }
  }
}

// Import from a card: choose the card, choose (or make) the folder the photos
// go to, see what would be copied, then copy, verify and scan in one job.
async function importCard(source, dest) {
  if (busy()) { toast('Wait for the current job to finish, or stop it.'); return; }
  source = source || await window.host.pickFolder('Step 1 of 2: choose the memory card (or the folder to import from)');
  if (!source) return;
  dest = dest || await window.host.pickFolder('Step 2 of 2: choose or make the folder the photos go into');
  if (!dest) return;
  let plan;
  S.opening = { path: dest, title: 'Reading the card…' };
  renderFolders(); render();
  try {
    S.folders = (await api('/api/library/add', { path: dest })).folders;
    const added = S.folders.find((f) => samePath(f.path, dest));
    dest = added ? added.path : dest;
    plan = await api(`/api/import/plan?${query({ root: dest, source })}`);
  } catch (e) { toast(e.message); S.opening = null; renderFolders(); render(); return; }
  S.opening = null;
  renderFolders(); render();
  const k = plan.kinds;
  const lines = [
    `From: ${source}`, `To: ${dest}`,
    `${plural(plan.files, 'file')} on the card: ${k.raw} RAW, ${plural(k.image, 'photo')}, ${plural(k.video, 'video')}` +
      (k.other ? `, ${plural(k.other, 'sidecar file')}` : '') + '.',
    plan.already_there ? `${plan.already_there} already in the folder will be checked, not copied again.` : '',
    `${plural(plan.to_copy, 'file')} to copy (${bytes(plan.bytes)}); ${bytes(plan.free)} free on the destination disk.`,
    plan.fits ? '' : 'There is NOT enough free space for this import.',
    'Each file is read back after copying and compared with the card. The card is only read, never changed. ' +
      'The folder is scanned straight afterwards.',
  ].filter(Boolean);
  if (!plan.files) { ask({ title: 'Nothing to import', body: `No photos or videos were found in ${source}.`, ok: 'Close', info: true }); return; }
  const ok = await ask({
    title: `Import ${plural(plan.files, 'file')}?`,
    body: h('div', {}, lines.map((l) => h('p', { class: 'import-line' }, l))),
    ok: 'Import', wide: true,
  });
  if (!ok || !plan.fits) { if (ok) toast('Not enough free space; nothing was copied.'); return; }
  await selectFolder(dest);
  await startJob('import', { source });
  render();   // the folder is not scanned yet: say that it is being imported
}

async function selectFolder(path) {
  S.across = false;
  S.root = path;
  S.tab = 'overview';
  S.summary = S.groups = S.photos = S.all = S.dest = S.looks = null;
  S.editing = null;
  S.filter = 'all';
  S.place = {}; S.shownKey = null; S.restoreTo = null;
  S.wantEdit = S.lastEdit = null;
  S.allIds = S.editIds = null;
  S.reviewShow = 'all';
  S.at = { group: null, photo: null };
  S.resume = S.groupFocus = S.editFocus = null;
  S.fresh = true;
  S.stamp = Date.now();
  S.opening = null;
  renderFolders();
  render();   // at once: the folder's name and "Opening…", before its summary is read
  await refresh();
}

async function refresh() {
  if (!S.root) return render();
  const root = S.root;
  let summary;
  try {
    summary = await api(`/api/summary?${query({ root })}`);
  } catch (e) {
    summary = { indexed: false, error: e.message, usage: {} };
  }
  if (S.root !== root) return;   // another folder was chosen meanwhile
  S.summary = summary;
  if (S.fresh && summary.indexed) {
    // Just opened: where it was left. Offered on the Overview, not jumped to.
    S.fresh = false;
    const was = summary.place;
    if (was) S.at = { group: was.group || null, photo: was.photo || null };
    S.resume = was && was.tab !== 'overview' ? was : null;
    placeSent = placeKey(root, was || { tab: 'overview', filter: 'all', type: 'all', show: 'all', group: null, photo: null, editing: false });
  }
  render();
}

// Where the user is, kept in the folder as they go (a moment after each move,
// and only when it changed), so the folder can be picked up again there.
let placeSent = '', placeTimer = 0;
const placeKey = (root, x) => root + JSON.stringify([x.tab, x.filter, x.type, x.show, x.group || null, x.photo || null, !!x.editing]);
function notePlace() {
  // Not while the place it was left at is still on offer: looking at the Overview is not a move.
  if (!S.root || S.across || S.fresh || S.resume || !S.summary || !S.summary.indexed) return;
  const place = {
    tab: S.tab, filter: S.filter, type: S.reviewType, show: S.reviewShow,
    group: S.at.group, photo: S.at.photo, editing: S.tab === 'colour' && S.editing !== null,
  };
  const root = S.root, key = placeKey(root, place);
  clearTimeout(placeTimer);
  if (key === placeSent) return;
  placeTimer = setTimeout(() => { placeSent = key; api('/api/place', { root, place }).catch(() => {}); }, 400);
}

const TAB_NAME = { photos: 'All photos', duplicates: 'Review', colour: 'Edit', upload: 'Upload', cleanup: 'Clean up' };
/** Go back to where the folder was left (the Overview's "Continue"). */
function resume() {
  const r = S.resume;
  if (!r) return;
  S.resume = null;
  if (r.tab === 'duplicates') {
    S.filter = r.filter || 'all';
    S.reviewType = TYPES.some(([k]) => k === r.type) ? r.type : 'all';
    S.reviewShow = ['todo', 'done'].includes(r.show) ? r.show : 'all';
    S.groupFocus = r.group || 'next';
  }
  if (r.tab === 'colour') {
    if (r.editing && r.photo) S.lastEdit = r.photo; else S.editFocus = r.photo || null;
  }
  setTab(r.tab);
}

// ---------------------------------------------------------------- frame
function render() {
  const view = $('view');
  view.className = '';
  if (S.opening) {
    $('folder-name').textContent = baseName(S.opening.path);
    $('folder-path').textContent = S.opening.path;
    $('tabs').hidden = true;
    waiting(view, S.opening.title, S.opening.path);
    return;
  }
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
      h('div', { class: 'start-acts' },
        h('button', { class: 'btn primary', onclick: () => importCard() }, 'Import from a card…'),
        h('button', { class: 'btn', onclick: addFolder }, 'Open a folder already on this computer')),
      h('p', { class: 'muted small-text' }, 'Importing copies a memory card into a folder, checks every file against the card, ' +
        'and then scans the folder. Opening a folder skips straight to the scan.')));
    return;
  }
  const folder = S.folders.find((f) => f.path === S.root);
  $('folder-name').textContent = folder ? folder.name : S.root;
  $('folder-path').textContent = S.root;
  $('tabs').hidden = false;
  for (const b of $('tabs').children) b.classList.toggle('on', b.dataset.tab === S.tab);

  if (!S.summary) { waiting(view, `Opening ${folder ? folder.name : baseName(S.root)}…`, S.root); return; }
  if (S.summary.error) { view.replaceChildren(h('div', { class: 'empty' }, h('p', {}, S.summary.error))); return; }
  if (!S.summary.indexed && S.tab !== 'cleanup' && busy() && S.job.root === S.root) {
    const importing = S.job.action === 'import';
    view.replaceChildren(h('div', { class: 'empty' },
      h('h1', {}, importing ? 'Importing from the card…' : 'Scanning…'),
      h('p', {}, importing
        ? 'Each file is copied, read back and compared with the card, and then the folder is scanned. ' +
          'Leave the card in until it says the import is finished.'
        : 'The photos and videos are being read, compared and the best shots picked. ' +
          'Nothing in the folder is changed. This page fills in when the scan is done.'),
      // The same progress as the bar at the bottom, kept in step by renderJob.
      h('div', { class: 'empty-job' }, h('b', { id: 'page-stage' }), ' ', h('span', { id: 'page-count', class: 'muted' })),
      h('div', { class: 'bar empty-bar' }, h('div', { id: 'page-fill' }))));
    renderJob();
    return;
  }
  if (!S.summary.indexed && S.tab !== 'cleanup') {
    view.replaceChildren(h('div', { class: 'empty' },
      h('h1', {}, 'This folder has not been scanned'),
      h('p', {}, 'Scanning indexes the photos and videos, finds the duplicates and picks the best shot in ' +
        'each burst. It changes nothing in the folder apart from adding a .photofocus index.'),
      h('button', { class: 'btn primary', onclick: () => startJob('scan') }, 'Scan this folder')));
    return;
  }
  // Back on the Edit tab: the photo that was open there, once the photos are in.
  if (S.tab === 'colour' && S.photos && S.wantEdit) {
    const i = S.photos.findIndex((x) => x.file_id === S.wantEdit);
    S.editing = i >= 0 ? i : null;
    S.wantEdit = null;
  }
  // Each screen keeps its place: leaving one notes how far down it was, coming
  // back scrolls there again once its photos are in.
  const key = S.tab === 'colour' && S.editing !== null ? 'colour:editor' : S.tab;
  if (S.shownKey !== key) {
    if (S.shownKey && S.restoreTo === null) S.place[S.shownKey] = view.scrollTop;
    S.shownKey = key;
    S.restoreTo = S.place[key] || 0;
  }
  ({ overview: viewOverview, photos: viewPhotos, duplicates: viewDuplicates, colour: viewColour, upload: viewUpload, cleanup: viewCleanup })[S.tab](view);
  const ready = { photos: S.all, duplicates: S.groups, colour: S.photos, upload: S.dest }[S.tab] !== null;
  if (S.restoreTo !== null && ready) { restoreScroll(view, S.restoreTo); S.restoreTo = null; }
  notePlace();
}

// Scroll a page back to where it was. The grids add photos as they come into
// view, so the place may only exist after a few more have been added: keep
// asking for it, frame by frame, until it is reached or the user scrolls.
let restoreToken = 0;
function restoreScroll(view, top) {
  const token = ++restoreToken;
  if (!top) return;
  let tries = 0;
  const step = () => {
    if (token !== restoreToken) return;
    view.scrollTop = top;
    if (view.scrollTop >= top - 1 || ++tries > 300) return;
    requestAnimationFrame(step);
  };
  step();
}

function setTab(tab) {
  if (S.tab === 'colour' && tab !== 'colour') {
    S.lastEdit = S.editing !== null && S.photos && S.photos[S.editing] ? S.photos[S.editing].file_id : null;
  }
  if (tab === 'colour' && S.tab !== 'colour') S.wantEdit = S.lastEdit || null;
  // Leaving the editor by a tab: the photo that was open has been looked at.
  if (S.tab === 'colour' && S.editing !== null && S.photos && S.photos[S.editing] && !S.photos[S.editing].seen) {
    api('/api/seen', { root: S.root, file_ids: [S.photos[S.editing].file_id], what: 'edit' }).catch(() => {});
  }
  S.resume = null;   // the user has moved on from where the folder was left
  S.tab = tab;
  S.editing = null;
  if (tab === 'duplicates') S.groups = null;   // always fresh: picks may have changed elsewhere
  if (tab === 'colour') S.photos = null;
  if (tab === 'photos') S.all = null;
  refresh();
}

// ---------------------------------------------------------------- jobs
const busy = () => S.job && S.job.state === 'running';

async function startJob(action, options) {
  if (busy()) { toast('Wait for the current job to finish, or stop it.'); return; }
  // Shown at once, before the server answers: the click must be seen to have worked.
  const before = S.job;
  S.job = { id: null, root: S.root, action, state: 'running', stage: 'Starting…', done: 0, total: 0, log: [] };
  render();   // the page itself changes too: a folder being scanned no longer says "not scanned"
  renderJob();
  try {
    S.job = await api('/api/job', { root: S.root, action, options: options || {} });
  } catch (e) { S.job = before; render(); renderJob(); toast(e.message); return; }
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
    if ($('page-stage')) {   // the page of a folder being scanned for the first time shows it too
      $('page-stage').textContent = j.stage;
      $('page-count').textContent = $('job-count').textContent;
      $('page-fill').style.width = $('job-fill').style.width;
    }
  } else {
    $('job-stage').textContent = { done: 'Done.', failed: 'Failed.', cancelled: 'Stopped.' }[j.state] || j.state;
    $('job-count').textContent = j.error || j.log.slice(-3).join('  ·  ');
    $('job-fill').style.width = '100%';
  }
}

async function jobEnded() {
  if (S.job && S.job.action === 'tiff') { render(); return; }   // nothing in the folder changed
  S.stamp = Date.now();
  S.groups = S.photos = S.all = S.dest = null;
  S.editing = null;
  await loadLibrary().catch(() => {});
  if (S.job && S.job.root === S.root) await refresh();
  else render();   // buttons held back while the job ran are let go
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
        `(${bytes(size)}). Nothing moves yet: open "${name(aside)}" to go through them under Review, ` +
        'then press "Move aside" there.',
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
      'to be set aside; they only move when you press "Move aside" in that folder.'),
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
// Help shown under a step when its "?" is pressed: [heading, explanation] pairs.
const STEP_HELP = {
  1: [
    ['What it does.', 'Reads every photo and video in this folder and its subfolders, then finds exact copies, shots that look alike (bursts, repeated poses) and RAW + JPEG pairs of the same shot.'],
    ['Picking the best shot.', 'In each group of similar photos one is chosen to keep: faces with open eyes count most, then sharpness. The rest are marked to set aside. Nothing is moved yet.'],
    ['Second-look suggestions.', 'Photos that look blurry, nearly black, blown out or blank (a lens cap, a pocket, a plain surface), screenshots and very short videos are pointed out. They are only suggestions and are never set aside for you.'],
    ['Same-scene groups.', 'Shots of the same subject taken moments apart, such as a group asked to pose again or a car from several sides, are put together and the best one is suggested (eyes open, then sharpness). Unless you choose otherwise all of them are kept; on the Review tab you can have the scan keep only the best of each group, and set how loosely they are matched.'],
    ['What it changes.', 'Nothing of yours. It adds one hidden folder, .photofocus, holding the index and previews.'],
    ['When to scan again.', 'After adding photos to the folder or removing some. Picks you made yourself are kept.'],
  ],
  2: [
    ['What to do.', 'Open the Review tab and look through the groups. In each one, the photo marked Keep stays and those marked Set aside will be moved in step 3.'],
    ['Changing a pick.', 'Click a photo to see it large. Press K to keep it or X to set it aside, or use the buttons. You can keep more than one photo in a group, or all of them.'],
    ['Your choices stick.', 'A pick you make by hand is remembered in this folder and survives scanning again.'],
    ['Keeping count.', 'When a group is right, press "Looks right" (Enter in the large view): it is ticked as reviewed and the next one comes up. Changing a pick ticks the group too. The tab counts how many are done, "Not reviewed" shows only the rest, and "Mark all as reviewed" is there if you trust the scan.'],
    ['Stopping and coming back.', 'The ticks are kept in this folder. Close the app whenever you like: when the folder is opened again the Overview says how many groups are left and offers to continue where you were. A group that a later scan adds a shot to comes back as not reviewed.'],
    ['Nothing moves here.', 'Reviewing only changes the marks. Files move in the next step, and only when you press the button.'],
  ],
  3: [
    ['What it does.', 'Moves every photo marked Set aside out of the way, into one of two folders inside this folder, keeping the same subfolder layout.'],
    ['Two folders.', '_dupes gets what the scan picked: exact copies and the weaker of similar shots. _rejected gets what you set aside yourself. So you can empty the duplicates without a second look and still go through your own rejects separately.'],
    ['Is anything deleted?', 'No. The files are only moved. "Undo last move" puts them back exactly where they were.'],
    ['Why do it.', 'The main folder is left holding only the photos you are keeping, and the copies written in step 5 leave the set-aside ones out.'],
    ['Seeing them afterwards.', '"See what was set aside" lists everything in _dupes and _rejected with a picture of each. Any one of them can be put back on its own; it is then marked as kept.'],
    ['Deleting for good.', 'Only you can do that, from the Clean up tab, once you are sure. It is the one step in the app that cannot be undone.'],
  ],
  4: [
    ['What it does.', 'Moves the kept photos and videos into folders named by the date they were taken, gives them new names, or both.'],
    ['The folders list.', 'Choose year, year and month, or year, month and day; the example shows this folder\'s earliest photo. Or leave the folders as they are and only rename.'],
    ['Date in front.', 'Puts the date and time in front of each name, so files sort by time everywhere.'],
    ['A name and a number.', 'Type a name such as Diwali and every kept photo becomes Diwali_001, Diwali_002 and so on, in the order they were taken. The number is as wide as the shoot needs, so the files sort correctly. Photos with no date come last. A photo you set aside after it was numbered keeps its number, so it can always be put back; that number stays unused until the photo is deleted for good.'],
    ['What stays together.', 'A RAW, its JPEG and a Live Photo clip always move as one and share a number. Unless they are being numbered, files with no capture date stay as they are.'],
    ['Optional and undoable.', 'Skip it if you like your folder as it is. "Undo last organise" puts everything back.'],
  ],
  5: [
    ['What it does.', 'Fills the _fixed folder with the finished set: a colour-corrected copy of every kept photo, an untouched copy of photos that needed nothing, and the kept videos. Your originals are never changed.'],
    ['How colour is corrected.', 'White balance is judged for each photo and evened out across photos taken together, so a burst does not come out a different colour in each frame. Corrected photos get _wb at the end of their name.'],
    ['RAW: camera\'s own picture.', 'Uses the full-size picture the camera stores inside every RAW file. Fast, about a second a photo, with the camera\'s colour, noise reduction and lens correction. Right for most shoots.'],
    ['RAW: develop from sensor data.', 'Converts the RAW with RawTherapee in the background. Choose it when photos need a large exposure or colour change, or have blown highlights. About 6 seconds a photo and larger files. It applies to the whole folder.'],
    ['Edit photos.', 'Opens the Edit tab, where you can change any photo by hand: rotate, mirror, crop and level it, and set white balance amount, warmth, tint, exposure, contrast, highlights, shadows, faces and saturation. "Auto adjust" there sets exposure, contrast, highlights, shadows, faces and leveling for one photo or for all of them, and can be undone.'],
    ['Running it again.', 'Only what changed is rewritten: photos you adjusted, a different RAW choice, or picks you changed. Copies of photos you have since set aside are removed from _fixed.'],
    ['Keeping count in Edit.', 'A photo you open in Edit is ticked as reviewed when you go on to the next or close it. The Edit tab counts them and can show only those still to do, so a long shoot can be done over several sittings. "Auto adjust all" and looks do not tick anything: they do not mean you looked.'],
  ],
  6: [
    ['What to upload.', 'The _fixed folder is the finished set: corrected copies and the kept videos. The Upload tab can send that, or the kept originals as they came from the camera.'],
    ['Where to.', 'A destination is set up once on the Upload tab and then used for any folder: another folder or drive, an Amazon S3 bucket (or a compatible service), or Google Photos.'],
    ['Without subfolders.', 'For a folder or drive, the Upload tab can put every file in one folder instead of keeping this folder\'s subfolders. Two files with the same name are kept apart: the one in a subfolder gets the subfolder added to its name.'],
    ['Running it again.', 'Only files that are new or changed since the last upload are sent, so an upload that was stopped is simply started again. Nothing is ever deleted at the destination.'],
    ['What stays here.', 'Your originals, the set-aside photos in _dupes and _rejected and the copies in _fixed all remain in this folder until you remove them yourself.'],
  ],
};

// "What I did": what the scan, or auto adjust, did to the folder, in lines the
// engine words (explain.py). Each line opens the photos it is about. The last
// lines are shown at once while the new ones are fetched, so nothing jumps.
const SUMMARY = {};
function summaryCard(what, title, open) {
  const body = h('div', {});
  const card = h('div', { class: 'card what-did', hidden: true }, h('h2', {}, title), body);
  const fill = (lines) => {
    card.hidden = !lines.length;
    body.replaceChildren(...lines.map((l) => h('div', { class: `did-line${l.sub ? ' sub' : ''}` },
      h('span', { class: 'grow' }, l.text),
      l.ids.length ? h('button', { class: 'btn small', onclick: () => open(l) },
        l.ids.length === 1 ? 'Show it' : `Show ${l.ids.length}`) : null)));
  };
  const held = SUMMARY[what];
  if (held && held.root === S.root) fill(held.lines);
  const root = S.root;
  api(`/api/explain?${query({ root, what })}`)
    .then((d) => { SUMMARY[what] = { root, lines: d.lines }; if (S.root === root) fill(d.lines); })
    .catch(() => {});
  return card;
}

// Which step of the overview each kind of job belongs to.
const JOB_STEP = { auto: 5, auto_undo: 5, scan: 1, import: 1, apply: 3, undo: 3, organise: 4, organise_undo: 4, fix: 5, upload: 6 };

function viewOverview(view) {
  const s = S.summary, sum = s.summary, kinds = sum.by_kind;
  const count = (k) => (kinds[k] ? kinds[k].count : 0);
  // What has been moved aside so far, by folder: "51 in _dupes, 7 in _rejected".
  const inFolder = (k) => s.usage[k] || { files: 0, bytes: 0 };
  const asideFiles = inFolder('dupes').files + inFolder('rejected').files;
  const asideWhere = [['dupes', '_dupes'], ['rejected', '_rejected']]
    .filter(([k]) => inFolder(k).files).map(([k, name]) => `${inFolder(k).files} in ${name}`).join(', ');
  const tile = (num, label) => h('div', { class: 'tile' }, h('div', { class: 'num' }, num), h('div', { class: 'label' }, label));
  const tiles = h('div', { class: 'tiles' },
    tile(sum.total_files, `files · ${bytes(sum.total_bytes)} · ${plural(count('image'), 'photo')}, ${count('raw')} RAW, ${plural(count('video'), 'video')}`),
    tile(sum.groups, 'groups of duplicates or similar shots'),
    s.to_move.files || !asideFiles
      ? tile(s.to_move.files, `files to set aside · ${bytes(s.to_move.bytes)}` +
          (asideFiles ? ` · ${asideWhere} already` : ''))
      : tile(asideFiles, `files set aside · ${asideWhere} · ${bytes(inFolder('dupes').bytes + inFolder('rejected').bytes)}`),
    tile(s.fixed, s.fixed
      ? `photos in _fixed · ${s.fixed_changed} colour-corrected, ${s.fixed - s.fixed_changed} left as shot`
      : 'photos written to _fixed'));

  // The workflow, top to bottom. Exactly one step is "next": the first thing
  // still to do. The others say whether they are done, optional or not needed.
  // Reviewed so far: groups on the Review tab, photos on the Edit tab.
  const rv = s.review || { groups: 0, groups_done: 0, photos: 0, photos_done: 0 };
  const left = rv.groups - rv.groups_done;
  const toReview = sum.groups > 0 && (s.to_move.files > 0 || sum.undecided_groups > 0);
  const next = toReview && (left > 0 || sum.undecided_groups > 0) ? 2
    : s.to_move.files > 0 ? 3
    : s.to_write > 0 ? 5 : 6;
  const LABEL = { done: 'Done', next: 'Next', optional: 'Optional', none: 'Nothing to do', later: 'Later', running: 'Working…' };
  // While a job runs, nothing else can start: its own step shows the progress
  // and every button that would start a job is held back.
  const held = busy();
  const running = held && S.job.root === S.root ? JOB_STEP[S.job.action] || 0 : 0;
  const step = (n, state, title, text, ...acts) => {
    if (n === running) state = 'running';
    const open = S.help.has(n);
    const toggle = () => { if (open) S.help.delete(n); else S.help.add(n); render(); };
    return h('div', { class: `step ${state}` },
      h('div', { class: 'row' },
        h('div', { class: 'n' }, state === 'done' ? '✓' : n),
        h('div', { class: 'what grow' },
          h('b', {}, title, h('span', { class: `state ${state}` }, LABEL[state])),
          h('span', { class: 'muted' }, text),
          // Worded, and on its own line: a bare "?" beside the state read as "Done?".
          h('button', { class: `help-btn${open ? ' on' : ''}`, 'aria-expanded': String(open), onclick: toggle },
            open ? 'Hide explanation' : 'What does this step do?')),
        h('div', { class: 'acts' }, acts)),
      // The same progress as the bar at the bottom, kept in step by renderJob.
      n === running ? h('div', { class: 'step-job' },
        h('div', { class: 'bar' }, h('div', { id: 'page-fill' })),
        h('b', { id: 'page-stage' }), h('span', { id: 'page-count', class: 'muted' })) : null,
      open ? h('div', { class: 'help' }, STEP_HELP[n].map(([head, body]) =>
        h('p', {}, h('b', {}, head), ' ', body))) : null);
  };
  // `working` is what the button says while its own job runs: [job action, label].
  const act = (n, label, onclick, extra, working) => h('button',
    { class: `btn${n === next ? ' primary' : ''}`, onclick, ...(extra || {}),
      disabled: !!(working && held) || !!(extra && extra.disabled) },
    working && n === running && S.job.action === working[0] ? working[1] : label);
  const state = (n, done, fallback) => (n === next ? 'next' : done ? 'done' : fallback);

  const hand = s.picks_by_hand ? ` ${plural(s.picks_by_hand, 'pick')} changed by you.` : '';
  const steps = h('div', { class: 'steps' },
    step(1, 'done', 'Scan',
      `${plural(sum.total_files, 'file')} indexed and the best shot picked in each group of similar photos. ` +
      'Scan again after adding or removing photos; your own picks are kept.',
      act(1, 'Scan again', () => startJob('scan'), null, ['scan', 'Scanning…'])),
    step(2, state(2, sum.groups > 0 && left === 0, sum.groups ? 'later' : 'none'), 'Review the picks',
      sum.groups
        ? `${plural(sum.groups, 'group')} of similar shots. Check which photo is kept in each, and change any you disagree with.` +
          (rv.groups ? (left ? ` ${rv.groups_done} of ${rv.groups} reviewed, ${left} left.` : ` All ${rv.groups} reviewed.`) : '') + hand +
          (sum.undecided_groups ? ` ${sum.undecided_groups} still undecided.` : '')
        : 'No duplicates or similar shots were found.',
      // With some done and some left, the button goes to the first group still to do.
      sum.groups ? act(2, rv.groups_done && left ? 'Continue review' : 'Review picks',
        () => { if (left) S.groupFocus = 'next'; setTab('duplicates'); }) : null),
    step(3, state(3, s.moved_aside > 0, s.to_move.files ? 'later' : 'none'), 'Move the set-aside photos',
      s.to_move.files
        ? `${moveSplit(s.to_move)} (${bytes(s.to_move.bytes)}). Nothing is deleted, and it can be undone.`
        : (asideFiles ? `Moved aside: ${asideWhere}.` : 'Nothing to move.'),
      s.moved_aside ? h('button', { class: 'btn', onclick: () => { S.filter = inFolder('dupes').files ? 'aside' : 'rejected'; setTab('duplicates'); } }, 'See what was set aside') : null,
      s.undoable ? h('button', { class: 'btn', disabled: held, onclick: undoMoves }, `Undo last move (${s.undoable})`) : null,
      act(3, 'Move aside', applyMoves, { disabled: !s.to_move.files }, ['apply', 'Moving…'])),
    organiseStep(step, s),
    step(5, state(5, s.fixed > 0 && !s.to_write, 'later'), 'Write corrected copies',
      (s.to_write
        ? `${plural(s.to_write, 'copy', 'copies')} to write or bring up to date. `
        : (s.fixed ? `_fixed is up to date: ${s.fixed_changed} colour-corrected, ${s.fixed - s.fixed_changed} left as shot because they needed nothing` +
            `${count('video') ? `, plus ${plural(count('video'), 'video')} copied as ${count('video') === 1 ? 'it is' : 'they are'}` : ''}. ` : '')) +
      'Every kept photo and video gets a copy in _fixed; colour is corrected only where it needs it. ' +
      (s.adjusted ? `${plural(s.adjusted, 'photo')} adjusted.` : 'Change individual photos under Edit first if you like.') +
      (rv.photos_done ? ` ${rv.photos_done} of ${plural(rv.photos, 'photo')} reviewed in Edit.` : ''),
      count('raw') ? rawChoice(s.raw) : null,
      h('button', { class: 'btn', onclick: () => setTab('colour') }, 'Edit photos'),
      act(5, s.fixed ? 'Write copies again' : 'Write copies', () => startJob('fix'), null, ['fix', 'Writing copies…'])),
    step(6, state(6, false, 'later'), 'Upload',
      s.fixed
        ? `_fixed holds ${plural(s.fixed, 'photo')} and the kept videos: the finished set. Send it to a drive, a bucket or Google Photos from the Upload tab.`
        : 'When the copies are written, the _fixed folder is the set to upload.',
      h('button', { class: 'btn', disabled: !(s.usage.fixed && s.usage.fixed.files),
        onclick: () => window.host.openFolder(s.usage.fixed.path) }, 'Open _fixed folder'),
      act(6, 'Upload…', () => setTab('upload'))));

  const NEXT_TEXT = {
    2: 'Next: review which photo is kept in each group of similar shots.' +
      (rv.groups_done && left ? ` ${left} of ${plural(rv.groups, 'group')} left.` : ''),
    3: 'Next: move the set-aside photos out of the way. Duplicates go to _dupes, your own rejects to _rejected, and any of them can be put back.',
    5: 'Next: write the corrected copies.',
    6: 'All done. The _fixed folder is ready to upload.',
  };
  const li = s.last_import;
  const imported = li ? h('div', { class: `import-note${li.failed ? ' bad' : ''}` },
    li.failed
      ? `Import from ${li.source}: ${li.failed} of ${plural(li.files, 'file')} could NOT be copied. Do not format the card; import again.`
      : `Imported from ${li.source} on ${new Date(li.at * 1000).toLocaleString()}: all ${plural(li.files, 'file')} copied and checked against the card. The card can be formatted.`) : null;
  const banner = h('div', { class: `next-banner${next === 6 ? ' finished' : ''}` }, NEXT_TEXT[next]);
  // Where the folder was left last time, until the user goes somewhere.
  const r = S.resume;
  const leftAt = !r ? ''
    : r.tab === 'duplicates' ? (rv.groups ? `Review, ${rv.groups_done} of ${plural(rv.groups, 'group')} reviewed` : 'Review')
    : r.tab === 'colour' ? (r.editing && r.photo_name ? `Edit, with ${r.photo_name} open` : 'Edit') +
        (rv.photos ? `, ${rv.photos_done} of ${plural(rv.photos, 'photo')} reviewed` : '')
    : TAB_NAME[r.tab] || '';
  const resumeBar = r ? h('div', { class: 'only-bar resume-bar' },
    h('span', { class: 'grow' }, h('b', {}, 'Where you left off: '), `${leftAt}.`),
    h('button', { id: 'resume', class: 'btn primary', onclick: resume }, 'Continue')) : null;

  const did = summaryCard('scan', 'What the scan did', (l) => {
    setTab('photos');
    S.allIds = { ids: l.ids, label: l.text };   // after setTab, which clears it
    S.allFilter = 'all'; S.allType = 'all'; S.allSearch = ''; S.allCamera = '';
  });
  view.replaceChildren(...[tiles, imported, resumeBar, banner, did, steps].filter(Boolean));
  if (running) renderJob();   // fill in the step's progress line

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
    ['auto', 'RAW: camera\'s picture, sensor data where needed', raw.engine
      ? 'The camera\'s own picture, except for photos corrected a long way (half a stop of exposure or more, a large white balance ' +
        'change, or darkened with blown highlights): those are converted by RawTherapee from the sensor data, about 6 seconds each.'
      : raw.can_install ? 'Uses RawTherapee for the photos that need it; the app downloads it the first time you choose this.'
      : 'Needs RawTherapee, which is not installed on this computer.'],
    ['engine', 'RAW: develop from sensor data', raw.engine
      ? 'Every RAW converted by RawTherapee: best for big exposure or colour corrections and blown highlights. About 6 seconds a photo.'
      : raw.can_install ? 'Converted by RawTherapee, which the app downloads the first time you choose this.'
      : 'Needs RawTherapee, which is not installed on this computer.'],
  ];
  const needsEngine = (value) => value === 'engine' || value === 'auto';
  if (raw.source === 'develop') options.push(['develop', 'RAW: plain built-in converter', 'Basic conversion, kept for cameras with no picture inside the RAW.']);
  const current = options.find((o) => o[0] === raw.source) || options[0];
  return h('select', {
    title: current[2],
    onchange: async (e) => {
      if (needsEngine(e.target.value) && !raw.engine) { render(); installEngine(raw, e.target.value); return; }
      try {
        S.summary.raw = (await api('/api/option', { root: S.root, key: 'raw_source', value: e.target.value })).raw;
        S.photos = null;   // previews depend on the choice
        S.stamp = Date.now();
        toast('Copies already written will be redone the next time you write copies.');
      } catch (err) { toast(err.message); }
      render();
    },
  }, options.map(([value, label, title]) => h('option', {
    value, title, selected: value === raw.source, disabled: needsEngine(value) && !raw.engine && !raw.can_install,
  }, needsEngine(value) && !raw.engine && raw.can_install ? `${label} (downloads RawTherapee)` : label)));
}

// Developing from sensor data needs RawTherapee. The app fetches it once, for
// every folder; the job then switches this folder over to it.
async function installEngine(raw, source) {
  if (busy()) { toast('Wait for the current job to finish, or stop it.'); return; }
  const ok = await ask({
    title: 'Download RawTherapee?',
    body: h('div', {},
      h('p', { class: 'import-line' }, `Developing RAW files from sensor data is done by RawTherapee ${raw.version}, a separate free program ` +
        `(GPL v3). The app downloads it once (${bytes(raw.download_bytes)}) from RawTherapee's own releases on GitHub, ` +
        'checks the download against its known checksum, and keeps it in its own tools folder. Nothing else is installed on this computer.'),
      h('p', { class: 'import-line' }, 'Nothing about this computer or your photos is sent. When it is ready, this folder is switched to it.')),
    ok: 'Download', wide: true,
  });
  if (ok) startJob('engine_install', { source: source === 'auto' ? 'auto' : 'engine' });
}

// 16-bit TIFFs of RAW photos, for an editor or a print lab: developed from the
// sensor data with each photo's adjustments, into a folder chosen here.
async function exportTiff(ids) {
  if (busy()) { toast('Wait for the current job to finish, or stop it.'); return; }
  if (!(S.summary.raw || {}).engine) {
    toast('TIFFs are developed by RawTherapee. On the Overview, under "Write corrected copies", choose a RAW source that uses sensor data once, and the app downloads it.');
    return;
  }
  const dest = await window.host.pickFolder('Choose the folder the TIFFs go to (not inside this photo folder)');
  if (dest) startJob('tiff', { file_ids: ids, dest });
}

function organiseStep(step, s) {
  // The examples in the lists use this folder's own earliest photo, so they
  // read like the folders and names that will be made.
  const [y, m, d] = (s.first_date || new Date().toLocaleDateString('en-CA')).split('-');
  const layout = h('select', { title: 'Which folders the photos go into, by the date each was taken', onchange: (e) => { S.layout = e.target.value; } },
    [['year/month', `Folders: ${y} / ${m}`], ['year/month/day', `Folders: ${y} / ${m} / ${d}`], ['year', `Folders: ${y}`],
      ['keep', 'Leave folders as they are']]
      .map(([value, label]) => h('option', { value, selected: value === S.layout }, label)));
  const naming = h('select', { title: 'What the files are called afterwards', onchange: (e) => { S.naming = e.target.value; render(); } },
    [['keep', 'Keep file names'], ['date', `Date in front: ${y}${m}${d}_101500_IMG_1234`], ['prefix', 'A name and a number']]
      .map(([value, label]) => h('option', { value, selected: value === S.naming }, label)));
  const shots = s.summary && s.summary.files ? String(s.summary.files).length : 3;
  const prefix = S.naming !== 'prefix' ? null : h('input', {
    type: 'text', class: 'find', placeholder: 'Name, e.g. Diwali', value: S.prefix, spellcheck: false, maxlength: 60,
    title: `Photos are numbered in the order they were taken: Diwali_${'1'.padStart(shots, '0')}, Diwali_${'2'.padStart(shots, '0')} … A RAW and its JPEG share a number.`,
    oninput: (e) => { S.prefix = e.target.value; },
  });
  return step(4, s.organise_undoable ? 'done' : 'optional', 'Organise and rename',
    'Move the kept photos and videos into folders by capture date, rename them, or both. Recorded, so it can be undone.',
    s.organise_undoable ? h('button', { class: 'btn', disabled: busy(), onclick: undoOrganise }, `Undo last organise (${s.organise_undoable})`) : null,
    layout, naming, prefix,
    h('button', { class: 'btn', disabled: busy(), onclick: organise },
      busy() && S.job.root === S.root && S.job.action === 'organise' ? 'Organising…' : 'Organise…'));
}

async function organise() {
  if (busy()) { toast('Wait for the current job to finish, or stop it.'); return; }
  const choice = { layout: S.layout, rename: S.naming === 'date', prefix: S.naming === 'prefix' ? S.prefix.trim() : '' };
  if (S.naming === 'prefix' && !choice.prefix) { toast('Type the name the photos should get, for example Diwali.'); return; }
  let plan;
  try {
    plan = await api(`/api/organise/plan?${query({ root: S.root, layout: choice.layout, rename: choice.rename ? '1' : '0', prefix: choice.prefix })}`);
  } catch (e) { toast(e.message); return; }
  const notes = [
    plan.in_place ? `${plural(plan.in_place, 'file')} already in place.` : '',
    plan.undated ? `${plural(plan.undated, 'file')} with no capture date will stay as they are.` : '',
    plan.conflicts ? `${plural(plan.conflicts, 'file')} would collide with an existing name and will stay.` : '',
  ].filter(Boolean).join(' ');
  if (!plan.files) { toast(`Nothing to do. ${notes}`); return; }
  const what = [
    plan.moving ? `${plural(plan.moving, 'file')} will move into ${plural(plan.folders, 'folder')} inside this folder` : '',
    plan.renaming ? `${plural(plan.renaming, 'file')} will get a new name` : '',
  ].filter(Boolean).join(', and ');
  const body = h('div', {},
    h('div', {}, `${what}. Nothing is deleted, and "Undo last organise" puts them back with their old names. ${notes}`),
    h('div', { class: 'plan-list' }, plan.examples.map((m) => h('div', {}, `${m.from}  →  ${m.to}`)),
      plan.files > plan.examples.length ? h('div', {}, `… and ${plan.files - plan.examples.length} more`) : null));
  if (await ask({ title: `${plan.moving ? 'Organise' : 'Rename'} ${plural(plan.files, 'file')}?`, body, ok: plan.moving ? 'Organise' : 'Rename' })) {
    startJob('organise', choice);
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

// "3 picked by the scan will move to _dupes and 7 set aside by you to _rejected"
function moveSplit(t) {
  const auto = t.files - (t.by_hand || 0);
  return [auto ? `${auto} picked by the scan will move to _dupes` : '',
    t.by_hand ? `${t.by_hand} set aside by you ${auto ? '' : 'will move '}to _rejected` : '']
    .filter(Boolean).join(' and ');
}

async function applyMoves() {
  const t = S.summary.to_move;
  const rv = S.summary.review || { groups: 0, groups_done: 0 };
  const left = rv.groups - rv.groups_done;
  const ok = await ask({
    title: `Move ${plural(t.files, 'file')} aside?`,
    body: `${moveSplit(t)} (${bytes(t.bytes)}), inside this folder, ` +
      'keeping their sub-folders. Nothing is deleted, and "Undo last move" puts them back.' +
      (left ? ` You have not reviewed ${left} of the ${plural(rv.groups, 'group')} yet.` : ''),
    ok: 'Move aside',
  });
  if (ok) startJob('apply');
}

async function undoMoves() {
  const ok = await ask({
    title: `Put ${plural(S.summary.undoable, 'file')} back?`,
    body: 'The files moved by the last "Move aside" go back to where they were.',
    ok: 'Put them back',
  });
  if (ok) startJob('undo');
}

// ---------------------------------------------------------------- all photos
// Every photo and video of the folder, wherever it has ended up, with filters.
const ALL_FILTERS = [
  ['all', 'All', () => true],
  ['kept', 'Kept', (p) => p.where === 'kept'],
  ['marked', 'Marked to set aside', (p) => p.where === 'marked'],
  ['dupes', 'In _dupes', (p) => p.where === 'dupes'],
  ['rejected', 'In _rejected', (p) => p.where === 'rejected'],
  ['corrected', 'Colour-corrected', (p) => p.copy === 'corrected'],
  ['as_shot', 'Left as shot', (p) => p.copy === 'as_shot'],
  ['unwritten', 'No copy written yet', (p) => p.where === 'kept' && !p.copy && p.kind !== 'video'],
  ['adjusted', 'Adjusted by me', (p) => p.adjusted],
  ['by_hand', 'Picked by me', (p) => p.by_hand],
  ['look', 'Worth a second look', (p) => !!p.look],
  ['scene', 'In a same-scene group', (p) => p.scene],
  ['single', 'Not in any group', (p) => !p.grouped],
];
const WHERE_TAG = {
  kept: ['keeper', 'Kept'], marked: ['move', 'To set aside'],
  dupes: ['move', 'In _dupes'], rejected: ['move', 'In _rejected'],
};
// Already moved out of the folder, to either of the two set-aside folders.
const isAside = (p) => p.where === 'dupes' || p.where === 'rejected';

async function loadAll() {
  try {
    S.all = (await api(`/api/all?${query({ root: S.root })}`)).photos;
  } catch (e) { S.all = []; toast(e.message); }
  if (S.tab === 'photos') render();
}

async function openInEditor(fileId) {
  S.wantEdit = null;
  S.tab = 'colour';
  S.photos = null;
  await loadPhotos();
  const i = (S.photos || []).findIndex((p) => p.file_id === fileId);
  S.editing = i >= 0 ? i : null;
  if (i < 0) toast('That photo has no corrected copy to adjust (it is set aside, or a video).');
  render();
}

function viewPhotos(view) {
  if (!S.all) { view.replaceChildren(h('p', { class: 'muted' }, 'Loading…')); loadAll(); return; }
  const name = (p) => p.rel_path.split('/').pop();
  const cameras = [...new Set(S.all.map((p) => p.camera).filter(Boolean))].sort();
  const search = S.allSearch.trim().toLowerCase();
  const only = S.allIds ? new Set(S.allIds.ids) : null;
  const narrowed = S.all.filter((p) => (!S.allCamera || p.camera === S.allCamera)
    && (!search || p.rel_path.toLowerCase().includes(search)) && (!only || only.has(p.file_id)));
  // Two filters that work together: what has happened to a file (the first row)
  // and whether it is a photo or a video (the second). Each row's counts are
  // for the other row's current choice, so a count is what a click would show.
  const mixed = narrowed.some(isVideo) && narrowed.some((p) => !isVideo(p));
  if (!mixed) S.allType = 'all';   // nothing to choose between
  const typed = ofType(S.allType);
  const test = ALL_FILTERS.find((f) => f[0] === S.allFilter)[2];
  const shown = narrowed.filter((p) => test(p) && typed(p));
  const sorts = {
    time: null,   // as delivered: by capture time, set-aside files last
    name: (a, b) => name(a).localeCompare(name(b), undefined, { numeric: true }),
    size: (a, b) => b.size - a.size,
    iso: (a, b) => (b.iso || 0) - (a.iso || 0),
  };
  if (sorts[S.allSort]) shown.sort(sorts[S.allSort]);

  const chips = h('div', { class: 'chip-rows' },
    h('div', { class: 'chip-row' }, ALL_FILTERS.map(([key, label, fn]) => {
      const n = narrowed.filter((p) => fn(p) && typed(p)).length;
      return n || key === 'all' || key === S.allFilter ? h('button', {
        class: `chip${S.allFilter === key ? ' on' : ''}`, onclick: () => { S.allFilter = key; render(); },
      }, `${label} (${n})`) : null;
    })),
    mixed ? h('div', { class: 'chip-row' }, h('span', { class: 'chip-label narrow' }, 'Of those'),
      TYPES.map(([key, label]) => h('button', {
        class: `chip${S.allType === key ? ' on' : ''}`, onclick: () => { S.allType = key; render(); },
      }, `${label} (${narrowed.filter((p) => test(p) && ofType(key)(p)).length})`))) : null);
  const find = h('input', {
    type: 'search', class: 'find', placeholder: 'Find by file name', value: S.allSearch,
    oninput: (e) => {
      S.allSearch = e.target.value;
      clearTimeout(find._t);
      find._t = setTimeout(() => { render(); const f = document.querySelector('.find'); f.focus(); f.setSelectionRange(f.value.length, f.value.length); }, 250);
    },
  });
  const pickList = (value, set, options, title) => h('select', { title, onchange: (e) => { set(e.target.value); render(); } },
    options.map(([v, label]) => h('option', { value: v, selected: v === value }, label)));
  const tools = h('div', { class: 'toolbar' },
    find,
    cameras.length > 1 ? pickList(S.allCamera, (v) => { S.allCamera = v; },
      [['', 'All cameras'], ...cameras.map((c) => [c, c])], 'Camera') : null,
    pickList(S.allSort, (v) => { S.allSort = v; },
      [['time', 'Sort: time taken'], ['name', 'Sort: name'], ['size', 'Sort: largest first'], ['iso', 'Sort: highest ISO first']], 'Order'),
    h('span', { class: 'muted small-text' },
      `${shown.length} of ${plural(S.all.length, 'file')} · ${bytes(shown.reduce((n, p) => n + p.size, 0))}. ` +
      'Click a photo to see it full screen and step through with the arrow keys; tick photos to keep or set aside several at once.'));

  // Ticked photos can be kept or set aside by hand, whether or not the scan
  // found them similar to anything.
  const canPick = (p) => !isAside(p);
  for (const id of [...S.allSel]) if (!S.all.some((p) => p.file_id === id && canPick(p))) S.allSel.delete(id);
  const setPicked = async (ids, role) => {
    if (busy()) { toast('Wait for the current job to finish, or stop it.'); return; }
    try {
      await api('/api/role', { root: S.root, file_ids: ids, role });
      toast(role === 'move'
        ? `${plural(ids.length, 'photo')} marked to set aside. "Move aside" on the Overview moves them to _rejected.`
        : `${plural(ids.length, 'photo')} marked as kept.`);
    } catch (e) { toast(e.message); }
    S.allSel.clear();
    S.all = S.groups = S.photos = null;
    refresh();
  };
  const selectable = shown.filter(canPick);
  const selBar = h('div', { class: 'toolbar selbar' },
    h('b', {}, S.allSel.size ? `${S.allSel.size} ticked` : 'None ticked'),
    h('button', { class: 'btn small', disabled: !selectable.length,
      onclick: () => { for (const p of selectable) S.allSel.add(p.file_id); render(); } }, `Tick all ${selectable.length} shown`),
    h('button', { class: 'btn small', disabled: !S.allSel.size, onclick: () => { S.allSel.clear(); render(); } }, 'Untick all'),
    h('button', { class: 'btn small danger', disabled: !S.allSel.size, onclick: () => setPicked([...S.allSel], 'move') }, 'Set aside'),
    h('button', { class: 'btn small', disabled: !S.allSel.size, onclick: () => setPicked([...S.allSel], 'keeper') }, 'Keep'),
    h('button', { class: 'btn small', disabled: !S.allSel.size || busy(),
      title: 'Give a saved look to the ticked photos. Photos set aside and videos are left out.',
      onclick: () => chooseLook([...S.allSel]) }, 'Apply a look…'),
    S.all.some((p) => p.kind === 'raw') ? h('button', {
      class: 'btn small', disabled: !S.allSel.size || busy(),
      title: 'Write the ticked RAW photos as 16-bit TIFFs, developed from the sensor data with their adjustments, for an editor or a print lab. About 200 MB each.',
      onclick: () => exportTiff([...S.allSel]),
    }, 'Export 16-bit TIFF…') : null);

  // A photo clicked opens the browser on what the grid shows, in its order;
  // closing it comes back here with that photo in view.
  const large = (p) => openBrowser(shown, shown.indexOf(p), (fileId) => { S.allFocus = fileId; render(); });

  const grid = h('div', { class: 'grid' });
  const onlyBar = S.allIds ? h('div', { class: 'only-bar' },
    h('span', { class: 'grow' }, h('b', {}, 'Showing only: '), S.allIds.label),
    h('button', { class: 'btn small', onclick: () => { S.allIds = null; render(); } }, 'Show every photo')) : null;
  view.replaceChildren(...[onlyBar, chips, tools, selBar, grid].filter(Boolean));
  if (!shown.length) { grid.append(h('p', { class: 'muted' }, 'No files match.')); return; }
  let next = 0;
  const sentinel = h('div', {});
  const more = () => {
    for (const p of shown.slice(next, next + 120)) {
      const [cls, label] = WHERE_TAG[p.where];
      const pic = h('img', { loading: 'lazy', alt: '', src: isAside(p) ? imgUrl('aside', p.move_id) : imgUrl('thumb', p.file_id) });
      const tick = canPick(p) ? h('input', {
        type: 'checkbox', class: 'tick', checked: S.allSel.has(p.file_id), title: 'Tick to keep or set aside',
        onclick: (e) => e.stopPropagation(),
        onchange: (e) => {
          if (e.target.checked) S.allSel.add(p.file_id); else S.allSel.delete(p.file_id);
          e.target.closest('.shot').classList.toggle('ticked', e.target.checked);
          const bar = document.querySelector('.selbar');
          bar.firstChild.textContent = S.allSel.size ? `${S.allSel.size} ticked` : 'None ticked';
          for (const b of [...bar.querySelectorAll('button')].slice(1)) b.disabled = !S.allSel.size;
        },
      }) : null;
      grid.insertBefore(h('div', { class: `shot${S.allSel.has(p.file_id) ? ' ticked' : ''}`, title: p.rel_path, 'data-id': p.file_id, onclick: () => large(p) },
        pic,
        playMark(p.kind === 'video'),
        tick,
        h('span', { class: `tag ${cls}` }, label),
        h('div', { class: 'name' }, name(p)),
        h('div', { class: 'muted marks' }, [
          p.kind === 'video' ? 'video' : null,
          p.copy === 'corrected' ? 'corrected' : p.copy === 'as_shot' ? 'as shot' : null,
          p.adjusted ? 'adjusted' : null, p.by_hand ? 'picked by me' : null, p.look ? 'second look' : null,
          p.seen ? '\u2713 reviewed' : null,
        ].filter(Boolean).join(' · ') || ' ')), sentinel);
    }
    next += 120;
    if (next >= shown.length) { watcher.disconnect(); sentinel.remove(); }
  };
  const watcher = new IntersectionObserver((entries) => {
    if (entries.some((e) => e.isIntersecting)) more();
  }, { root: view, rootMargin: '800px' });
  grid.append(sentinel);
  more();
  watcher.observe(sentinel);
  // Back from the browser: the photo last looked at, in view.
  if (S.allFocus) {
    const at = shown.findIndex((p) => p.file_id === S.allFocus);
    S.allFocus = null;
    while (at >= 0 && next <= at && next < shown.length) more();
    const el = at >= 0 ? grid.children[at] : null;
    if (el) el.scrollIntoView({ block: 'center' });
  }
}

// ---------------------------------------------------------------- duplicates
const ROLE_LABEL = { keeper: 'Keep', keep_both: 'Keep (RAW + JPEG)', move: 'Set aside', undecided: 'Undecided' };
const KIND_LABEL = {
  near: 'Similar shots', exact: 'Exact copies', raw_jpeg: 'RAW + JPEG', video: 'Similar videos',
  scene: 'Same scene', cross: 'Copies in another folder', cull: 'Worth a second look', manual: 'Set aside by you',
};
// Why a group exists, which is not the same thing for every kind: copies and
// near-copies are duplicates; a same-scene group is different pictures of one
// subject; the rest are single photos pointed out. Each has its own colour.
const FAMILY = {
  near: 'dupe', exact: 'dupe', raw_jpeg: 'dupe', video: 'dupe', cross: 'dupe',
  scene: 'scene', cull: 'look', manual: 'hand',
};
const FAMILY_LABEL = {
  dupe: ['Duplicates', 'The same picture more than once: copies, bursts, a RAW with its JPEG'],
  scene: ['Same scene', 'Different pictures of the same subject, taken moments apart. These are not duplicates.'],
  look: ['Second look', 'Single photos that may be mistakes. Nothing here resembles anything else.'],
  hand: ['Your picks', 'Photos you set aside yourself'],
};
const familyMark = (category) => {
  const f = FAMILY[category];
  return f ? h('span', { class: `fam fam-${f}`, title: FAMILY_LABEL[f][1] }, FAMILY_LABEL[f][0]) : null;
};
// The second filter, shared by All photos and Review: photos, videos or both.
const TYPES = [['all', 'Photos and videos'], ['photo', 'Photos'], ['video', 'Videos']];
const isVideo = (x) => (x.kind || x.file_kind) === 'video';
const ofType = (type) => (x) => type === 'all' || (type === 'video') === isVideo(x);
// A group counts as a video group when it holds a video, and as a photo group
// when it holds a photo (a Live Photo's group is both).
const groupOfType = (type) => (g) => type === 'all' || g.members.some(ofType(type));
const groupEls = new Map();

async function loadGroups() {
  try {
    // A group whose photos have all been moved has nothing left to decide; its
    // photos are listed under "Moved to _dupes".
    S.groups = (await api(`/api/groups?${query({ root: S.root })}`)).groups
      .filter((g) => g.members.some((m) => !m.moved));
  } catch (e) { S.groups = []; toast(e.message); }
  try {
    S.aside = (await api(`/api/aside?${query({ root: S.root })}`)).files;
  } catch (e) { S.aside = []; }
  if (S.tab === 'duplicates') render();
}

// A pick you made that is still in the folder (not yet moved to _dupes).
const byHand = (m) => m.by_hand && !m.moved;

// A group there is something to check in: not the user's own set-aside photos.
const toCheck = (g) => g.category !== 'manual';
const notDone = (g) => toCheck(g) && !g.reviewed;
const inFilter = (g) => (S.filter === 'all' ? true
  : S.filter === 'hand' ? g.members.some(byHand)
  : g.category === S.filter);

function shownGroups() {
  return S.groups.filter(groupOfType(S.reviewType)).filter(inFilter)
    .filter((g) => (S.reviewShow === 'todo' ? notDone(g) : S.reviewShow === 'done' ? toCheck(g) && g.reviewed : true));
}

// The third row of the Review tab: how far the review has got. Made again,
// in place, whenever a group is ticked.
function reviewRow() {
  const pool = S.groups.filter(groupOfType(S.reviewType)).filter(toCheck);
  const done = pool.filter((g) => g.reviewed).length, left = pool.length - done;
  const chip = (key, label) => h('button', {
    class: `chip${S.reviewShow === key ? ' on' : ''}`, onclick: () => { S.reviewShow = key; render(); },
  }, label);
  return h('div', { class: 'chip-row', id: 'review-row' },
    h('span', { class: 'chip-label' }, 'Reviewed by you'),
    chip('all', 'All'), chip('todo', `Not reviewed (${left})`), chip('done', `Reviewed (${done})`),
    h('b', { class: 'review-count' }, `${done} of ${plural(pool.length, 'group')} reviewed`),
    left ? h('button', { class: 'btn small', title: 'Go to the first group you have not reviewed',
      onclick: () => { const g = nextTodo(null); if (g) gotoGroup(g); else toast('Nothing left to review in what is shown.'); } }, 'Next not reviewed') : null,
    left ? h('button', { class: 'btn small', title: 'Tick every group shown as reviewed, without going through them',
      onclick: markAllGroups }, 'Mark all as reviewed') : null);
}

// Brings a group's box into being if the list has not got that far yet (set by viewDuplicates).
let reachGroup = () => {};
function gotoGroup(g) {
  reachGroup(g);
  const el = groupEls.get(g.id);
  if (!el || !el.isConnected) return;
  restoreToken += 1;
  el.scrollIntoView({ block: 'start' });
}

/** The first group not reviewed after `g` in the list it is shown in, else the first of all. */
function nextTodo(g, list) {
  list = list || shownGroups();
  const from = g ? list.indexOf(g) + 1 : 0;
  return list.slice(from).find(notDone) || list.find((x) => x !== g && notDone(x)) || null;
}

/** Tick a group as reviewed (or take the tick off); `advance` goes on to the next one to do. */
async function markGroup(g, on, advance) {
  const ids = g.members.filter((m) => !m.moved).map((m) => m.file_id);
  try {
    const r = await api('/api/seen', { root: S.root, file_ids: ids, what: `pick:${g.category}`, on });
    if (S.summary) S.summary.review = r.review;
  } catch (e) { toast(e.message); return; }
  g.reviewed = on;
  S.at.group = ids[0] || null;
  const old = groupEls.get(g.id);
  const list = old ? old._groups : null;
  if (old) old.replaceWith(groupEl(g, old._groups));
  const row = $('review-row');
  if (row) row.replaceWith(reviewRow());
  const viewing = !$('viewer').hidden && V.mode === 'groups';
  const to = advance ? nextTodo(g, viewing ? V.groups : list) : null;
  if (advance && !to) toast('That was the last one: every group shown is reviewed.');
  if (viewing) {
    if (to) { V.gi = V.groups.indexOf(to); V.mi = 0; }
    renderViewer();
  } else if (to) gotoGroup(to);
  notePlace();
}

async function markAllGroups() {
  const todo = S.groups.filter(groupOfType(S.reviewType)).filter(inFilter).filter(notDone);
  if (!todo.length) return;
  if (!await ask({
    title: `Mark ${plural(todo.length, 'group')} as reviewed?`,
    body: 'For when you trust the scan and do not want to check each group. The picks stay as they are; ' +
      'the tick can be taken off any group again.',
    ok: 'Mark as reviewed',
  })) return;
  try {
    for (const cat of new Set(todo.map((g) => g.category))) {
      const ids = todo.filter((g) => g.category === cat).flatMap((g) => g.members.filter((m) => !m.moved).map((m) => m.file_id));
      const r = await api('/api/seen', { root: S.root, file_ids: ids, what: `pick:${cat}`, on: true });
      if (S.summary) S.summary.review = r.review;
    }
    for (const g of todo) g.reviewed = true;
  } catch (e) { toast(e.message); }
  render();
}

function viewDuplicates(view) {
  if (!S.groups) { view.replaceChildren(h('p', { class: 'muted' }, 'Loading…')); loadGroups(); return; }
  const chip = (key, label, n) => h('button', {
    class: `chip${S.filter === key ? ' on' : ''}${FAMILY[key] ? ` dot dot-${FAMILY[key]}` : ''}`,
    title: FAMILY[key] ? FAMILY_LABEL[FAMILY[key]][1] : '',
    onclick: () => { S.filter = key; render(); },
  }, n ? `${label} (${n})` : label);
  // Two rows, because they are two different things. The first is what is still
  // in the folder and can be decided: "All" is all of that, and the chips after
  // it are parts of it. The second is what has already been moved out, one list
  // per folder; none of it is counted in "All".
  // Each count says what it counts: groups for the kinds the scan found, photos
  // for what was picked by hand, files for what has been moved.
  const asideAll = S.aside || [];
  const everything = [...S.groups.flatMap((g) => g.members), ...asideAll];
  const mixed = everything.some(isVideo) && everything.some((x) => !isVideo(x));
  if (!mixed) S.reviewType = 'all';   // nothing to choose between
  const pool = S.groups.filter(groupOfType(S.reviewType));
  // A kind that has no group left (a place kept from last time, say) shows everything.
  if (KIND_LABEL[S.filter] && !pool.some((g) => g.category === S.filter)) S.filter = 'all';
  const here = h('div', { class: 'chip-row' }, h('span', { class: 'chip-label' }, 'In the folder, to review'),
    // With nothing left, "All (0 groups)" beside the moved counts reads as a fault.
    pool.length ? chip('all', 'All', plural(pool.length, 'group')) : chip('all', 'Nothing left to review', ''));
  for (const [key, label] of Object.entries(KIND_LABEL)) {
    const of = pool.filter((g) => g.category === key);
    if (!of.length) continue;
    here.append(key === 'manual'
      ? chip(key, label, plural(of.reduce((n, g) => n + g.members.filter((m) => !m.moved).length, 0), 'photo'))
      : chip(key, label, plural(of.length, 'group')));
  }
  const mine = pool.reduce((n, g) => n + g.members.filter(byHand).length, 0);
  if (mine) here.append(chip('hand', 'Changed by me', plural(mine, 'file')));

  const gone = h('div', { class: 'chip-row' }, h('span', { class: 'chip-label' }, 'Already moved out'));
  const moved = [['aside', 'dupes', 'By the scan, in _dupes'], ['rejected', 'rejected', 'By you, in _rejected']]
    .map(([key, folder, label]) => ({
      key, folder, label, files: asideAll.filter((f) => f.folder === folder).filter(ofType(S.reviewType)),
    }));
  for (const m of moved) {
    if (m.files.length) gone.append(chip(m.key, m.label, plural(m.files.length, 'file')));
    else if (S.filter === m.key) S.filter = 'all';
  }
  // The second filter. Its counts are for what the rows above currently show.
  const current = moved.find((m) => m.key === S.filter);
  const countOf = (type) => (current
    ? asideAll.filter((f) => f.folder === current.folder).filter(ofType(type)).length
    : S.groups.filter(groupOfType(type)).filter((g) => S.filter === 'all' ? true
      : S.filter === 'hand' ? g.members.some(byHand) : g.category === S.filter).length);
  const types = mixed ? h('div', { class: 'chip-row' }, h('span', { class: 'chip-label' }, 'Of those'),
    TYPES.map(([key, label]) => h('button', {
      class: `chip${S.reviewType === key ? ' on' : ''}`, onclick: () => { S.reviewType = key; render(); },
    }, `${label} (${countOf(key)})`))) : null;
  const note = h('div', { class: 'toolbar' });
  const open = moved.find((m) => m.key === S.filter);
  const bar = h('div', { class: 'chip-rows' }, here, gone.children.length > 1 ? gone : null, types,
    !open && pool.some(toCheck) ? reviewRow() : null, note);
  if (S.filter === 'all') here.children[1].classList.add('on');   // in case the filter was just reset
  if (open) { viewAside(view, bar, note, open.files, open.folder); return; }
  // How loosely shots of the same scene are grouped: a choice for this folder.
  const sceneLevel = S.summary.scene || 'careful';
  // Either choice works the groups out again, which is a job: faces may need reading.
  const sceneChoice = (key, now, title, options) => h('select', {
    title,
    onchange: (e) => {
      if (busy()) { toast('Wait for the current job to finish, or stop it.'); e.target.value = now; return; }
      if (S.filter === 'scene') S.filter = 'all';
      startJob('scenes', { [key]: e.target.value });
    },
  }, options.map(([v, label]) => h('option', { value: v, selected: v === now }, label)));
  const scene = sceneChoice('scene', sceneLevel,
    'Groups shots of the same subject taken moments apart, such as repeated poses.',
    [['off', 'Same-scene groups: off'], ['careful', 'Same-scene groups: careful'], ['wide', 'Same-scene groups: wide']]);
  const scenePick = sceneLevel === 'off' ? null : sceneChoice('scene_pick', S.summary.scene_pick || 'all',
    'What the scan does with a same-scene group. The best shot is the one with the most eyes open, then the sharpest.',
    [['all', 'In each: keep all, suggest the best'], ['best', 'In each: keep only the best']]);
  note.append(scene, scenePick, h('span', { class: 'muted small-text' },
    'Click a photo to view it large. Green is kept, red is set aside. Use the buttons to change a pick, and "Looks right" when a group is as you want it.'));

  const list = h('div', {});
  view.replaceChildren(bar, list);
  groupEls.clear();
  reachGroup = () => {};
  const groups = shownGroups();
  if (!groups.length) { S.groupFocus = null; list.append(h('p', { class: 'muted' }, S.aside && S.aside.length && !S.groups.length
    ? 'Every pick in this folder has been dealt with. What was moved out is listed in the row above.'
    : S.reviewShow === 'todo' && S.groups.some(toCheck) ? 'Every group here has been reviewed.'
    : 'Nothing to review here.')); return; }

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
  reachGroup = (g) => {
    const at = groups.indexOf(g);
    while (at >= 0 && next <= at && next < groups.length) more();
  };
  // Coming back to the review: the group it was left at, or the first one still to do after it.
  if (S.groupFocus) {
    const f = S.groupFocus;
    S.groupFocus = null;
    const from = f === 'next' ? 0 : Math.max(0, groups.findIndex((g) => g.members.some((m) => m.file_id === f)));
    const target = groups.slice(from).find(notDone) || groups.find(notDone) || (from ? groups[from] : null);
    if (target && target !== groups[0]) { S.restoreTo = null; gotoGroup(target); }
  }
}

// The files already moved to _dupes or to _rejected. They are no longer in the
// groups above, so this is where they can be looked at and put back one by one.
function viewAside(view, bar, note, files, folder) {
  const total = files.reduce((n, f) => n + f.size, 0);
  note.append(
    h('span', { class: 'muted small-text grow' },
      `${plural(files.length, 'file')} (${bytes(total)}) ${folder === 'rejected' ? 'set aside by you' : 'set aside by the scan'}. Click one to see it large. ` +
      'Putting one back returns it to where it was and marks it as kept.'),
    h('button', { class: 'btn small', onclick: () => window.host.openFolder(S.summary.usage[folder].path) }, `Open _${folder} folder`));
  const putBack = async (list, title) => {
    if (busy()) { toast('Wait for the current job to finish, or stop it.'); return; }
    if (await ask({
      title,
      body: 'The folder is scanned again afterwards so the photo is back in the index, and it is marked as kept so it is not set aside again.',
      ok: 'Put back',
    })) startJob('restore', { move_ids: list.map((f) => f.id) });
  };
  const grid = h('div', { class: 'grid' }, files.map((f) => {
    const pic = h('img', { loading: 'lazy', alt: '', src: imgUrl('aside', f.id) });
    const open = () => {
      ask({
        title: f.from, ok: f.blocked ? 'Close' : 'Put back', info: f.blocked,
        wide: true,
        body: h('div', {},
          f.kind === 'video'
            ? h('video', { class: 'aside-large', controls: true, src: asideFileUrl(f.id) })
            : h('img', { class: 'aside-large', alt: '', src: imgUrl('aside-view', f.id) }),
          f.why ? h('div', { class: 'why' }, h('div', { class: 'why-head' }, 'Why it was set aside'), h('div', { class: 'why-text' }, f.why)) : null,
          infoSection({ move: f.id })),
      }).then((yes) => { if (yes && !f.blocked) putBack([f], `Put ${f.name} back?`); });
    };
    return h('div', { class: 'shot aside', onclick: open, title: f.why || '' },
      pic,
      playMark(f.kind === 'video'),
      h('div', { class: 'name', title: f.from }, f.from),
      h('div', { class: 'muted' }, bytes(f.size)),
      h('button', {
        class: 'btn small', disabled: f.blocked,
        title: f.blocked ? 'Another file now has its old name and place' : 'Move it back to where it was',
        onclick: (e) => { e.stopPropagation(); putBack([f], `Put ${f.name} back?`); },
      }, 'Put back'));
  }));
  view.replaceChildren(bar, grid);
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
  // In a same-scene group nothing may be set aside yet: offer the suggestion.
  const others = g.category === 'scene' && g.members.some((m) => m.best)
    ? canChange.filter((m) => !m.best && m.role !== 'move') : [];
  const el = h('section', { class: `group edge-${FAMILY[g.category] || 'none'}${kept ? '' : ' nokeep'}${toCheck(g) && g.reviewed ? ' reviewed' : ''}` },
    h('div', { class: 'group-head' },
      familyMark(g.category),
      // the mark already says "Same scene"; the other kinds have a name of their own within their family
      h('h3', {}, `${g.category === 'scene' ? '' : `${KIND_LABEL[g.category] || g.category} · `}${plural(g.members.length, 'file')} · ${aside} set aside`),
      h('span', { class: 'reason grow' }, kept ? (g.reason || '') : 'Nothing is kept from this group.'),
      others.length ? h('button', {
        class: 'btn small', title: 'Set aside every shot of this scene except the suggested best',
        onclick: () => setRole(g, others, 'move'),
      }, 'Keep only the best') : null,
      aside && canChange.length ? h('button', {
        class: 'btn small', title: 'These are not duplicates: keep every file',
        onclick: () => setRole(g, canChange.filter((m) => m.role === 'move'), 'keeper'),
      }, 'Keep all') : null,
      g.members.some((m) => m.by_hand) ? h('button', {
        class: 'btn small', title: 'Forget my changes in this group and pick automatically again',
        onclick: () => startJob('repick', { file_ids: g.members.map((m) => m.file_id) }),
      }, 'Back to automatic') : null,
      !toCheck(g) || !canChange.length ? null : g.reviewed
        ? h('span', { class: 'reviewed-mark' }, '\u2713 Reviewed',
          h('button', { class: 'link-btn', title: 'Take the tick off: this group is to be looked at again', onclick: () => markGroup(g, false) }, 'Not reviewed'))
        : h('button', {
          class: 'btn small ok', title: 'The picks in this group are as you want them: tick it as reviewed and go to the next one',
          onclick: () => markGroup(g, true, true),
        }, 'Looks right')),
    h('div', { class: 'photos' }, g.members.map((m) => photoEl(g, m, groups))));
  groupEls.set(g.id, el);
  el._groups = groups;
  return el;
}

function photoEl(g, m, groups) {
  const dims = m.width && m.height ? `${m.width}×${m.height} · ` : '';
  const pic = h('div', { class: 'pic', onclick: () => openViewer(groups, g, m) },
    h('img', { loading: 'lazy', src: imgUrl('thumb', m.file_id), alt: '' }), playMark(m.file_kind === 'video'));
  pic.firstChild.addEventListener('error', () => { pic.replaceChildren(h('div', { class: 'muted' }, 'no preview')); });
  return h('div', { class: `photo ${m.role}`, title: m.why || '' },
    pic,
    h('div', { class: 'row' },
      h('span', { class: `tag ${m.role}` }, m.moved ? 'Moved aside' : ROLE_LABEL[m.role] || m.role),
      m.by_hand ? h('span', { class: 'tag hand', title: 'You chose this' }, 'by you') : null,
      m.best ? h('span', { class: 'tag best', title: 'Suggested as the best shot of this scene: most eyes open, then sharpest' }, 'best') : null,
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
  // A pick changed by hand: the group has been looked at.
  if (notDone(g)) markGroup(g, true);
  else { S.at.group = g.members[0].file_id; notePlace(); }
  api(`/api/summary?${query({ root: S.root })}`).then((s) => { S.summary = s; }).catch(() => {});
  loadLibrary().catch(() => {});   // the folder list shows how many files are set aside
}

// ---------------------------------------------------------------- viewer
// One large photo at a time over the whole window. Two ways in: the Review
// tab's groups (left and right go through a group and on to the next, up and
// down jump a group), and All photos (left and right go through the photos in
// the order the grid shows them).
const V = { mode: 'groups', groups: [], gi: 0, mi: 0, list: [], li: 0, changed: false, tidy: () => {} };

function openViewer(groups, g, m) {
  V.mode = 'groups';
  V.groups = groups;
  V.gi = groups.indexOf(g);
  V.mi = g.members.indexOf(m);
  $('viewer').hidden = false;
  renderViewer();
}

/** All photos: browse `list` (as the grid shows it) from photo `i`. */
function openBrowser(list, i, tidy) {
  V.mode = 'list';
  V.list = list;
  V.li = i;
  V.changed = false;
  V.tidy = tidy || (() => {});
  $('viewer').hidden = false;
  renderViewer();
}

function closeViewer() {
  $('viewer').hidden = true;
  $('viewer-video').pause();
  $('viewer-video').removeAttribute('src');
  if (V.mode === 'list') {
    const p = V.list[V.li];
    if (V.changed) {
      // What was kept or set aside here shows on every tab.
      S.groups = S.photos = null;
      loadLibrary().catch(() => {});
    }
    V.tidy(p && p.file_id, V.changed);
    return;
  }
  if (V.groups[V.gi]) reachGroup(V.groups[V.gi]);
  const el = groupEls.get((V.groups[V.gi] || {}).id);
  if (el && el.isConnected) el.scrollIntoView({ block: 'center' });
}

// The large picture of a file of All photos, and its small one.
const largeOf = (p) => (isAside(p) ? imgUrl('aside-view', p.move_id) : imgUrl('view', p.file_id));
const smallOf = (p) => (isAside(p) ? imgUrl('aside', p.move_id) : imgUrl('thumb', p.file_id));

// The neighbours' large pictures are fetched while this one is looked at,
// so the next step shows at once. A few are kept, the rest let go.
const preloaded = new Map();
function preload(urls) {
  for (const u of urls) {
    if (!u || preloaded.has(u)) continue;
    const im = new Image();
    im.decoding = 'async';
    im.src = u;
    preloaded.set(u, im);
  }
  while (preloaded.size > 12) preloaded.delete(preloaded.keys().next().value);
}

/** Show a picture or a video on the stage. A picture replaces the one shown
 * only once it has arrived, so stepping never flashes an empty screen. */
let stageToken = 0;
function showOnStage(kind, src, poster) {
  const img = $('viewer-img'), vid = $('viewer-video');
  const token = ++stageToken;
  $('viewer-stage').classList.remove('zoom');
  vid.pause();
  if (kind === 'video') {
    img.hidden = true; vid.hidden = false;
    vid.poster = poster || '';
    vid.src = src;
    return;
  }
  vid.hidden = true; vid.removeAttribute('src');
  if (img.hidden) img.removeAttribute('src');   // coming from a video: nothing old to keep up
  const probe = new Image();
  probe.onload = probe.onerror = () => {
    if (token !== stageToken) return;   // stepped on meanwhile
    img.src = src;
    img.hidden = false;
  };
  probe.src = src;
}

function renderViewer() {
  if (V.mode === 'list') { renderBrowser(); return; }
  $('viewer-edit').hidden = true;
  $('viewer-prev').disabled = $('viewer-next').disabled = false;
  const g = V.groups[V.gi];
  if (!g) { closeViewer(); return; }
  V.mi = Math.max(0, Math.min(V.mi, g.members.length - 1));
  const m = g.members[V.mi];
  showOnStage(m.file_kind === 'video' ? 'video' : 'photo',
    m.file_kind === 'video' ? fileUrl(m.file_id) : imgUrl('view', m.file_id), imgUrl('thumb', m.file_id));
  // The photos either side, across into the next and previous group too.
  const at = (gi, mi) => {
    const x = V.groups[gi] && V.groups[gi].members[mi];
    return x && x.file_kind !== 'video' ? imgUrl('view', x.file_id) : null;
  };
  const nextG = (V.gi + 1) % V.groups.length, prevG = (V.gi - 1 + V.groups.length) % V.groups.length;
  preload([
    V.mi + 1 < g.members.length ? at(V.gi, V.mi + 1) : at(nextG, 0),
    V.mi > 0 ? at(V.gi, V.mi - 1) : at(prevG, V.groups[prevG].members.length - 1),
  ]);
  const dims = m.width && m.height ? ` · ${m.width}×${m.height}` : '';
  $('viewer-cap').replaceChildren(
    familyMark(g.category), ' ',
    h('b', {}, `Group ${V.gi + 1} of ${V.groups.length}`), ` · ${V.mi + 1} of ${g.members.length} · `,
    h('span', { class: `tag ${m.role}` }, m.moved ? 'Moved aside' : ROLE_LABEL[m.role] || m.role),
    ` ${m.rel_path}${dims} · ${bytes(m.size)} `, eyesText(m) || '');
  $('viewer-keep').disabled = $('viewer-move').disabled = !!m.moved;
  $('viewer-ok').hidden = !toCheck(g);
  $('viewer-ok').textContent = g.reviewed ? '\u2713 Reviewed' : 'Looks right (Enter)';
  $('viewer-ok').title = g.reviewed ? 'This group is ticked as reviewed. Enter goes to the next one still to do.'
    : 'The picks in this group are as you want them: tick it as reviewed and go to the next one';
  $('viewer-ok').classList.toggle('on', !!g.reviewed);
  $('viewer-why-btn').classList.toggle('on', S.whyOpen);
  $('viewer-why').hidden = !S.whyOpen || !!m.moved;
  if (S.whyOpen && !m.moved) {
    $('viewer-why').replaceChildren(h('div', { class: 'why-head' }, 'Why'),
      whyBox(m.file_id, { role: (role) => viewerRole(role), leave: closeViewer }));
  }
  $('viewer-info-btn').classList.toggle('on', S.info);
  $('viewer-info').hidden = !S.info;
  if (S.info) fillInfo($('viewer-info'), { id: m.file_id });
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

const WHERE_STRIP = { kept: 'keeper', marked: 'move', dupes: 'aside', rejected: 'aside' };

function renderBrowser() {
  $('viewer-ok').hidden = true;
  const list = V.list;
  if (!list.length) { closeViewer(); return; }
  V.li = Math.max(0, Math.min(V.li, list.length - 1));
  const p = list[V.li];
  const aside = isAside(p), video = p.kind === 'video';
  showOnStage(video ? 'video' : 'photo',
    video ? (aside ? asideFileUrl(p.move_id) : fileUrl(p.file_id)) : largeOf(p), smallOf(p));
  preload([1, -1, 2].map((d) => list[V.li + d]).filter((x) => x && x.kind !== 'video').map(largeOf));
  $('viewer-prev').disabled = V.li === 0;
  $('viewer-next').disabled = V.li === list.length - 1;

  const facts = [p.camera, p.iso ? `ISO ${p.iso}` : null, bytes(p.size),
    p.copy === 'corrected' ? 'copy colour-corrected' : p.copy === 'as_shot' ? 'copy left as shot' : null, p.look]
    .filter(Boolean).join(' · ');
  const [cls, label] = WHERE_TAG[p.where];
  $('viewer-cap').replaceChildren(
    h('b', {}, `${V.li + 1} of ${list.length}`), ' · ',
    h('span', { class: `tag ${cls}` }, label), ` ${p.rel_path} · ${facts}`);

  $('viewer-keep').disabled = $('viewer-move').disabled = aside;
  $('viewer-keep').classList.toggle('on', p.where === 'kept');
  $('viewer-move').classList.toggle('on', p.where === 'marked');
  $('viewer-edit').hidden = false;
  $('viewer-edit').disabled = aside || video;

  $('viewer-why-btn').classList.toggle('on', S.whyOpen);
  $('viewer-why').hidden = !S.whyOpen;
  if (S.whyOpen) {
    $('viewer-why').replaceChildren(...(aside
      ? [h('div', { class: 'why-head' }, 'Why it was set aside'), h('div', { class: 'why-text' }, p.why || 'Nothing recorded.')]
      : [h('div', { class: 'why-head' }, 'Why'), whyBox(p.file_id, { role: (role) => viewerRole(role), leave: closeViewer })]));
  }
  $('viewer-info-btn').classList.toggle('on', S.info);
  $('viewer-info').hidden = !S.info;
  if (S.info) fillInfo($('viewer-info'), aside ? { move: p.move_id } : { id: p.file_id });

  // The strip: the photos around this one, in the grid's order.
  const from = Math.max(0, V.li - 25), to = Math.min(list.length, V.li + 26);
  $('viewer-strip').replaceChildren(...list.slice(from, to).map((x, k) => h('img', {
    src: smallOf(x), title: x.rel_path,
    class: `${WHERE_STRIP[x.where] || ''}${from + k === V.li ? ' sel' : ''}`,
    onclick: () => { V.li = from + k; renderViewer(); },
  })));
  const sel = $('viewer-strip').children[V.li - from];
  if (sel) sel.scrollIntoView({ block: 'nearest', inline: 'center' });
}

function toggleViewerWhy() {
  S.whyOpen = !S.whyOpen;
  renderViewer();
}

function toggleViewerInfo() {
  S.info = !S.info;
  renderViewer();
}

function viewerStep(n) {
  if (V.mode === 'list') {
    const i = Math.max(0, Math.min(V.li + n, V.list.length - 1));
    if (i !== V.li) { V.li = i; renderViewer(); }
    return;
  }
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
  if (V.mode === 'list') return;   // one list: up and down have nowhere else to go
  V.gi = (V.gi + n + V.groups.length) % V.groups.length;
  V.mi = 0;
  renderViewer();
}
function viewerEnd(last) {
  if (V.mode === 'list') V.li = last ? V.list.length - 1 : 0;
  else { V.gi = last ? V.groups.length - 1 : 0; V.mi = 0; }
  renderViewer();
}
async function viewerRole(role) {
  if (V.mode === 'list') {
    const p = V.list[V.li];
    if (!p || isAside(p) || (p.where === 'marked') === (role === 'move')) return;
    if (busy()) { toast('Wait for the current job to finish, or stop it.'); return; }
    try { await api('/api/role', { root: S.root, file_ids: [p.file_id], role }); } catch (e) { toast(e.message); return; }
    p.where = role === 'move' ? 'marked' : 'kept';
    p.by_hand = true;
    V.changed = true;
    if (!$('viewer').hidden && V.list[V.li] === p) renderViewer();
    return;
  }
  const g = V.groups[V.gi], m = g.members[V.mi];
  if (!m.moved && (m.role === 'move') !== (role === 'move')) setRole(g, [m], role);
}
/** Enter in the Review viewer: this group is right, on to the next one still to do. */
function viewerOk() {
  if (V.mode !== 'groups') return;
  const g = V.groups[V.gi];
  if (!g || !toCheck(g)) return;
  if (!g.reviewed) { markGroup(g, true, true); return; }
  const to = nextTodo(g, V.groups);
  if (to) { V.gi = V.groups.indexOf(to); V.mi = 0; renderViewer(); } else toast('Every group shown is reviewed.');
}
function viewerEdit() {
  if (V.mode !== 'list') return;
  const p = V.list[V.li];
  if (!p || isAside(p) || p.kind === 'video') return;
  closeViewer();
  openInEditor(p.file_id);
}

// ---------------------------------------------------------------- edit
// (The tab is still called 'colour' in the code: it began as colour only.)
const SLIDERS = [
  ['amount', 'White balance correction', 0.05, (v) => `${Math.round(v * 100)}%`],
  ['temp', 'Warmth (cooler ↔ warmer)', 0.02, (v) => signed(v * 100)],
  ['tint', 'Tint (green ↔ magenta)', 0.02, (v) => signed(v * 100)],
  ['exposure', 'Exposure', 0.05, (v) => `${v > 0 ? '+' : ''}${v.toFixed(2)} EV`],
  ['contrast', 'Contrast', 0.02, (v) => signed(v * 100)],
  ['highlights', 'Highlights (bright areas)', 0.02, (v) => signed(v * 100)],
  ['shadows', 'Shadows (dark areas)', 0.02, (v) => signed(v * 100)],
  ['faces', 'Faces (brighten people only)', 0.02, (v) => signed(v * 100)],
  ['saturation', 'Saturation', 0.02, (v) => signed(v * 100)],
  ['angle', 'Level (straighten a tilt)', 0.1, (v) => `${v > 0 ? '+' : ''}${v.toFixed(1)}°`],
];
const signed = (v) => `${v > 0 ? '+' : ''}${Math.round(v)}`;
const adjKey = (adj) => JSON.stringify(adj || {});
// What the grid says of an adjusted photo: by auto adjust, by a look (its name), by both, or by hand.
const adjTag = (p) => {
  const look = p.look && (p.look.length > 18 ? `${p.look.slice(0, 17)}…` : p.look);
  return p.auto ? (look ? `auto + ${look}` : 'auto') : look || 'adjusted';
};

// ---------------------------------------------------------------- looks and sync
// A look is a named set of slider values, kept with the folder it was made in
// (and taken to another by export and import). It carries only the settings ticked when it was saved; applying it
// sets those and leaves a photo's other settings alone. Sync is the same
// without a name: the ticked settings of one photo copied to others.
const LOOK_LABEL = { amount: 'White balance correction', temp: 'Warmth', tint: 'Tint', exposure: 'Exposure',
  contrast: 'Contrast', highlights: 'Highlights', shadows: 'Shadows', faces: 'Faces', saturation: 'Saturation' };
const lookValue = (key, v) => SLIDERS.find(([k]) => k === key)[3](v);
const lookWords = (values) => Object.keys(LOOK_LABEL).filter((k) => k in values)
  .map((k) => `${LOOK_LABEL[k]} ${lookValue(k, values[k])}`).join(', ');

async function loadLooks(fileId) {
  const d = await api(`/api/looks?${query(fileId ? { root: S.root, id: fileId } : { root: S.root })}`);
  S.looks = d.looks;
  return d;
}

/** One of several, as a list of radio buttons: [[value, label, sub, extra]]. `pick.value` holds the choice. */
function radioList(name, options, pick) {
  return h('div', { class: 'radio-list' }, options.map(([value, label, sub, extra]) => h('label', { class: 'radio-row' },
    h('input', { type: 'radio', name, checked: pick.value === value, onchange: () => { pick.value = value; } }),
    h('span', { class: 'grow' }, h('span', { class: 'radio-main' }, label), sub ? h('span', { class: 'radio-sub' }, sub) : null),
    extra || null)));
}

/** The photos a look or a sync can go to from here: [[key, label, body for the request]]. */
function lookTargets(source) {
  const kept = new Set((S.photos || []).map((p) => p.file_id));
  const not = (ids) => ids.filter((id) => id !== (source && source.file_id));
  const out = [];
  if (source) {
    const mates = not(S.photos.filter((x) => x.scene === source.scene).map((x) => x.file_id));
    if (mates.length) out.push(['scene', `The other ${plural(mates.length, 'photo')} of this scene`, { file_ids: mates }]);
  }
  const ticked = not([...S.allSel].filter((id) => kept.has(id)));
  if (ticked.length) out.push(['ticked', `The ${plural(ticked.length, 'photo')} ticked on All photos`, { file_ids: ticked }]);
  if (S.editIds) {
    const shown = not(S.editIds.ids.filter((id) => kept.has(id)));
    if (shown.length) out.push(['shown', `The ${plural(shown.length, 'photo')} the Edit tab is showing only`, { file_ids: shown }]);
  }
  const all = not([...kept]);
  if (all.length) out.push(['all', source ? `Every other kept photo (${all.length})` : `Every kept photo (${all.length})`, { file_ids: all }]);
  return out;
}

/** Send a look or a sync to the engine, then show what the photos now have. */
async function sendLook(body, what) {
  if (busy()) { toast('Wait for the current job to finish, or stop it.'); return false; }
  try {
    const r = await api('/api/looks/apply', { root: S.root, ...body });
    toast(r.changed
      ? `${what} applied to ${plural(r.changed, 'photo')}${r.same ? `; ${r.same} had it already` : ''}. ` +
        `${r.changed === 1 ? 'Its' : 'Their'} other settings are as they were. "Undo look" on the Edit tab puts ${r.changed === 1 ? 'it' : 'them'} back.`
      : r.same ? `Nothing changed: ${r.same === 1 ? 'the photo has' : `all ${r.same} photos have`} these settings already.`
        : 'None of those photos is a kept photo that gets a corrected copy.');
  } catch (e) { toast(e.message); return false; }
  S.all = null;
  S.stamp = Date.now();
  await loadPhotos();
  refresh();
  return true;
}

/** Write this folder's looks to a file. `file` is asked for when not given. True when written. */
async function exportLooks(file) {
  const folder = S.root.split(/[\\/]/).filter(Boolean).pop() || 'Photo Focus';
  file = file || await window.host.pickFile({ save: true, title: 'Export this folder\'s looks', kind: 'Photo Focus looks', name: `${folder} looks.json` });
  if (!file) return false;
  try {
    const r = await api('/api/looks/export', { root: S.root, path: file });
    toast(`${plural(r.n, 'look')} written to ${r.path}. In another folder: "Apply a look", then "Import looks".`);
    return true;
  } catch (e) { toast(e.message); return false; }
}

/** Add the looks of an exported file to this folder's. True when some came in. */
async function importLooks(file) {
  file = file || await window.host.pickFile({ title: 'Import looks from a file', kind: 'Photo Focus looks' });
  if (!file) return false;
  try {
    const r = await api('/api/looks/import', { root: S.root, path: file });
    S.looks = r.looks;
    toast(`${plural(r.added + r.replaced, 'look')} imported` +
      (r.replaced ? ` (${r.replaced} replaced ${r.replaced === 1 ? 'one' : 'ones'} of the same name)` : '') + `: ${r.names.join(', ')}.`);
    return true;
  } catch (e) { toast(e.message); return false; }
}

/** Choose a look and the photos it goes to. `ids`, when given, are the photos (no choice of target). */
async function chooseLook(ids) {
  try { await loadLooks(); } catch (e) { toast(e.message); return; }
  if (!S.looks.length) {
    let came = false;
    await ask({ title: 'No looks in this folder yet', info: true, ok: 'OK',
      body: h('div', {},
        h('p', {}, 'A look is a set of adjustments with a name, such as "Warm evening", that you can give to many photos at once.'),
        h('p', {}, 'To make one: open a photo in Edit, set the sliders as you like them, and press "Save as look".'),
        h('p', {}, 'Looks are kept with the folder they were made in. To bring some from another folder, export them there and import the file here.'),
        h('div', { class: 'look-buttons' }, h('button', { class: 'btn', title: 'Read looks from a file exported in another folder',
          onclick: async () => { came = await importLooks(); if (came) closeModal(); } }, 'Import looks…'))) });
    if (came) { render(); await chooseLook(ids); }
    return;
  }
  if (!S.photos) await loadPhotos();
  const targets = ids ? [] : lookTargets(null);
  if (!ids && !targets.length) { toast('No kept photos to apply a look to.'); return; }
  const look = { value: S.looks[0].id }, target = { value: targets.length ? targets[0][0] : null };
  const list = h('div', {});
  const fill = () => list.replaceChildren(radioList('look', S.looks.map((l) => [l.id, l.name, lookWords(l.values),
    h('button', { class: 'btn small', title: 'Remove this look from the folder. Photos that have it keep their settings.',
      onclick: async (e) => {
        e.preventDefault();
        try { S.looks = (await api('/api/looks/remove', { root: S.root, id: l.id })).looks; } catch (err) { toast(err.message); return; }
        if (!S.looks.length) { closeModal(); return; }
        if (!S.looks.some((x) => x.id === look.value)) look.value = S.looks[0].id;
        fill();
      } }, 'Remove')]), look));
  fill();
  const n = ids ? ids.length : 0;
  const ok = await ask({
    title: ids ? `Apply a look to ${plural(n, 'ticked photo')}` : 'Apply a look',
    body: h('div', {},
      list,
      h('div', { class: 'look-buttons' },
        h('button', { class: 'btn small', title: 'Write this folder\'s looks to a file, to use them in another folder',
          onclick: (e) => { e.preventDefault(); exportLooks(); } }, 'Export looks…'),
        h('button', { class: 'btn small', title: 'Add the looks of a file exported in another folder',
          onclick: async (e) => { e.preventDefault(); if (await importLooks()) fill(); } }, 'Import looks…')),
      targets.length ? h('p', { class: 'form-head' }, 'To') : null,
      targets.length ? radioList('look-target', targets.map(([key, label]) => [key, label]), target) : null,
      h('p', { class: 'import-line small-text' }, 'A look sets only the settings listed under its name. Everything else about each photo stays: ' +
        'the exposure auto adjust gave it, its leveling, its rotation and crop. Nothing is written until you press "Write corrected copies".')),
    ok: 'Apply',
  });
  const chosen = S.looks.find((l) => l.id === look.value);
  render();   // the editor's list, after a look was removed or imported
  if (!ok || !chosen) return;
  const body = ids ? { file_ids: ids } : targets.find(([key]) => key === target.value)[2];
  if (await sendLook({ look: chosen.id, ...body }, `"${chosen.name}"`) && ids) { S.allSel.clear(); render(); }
}

/** Ticks for the settings a look or a sync carries, from one photo's adjustment. */
function settingTicks(adj, defaults, mine) {
  const keys = Object.keys(LOOK_LABEL);
  const changed = keys.filter((k) => Math.abs(adj[k] - defaults[k]) > 1e-6);
  const on = new Set(mine.length ? mine : changed);
  const box = h('div', { class: 'tick-list' }, keys.map((k) => h('label', { class: 'radio-row' },
    h('input', { type: 'checkbox', checked: on.has(k), onchange: (e) => { if (e.target.checked) on.add(k); else on.delete(k); } }),
    h('span', { class: 'grow radio-main' }, LOOK_LABEL[k]),
    h('span', { class: `radio-sub${changed.includes(k) ? ' set' : ''}` }, lookValue(k, adj[k])))));
  return { box, keys: () => keys.filter((k) => on.has(k)) };
}

async function saveLook(p, adj, defaults) {
  let d;
  try { d = await loadLooks(p.file_id); } catch (e) { toast(e.message); return; }
  const ticks = settingTicks(adj, defaults, d.mine || []);
  const name = h('input', { type: 'text', class: 'wide-input', maxlength: 60, placeholder: 'For example: Warm evening' });
  const note = h('p', { class: 'import-line small-text' });
  name.addEventListener('input', () => {
    const clash = S.looks.some((l) => l.name.toLowerCase() === name.value.trim().toLowerCase());
    note.textContent = clash ? 'There is a look of this name already: it will be replaced.' : '';
  });
  const ok = await ask({
    title: 'Save as look',
    body: h('div', {},
      h('label', { class: 'form-row' }, h('span', {}, 'Name'), name),
      h('p', { class: 'form-head' }, 'What the look sets'),
      ticks.box,
      h('p', { class: 'import-line small-text' }, 'Ticked to begin with: what is set on this photo other than by auto adjust. A setting left unticked is not part of the look, ' +
        'so each photo keeps its own (the exposure auto adjust chose for it, for instance). Leveling, rotation, mirroring and crop are never part of a look.'),
      note),
    ok: 'Save look',
  });
  if (!ok) return;
  const values = Object.fromEntries(ticks.keys().map((k) => [k, adj[k]]));
  try {
    const r = await api('/api/looks/save', { root: S.root, name: name.value, values });
    S.looks = r.looks;
    toast(`Look "${r.look.name}" saved with this folder: "Apply a look" on the Edit tab, or in the editor. "Export looks" there takes it to another folder.`);
    render();
  } catch (e) { toast(e.message); }
}

async function syncFrom(p, adj, defaults) {
  let d;
  try { d = await loadLooks(p.file_id); } catch (e) { toast(e.message); return; }
  const targets = lookTargets(p);
  if (!targets.length) { toast('There are no other kept photos to copy to.'); return; }
  const ticks = settingTicks(adj, defaults, d.mine || []);
  const target = { value: targets[0][0] };
  const ok = await ask({
    title: 'Copy settings to other photos',
    body: h('div', {},
      h('p', { class: 'form-head' }, 'Copy from this photo'),
      ticks.box,
      h('p', { class: 'form-head' }, 'To'),
      radioList('sync-target', targets.map(([key, label]) => [key, label]), target),
      h('p', { class: 'import-line small-text' }, 'Ticked to begin with: what is set on this photo other than by auto adjust. A setting left unticked is not copied, ' +
        'so each photo keeps its own. Leveling, rotation, mirroring and crop are never copied.')),
    ok: 'Copy',
  });
  if (!ok) return;
  if (!ticks.keys().length) { toast('Nothing was ticked, so nothing was copied.'); return; }
  await sendLook({ source: p.file_id, keys: ticks.keys(), ...targets.find(([key]) => key === target.value)[2] }, 'Settings');
}

async function undoLook() {
  if (busy()) { toast('Wait for the current job to finish, or stop it.'); return; }
  try {
    const r = await api('/api/looks/undo', { root: S.root });
    const next = r.look_undo;
    toast(`${r.label ? `${r.label[0].toUpperCase()}${r.label.slice(1)} undone: ` : ''}${plural(r.restored, 'photo')} put back as ${r.restored === 1 ? 'it was' : 'they were'}` +
      (r.kept ? `; ${r.kept} changed since left alone.` : '.') +
      (next ? ` "Undo look" again undoes ${next.label}.` : ''));
  } catch (e) { toast(e.message); return; }
  S.all = null;
  S.stamp = Date.now();
  await loadPhotos();
  refresh();
}

async function loadPhotos() {
  try {
    const d = await api(`/api/photos?${query({ root: S.root })}`);
    S.photos = d.photos;
    S.photoMeta = { defaults: d.defaults, ranges: d.ranges, autoUndoable: d.auto_undoable || 0, lookUndo: d.look_undo || null, levelUndoable: d.level_undoable || 0 };
  } catch (e) { S.photos = []; toast(e.message); }
  if (S.tab === 'colour') render();
}

function viewColour(view) {
  if (!S.photos) { view.replaceChildren(h('p', { class: 'muted' }, 'Loading…')); loadPhotos(); return; }
  if (S.editing !== null && S.photos[S.editing]) { viewEditor(view); return; }
  const stale = S.photos.filter((p) => p.fixed_stale).length;
  const unwritten = S.photos.filter((p) => !p.fixed).length;
  // Reviewed: looked at in the editor. "Not reviewed" narrows the grid to the rest, as it stands now.
  const seenN = S.photos.filter((p) => p.seen).length;
  if (S.editIds && S.editIds.unseen) S.editIds.ids = S.photos.filter((p) => !p.seen).map((p) => p.file_id);
  const status = !S.photos.length ? 'No kept photos.'
    : `${plural(S.photos.length, 'kept photo')}, ${seenN} reviewed, ` +
      (S.asShot ? 'shown as they came from the camera. ' : 'shown as the corrected copy will look. ') +
      'Click one to adjust it. ' +
      (unwritten ? `${unwritten} not written to _fixed yet. ` : '') +
      (stale ? `${stale} adjusted since ${stale === 1 ? 'it was' : 'they were'} written.` : '');
  const mine = (action) => busy() && S.job.root === S.root && S.job.action === action;
  const undoable = S.photoMeta.autoUndoable;
  const lookUndo = S.photoMeta.lookUndo;
  const autoAll = async () => {
    const byHand = S.photos.filter((p) => p.adj && !p.auto && !p.look_only).length;
    if (await ask({
      title: `Auto adjust ${plural(S.photos.length - byHand, 'photo')}?`,
      body: h('div', {},
        h('p', { class: 'import-line' }, 'Each photo gets the exposure and contrast it needs, bright areas such as windows are brought down, ' +
          'shadows are lifted where faces are in them, people still in shade are brightened by themselves (their faces and bare skin), and it is turned level where it leans. ' +
          'Photos taken together get the same exposure and contrast. White balance is automatic already.'),
        h('p', { class: 'import-line' }, (byHand ? `${plural(byHand, 'photo')} you adjusted yourself ${byHand === 1 ? 'is' : 'are'} left alone. ` : '') +
          'Nothing is written until you press "Write corrected copies", and "Undo auto adjust" puts every photo back as it was.')),
      ok: 'Auto adjust',
    })) startJob('auto');
  };
  const bar = h('div', { class: 'toolbar' },
    h('span', { class: 'muted grow' }, status),
    // The button says what a click does, like "Side by side" / "Single view" in the editor.
    h('button', { class: `btn${S.asShot ? ' on' : ''}`,
      title: S.asShot ? 'Show the photos as the corrected copies will look' : 'Show the photos as they came from the camera, to compare',
      onclick: () => { S.asShot = !S.asShot; render(); } }, S.asShot ? 'Show adjusted' : 'Show as shot'),
    undoable ? h('button', { class: 'btn', disabled: busy(), title: 'Photos you have changed since keep what you set',
      onclick: () => startJob('auto_undo') }, mine('auto_undo') ? 'Undoing…' : `Undo auto adjust (${undoable})`) : null,
    lookUndo ? h('button', { class: 'btn', disabled: busy(),
      title: `Put back the ${plural(lookUndo.n, 'photo')} that still ${lookUndo.n === 1 ? 'has' : 'have'} ${lookUndo.label}, as ${lookUndo.n === 1 ? 'it was' : 'they were'} before. Photos you have changed since keep what you set.` +
        (lookUndo.more ? ` After it, ${plural(lookUndo.more, 'earlier look')} or ${lookUndo.more === 1 ? 'copy' : 'copies'} can be undone the same way.` : ''),
      onclick: undoLook }, `Undo look (${lookUndo.n})`) : null,
    h('button', { class: 'btn', disabled: !S.photos.length || busy(),
      title: 'Give a saved look to every kept photo, or to some of them', onclick: () => chooseLook() }, 'Apply a look…'),
    h('button', { class: 'btn', disabled: !S.photos.length || busy(), onclick: autoAll },
      mine('auto') ? 'Adjusting…' : 'Auto adjust all'),
    h('button', { class: 'btn primary', disabled: !S.photos.length || busy(), onclick: () => startJob('fix') },
      busy() && S.job.root === S.root && S.job.action === 'fix' ? 'Writing copies…' : 'Write corrected copies'));
  const grid = h('div', { class: 'grid' });
  // Ticked photos (the same ticks as on All photos): turn or mirror several at once, or level them.
  const keptIds = new Set(S.photos.map((p) => p.file_id));
  const ticked = () => [...S.allSel].filter((id) => keptIds.has(id));
  const frame = async (how) => {
    const ids = ticked();
    if (!ids.length) return;
    try {
      await api('/api/frame', { root: S.root, file_ids: ids, how });
      for (const p of S.photos) if (S.allSel.has(p.file_id)) p.fixed_stale = !!p.fixed;
      await loadPhotos();
    } catch (e) { toast(e.message); }
  };
  const levelSome = async () => {
    const ids = ticked();
    const shownIds = S.editIds ? S.editIds.ids.filter((id) => keptIds.has(id)) : null;
    const target = ids.length ? ids : shownIds;
    const n = target ? target.length : S.photos.length;
    if (await ask({
      title: `Level ${ids.length ? plural(n, 'ticked photo') : target ? `the ${plural(n, 'photo')} shown` : `all ${plural(n, 'photo')}`}?`,
      body: h('div', {},
        h('p', { class: 'import-line' }, 'Each photo that leans is turned level, judged from the straight lines in it (walls, door frames, a horizon) ' +
          'and the people standing in it. The edges are trimmed a little. Nothing else about the photo changes.'),
        h('p', { class: 'import-line' }, 'A photo that is already leveled, or cropped, is left as it is; so is one where turning would trim into a face. ' +
          '"Undo leveling" takes it back.')),
      ok: 'Level',
    })) startJob('level', target ? { file_ids: target } : {});
  };
  const markSeen = async (on) => {
    const ids = ticked();
    if (!ids.length) return;
    try {
      const r = await api('/api/seen', { root: S.root, file_ids: ids, what: 'edit', on });
      S.summary.review = r.review;
      for (const p of S.photos) if (S.allSel.has(p.file_id)) p.seen = on;
      for (const id of ids) S.allSel.delete(id);
    } catch (e) { toast(e.message); }
    render();
  };
  const levelUndoable = S.photoMeta.levelUndoable;
  const tickCount = h('b', {});
  const tickBar = h('div', { class: 'toolbar selbar' });
  const tickSync = () => {
    const n = ticked().length;
    tickCount.textContent = n ? `${n} ticked` : 'None ticked';
    for (const b of tickBar.querySelectorAll('button[data-needs]')) b.disabled = !n || busy();
    const lv = tickBar.querySelector('button[data-level]');
    if (lv) lv.textContent = mine('level') ? 'Leveling…' : n ? 'Level' : S.editIds ? 'Level those shown' : 'Level all';
  };
  // What auto adjust did, while its values are on the photos; a line shows only its photos.
  const did = undoable ? summaryCard('auto', 'What auto adjust did', (l) => { S.editIds = { ids: l.ids, label: l.text }; render(); }) : null;
  const only = S.editIds ? new Set(S.editIds.ids) : null;
  const onlyBar = only ? h('div', { class: 'only-bar' },
    h('span', { class: 'grow' }, h('b', {}, 'Showing only: '), S.editIds.label,
      S.editIds.unseen && !only.size ? '. There are none: every photo has been reviewed.' : ''),
    h('button', { class: 'btn small', onclick: () => { S.editIds = null; render(); } }, 'Show every photo')) : null;
  // How far the review of the photos has got, and the way to see only the rest.
  const seenBar = S.photos.length && !only ? h('div', { class: 'toolbar seen-bar' },
    h('b', {}, `${seenN} of ${plural(S.photos.length, 'photo')} reviewed`),
    h('span', { class: 'muted small-text grow' }, seenN === S.photos.length ? 'Every photo has been looked at.'
      : 'A photo is ticked as reviewed when you open it and go on to the next, or close it.'),
    seenN < S.photos.length ? h('button', { class: 'btn small', id: 'show-unseen',
      onclick: () => { S.editIds = { unseen: true, ids: [], label: 'the photos you have not reviewed yet' }; render(); } },
      `Show not reviewed (${S.photos.length - seenN})`) : null) : null;
  // Indexes into S.photos (the editor steps through all of them), of those shown.
  const order = S.photos.map((_, i) => i).filter((i) => !only || only.has(S.photos[i].file_id));
  tickBar.append(tickCount,
    h('button', { class: 'btn small', disabled: !order.length,
      onclick: () => { for (const i of order) S.allSel.add(S.photos[i].file_id); render(); } }, `Tick all ${order.length} shown`),
    h('button', { class: 'btn small', 'data-needs': 1, onclick: () => { for (const id of ticked()) S.allSel.delete(id); render(); } }, 'Untick all'),
    h('button', { class: 'btn small', 'data-needs': 1, title: 'Turn the ticked photos a quarter turn anticlockwise', onclick: () => frame('left') }, '\u27F2 Rotate left'),
    h('button', { class: 'btn small', 'data-needs': 1, title: 'Turn the ticked photos a quarter turn clockwise', onclick: () => frame('right') }, '\u27F3 Rotate right'),
    h('button', { class: 'btn small', 'data-needs': 1, title: 'Mirror the ticked photos left to right', onclick: () => frame('flip') }, '\u21C4 Flip'),
    h('button', { class: 'btn small', 'data-level': 1, disabled: !S.photos.length || busy(),
      title: 'Turn level the ticked photos that lean, or every kept photo when none is ticked. Nothing else about them changes.',
      onclick: levelSome }, 'Level all'),
    ...(levelUndoable ? [h('button', { class: 'btn small', disabled: busy(), title: 'Unturn the photos "Level" turned. Photos you have turned yourself since keep what you set.',
      onclick: () => startJob('level_undo') }, mine('level_undo') ? 'Undoing…' : `Undo leveling (${levelUndoable})`)] : []),
    h('button', { class: 'btn small', 'data-needs': 1, title: 'Tick the ticked photos as reviewed: they need nothing more from you', onclick: () => markSeen(true) }, '\u2713 Reviewed'),
    h('button', { class: 'btn small', 'data-needs': 1, title: 'Take the reviewed mark off the ticked photos', onclick: () => markSeen(false) }, 'Not reviewed'),
    h('span', { class: 'muted small-text grow' }, 'Tick photos to turn or mirror several at once. To crop a photo, open it.'));
  tickSync();
  view.replaceChildren(...[bar, S.photos.length ? tickBar : null, seenBar, only ? null : did, onlyBar, grid].filter(Boolean));

  let next = 0, scene = null;
  const sentinel = h('div', {});
  const more = () => {
    for (const i of order.slice(next, next + 120)) {
      const p = S.photos[i];
      if (p.scene !== scene) {
        scene = p.scene;
        grid.insertBefore(h('div', { class: 'scene-break' },
          `Scene ${p.scene + 1}${p.capture_time ? ` · ${p.capture_time.replace('T', ' ').slice(0, 16)}` : ''}`), sentinel);
      }
      grid.insertBefore(h('div', { class: `shot${S.allSel.has(p.file_id) ? ' ticked' : ''}`, title: p.rel_path, 'data-id': p.file_id, onclick: () => { S.editing = i; render(); } },
        h('img', { loading: 'lazy', alt: '', src: S.asShot ? imgUrl('thumb', p.file_id) : imgUrl('fixed', p.file_id, { edge: 360, a: adjKey(p.adj) }) }),
        h('input', {
          type: 'checkbox', class: 'tick', checked: S.allSel.has(p.file_id), title: 'Tick to turn, mirror or level it with others',
          onclick: (e) => e.stopPropagation(),
          onchange: (e) => {
            if (e.target.checked) S.allSel.add(p.file_id); else S.allSel.delete(p.file_id);
            e.target.closest('.shot').classList.toggle('ticked', e.target.checked);
            tickSync();
          },
        }),
        S.asShot ? h('span', { class: 'tag' }, 'as shot') : p.adj ? h('span', { class: 'tag hand' }, adjTag(p)) : null,
        h('div', { class: 'name' }, p.seen ? h('span', { class: 'seen-mark', title: 'Reviewed' }, '\u2713 ') : null, p.rel_path.split('/').pop())), sentinel);
    }
    next += 120;
    if (next >= order.length) { watcher.disconnect(); sentinel.remove(); }
  };
  const watcher = new IntersectionObserver((entries) => {
    if (entries.some((e) => e.isIntersecting)) more();
  }, { root: view, rootMargin: '800px' });
  grid.append(sentinel);
  more();
  watcher.observe(sentinel);
  // Picking the folder up again: the photo last open in the editor, in view.
  if (S.editFocus) {
    const id = S.editFocus;
    S.editFocus = null;
    const at = order.findIndex((i) => S.photos[i].file_id === id);
    while (at >= 0 && next <= at && next < order.length) more();
    const el = at >= 0 ? grid.querySelector(`.shot[data-id="${id}"]`) : null;
    if (el) { S.restoreTo = null; restoreToken += 1; el.scrollIntoView({ block: 'center' }); }
  }
}

function viewEditor(view) {
  view.className = 'flush';
  const index = S.editing, p = S.photos[index];
  S.at.photo = p.file_id;
  const { defaults, ranges } = S.photoMeta;
  const adj = { ...defaults, ...(p.adj || {}) };

  const img = h('img', { alt: '' });
  const badge = h('div', { class: 'badge', hidden: true }, 'Original');
  let inFlight = false, queued = false, saveTimer = 0;
  // While the crop is being drawn the whole picture is shown, with the crop as a frame over it.
  const CROP = ['crop_l', 'crop_t', 'crop_r', 'crop_b'];
  let cropping = false;
  const shownAdj = () => (cropping ? { ...adj, crop_l: 0, crop_t: 0, crop_r: 0, crop_b: 0 } : adj);

  const isDefault = () => Object.keys(defaults).every((k) => Math.abs(adj[k] - defaults[k]) < 1e-6);
  const show = () => {
    if (inFlight) { queued = true; return; }
    inFlight = true;
    const url = imgUrl('fixed', p.file_id, { edge: 1400, adj: JSON.stringify(shownAdj()) });
    const probe = new Image();
    probe.onload = probe.onerror = () => {
      if (S.editing === index) img.src = url;
      inFlight = false;
      if (queued) { queued = false; show(); }
    };
    probe.src = url;
  };
  // A RAW that RawTherapee converts: the quick picture above comes at once (from
  // the last conversion, or the camera's JPEG the first time), and once the
  // sliders rest the real conversion is asked for and takes its place.
  // The source in force for this photo: its own if it was given one, else the
  // folder's. With "auto" the engine tells, for the adjustment on the sliders,
  // whether this photo is one that gets converted from its sensor data.
  const raw = S.summary.raw || {};
  const mode = p.kind === 'raw' && raw.engine ? (p.source || raw.source) : 'camera';
  const engineOn = mode === 'engine' || mode === 'auto';
  const note = h('div', { class: 'badge engine-note', hidden: mode !== 'engine' }, 'Quick preview');
  let version = 0, developing = false, exactTimer = 0;
  const develop = async () => {
    if (!engineOn || !img.isConnected) return;
    if (developing) return;   // the one running asks again when it ends, if things moved on
    developing = true;
    const mine = version;
    const here = () => S.editing === index && img.isConnected;
    let why = '';
    if (mode === 'auto') {
      let now = null;
      try { now = await api(`/api/raw?${query({ root: S.root, id: p.file_id, adj: JSON.stringify(adj) })}`); } catch (e) { /* treated as the camera's picture */ }
      if (!here()) { developing = false; return; }
      if (mine !== version) { developing = false; develop(); return; }
      if (!now || !now.engine) { developing = false; note.hidden = true; return; }
      why = now.why ? ` (${now.why})` : '';
    }
    note.hidden = false;
    note.textContent = 'Developing from sensor data…';
    const url = imgUrl('fixed', p.file_id, { edge: 1400, adj: JSON.stringify(shownAdj()), engine: 1 });
    const probe = new Image();
    probe.onload = probe.onerror = (e) => {
      developing = false;
      if (!here()) return;
      if (mine !== version) { develop(); return; }
      if (e.type === 'load') { if (badge.hidden) img.src = url; note.textContent = `Developed from sensor data${why}`; }
      else note.textContent = 'Quick preview (could not be developed)';
    };
    probe.src = url;
  };
  let why = null;   // the Why panel, made below; it follows what is saved
  const save = (ids) => api('/api/adjust', { root: S.root, file_ids: ids, adj })
    .then((r) => {
      const stored = isDefault() ? null : r.adj;
      // Saved by the editor, on a change or on leaving the photo: it has been looked at (the engine ticks it).
      for (const x of S.photos) if (ids.includes(x.file_id)) { x.adj = stored; x.auto = !!r.auto; x.fixed_stale = !!x.fixed; x.seen = true; }
      if (S.summary.review) S.summary.review.photos_done = S.photos.filter((x) => x.seen).length;
      if (why && why.isConnected && ids.includes(p.file_id)) why.reload();
    }).catch((e) => toast(e.message));
  const changed = () => {
    show();
    if (engineOn) {
      version += 1;
      note.textContent = 'Quick preview';   // hidden, with "auto", until the photo turns out to be converted
      clearTimeout(exactTimer);
      exactTimer = setTimeout(develop, 700);
    }
    clearTimeout(saveTimer);
    saveTimer = setTimeout(() => save([p.file_id]), 400);
  };

  // Rotate: a quarter turn at a time, for a photo on its side or upside down.
  // Flip: mirrored left to right. Crop: a frame drawn on the picture. The crop
  // goes round with the picture when it is turned or mirrored afterwards.
  const turnNote = h('span', { class: 'muted small-text' });
  const isCropped = () => CROP.some((k) => adj[k] > 1e-6);
  const turnSync = () => {
    const parts = [['', 'turned right', 'turned upside down', 'turned left'][adj.turn || 0],
      adj.flip >= 0.5 ? 'mirrored' : '',
      isCropped() ? `cropped to ${Math.round((1 - adj.crop_l - adj.crop_r) * (1 - adj.crop_t - adj.crop_b) * 100)} %` : ''].filter(Boolean).join(', ');
    turnNote.textContent = parts ? parts[0].toUpperCase() + parts.slice(1) : '';
  };
  const turn = (by) => {
    const cw = by > 0, flipped = adj.flip >= 0.5;   // underneath, a mirrored picture turns the other way
    adj.turn = (((adj.turn || 0) + (cw !== flipped ? 1 : -1)) % 4 + 4) % 4;
    const [l, t, r, b] = CROP.map((k) => adj[k]);
    [adj.crop_l, adj.crop_t, adj.crop_r, adj.crop_b] = cw ? [b, l, t, r] : [t, r, b, l];
    turnSync(); cropDraw(); changed();
  };
  const flip = () => {
    adj.flip = adj.flip >= 0.5 ? 0 : 1;
    [adj.crop_l, adj.crop_r] = [adj.crop_r, adj.crop_l];
    const i = SLIDERS.findIndex(([k]) => k === 'angle');
    rows[i]._set(-adj.angle);   // what leaned one way leans the other in the mirror
    turnSync(); cropDraw(); changed();
  };

  // The crop frame: a layer exactly over the picture, a box in it with handles.
  const cropBox = h('div', { class: 'crop-box' },
    ['nw', 'n', 'ne', 'e', 'se', 's', 'sw', 'w'].map((d) => h('span', { class: `crop-handle ${d}`, 'data-edge': d })));
  const cropLayer = h('div', { class: 'crop-layer', hidden: true }, cropBox);
  let cropRatio = 'free';   // 'free', 'orig', or width:height such as '3:2'
  const cropPlace = () => {   // put the layer over the picture as it is drawn in its pane
    const pane = img.parentElement;
    if (!pane || !img.naturalWidth) return false;
    const k = Math.min(pane.clientWidth / img.naturalWidth, pane.clientHeight / img.naturalHeight);
    const w = img.naturalWidth * k, hh = img.naturalHeight * k;
    Object.assign(cropLayer.style, { left: `${(pane.clientWidth - w) / 2}px`, top: `${(pane.clientHeight - hh) / 2}px`, width: `${w}px`, height: `${hh}px` });
    return true;
  };
  function cropDraw() {
    if (!cropping) return;
    cropLayer.hidden = !cropPlace();
    Object.assign(cropBox.style, { left: `${adj.crop_l * 100}%`, top: `${adj.crop_t * 100}%`, right: `${adj.crop_r * 100}%`, bottom: `${adj.crop_b * 100}%` });
    turnSync();
  }
  img.addEventListener('load', cropDraw);
  const onResize = () => { if (!img.isConnected) { window.removeEventListener('resize', onResize); return; } cropDraw(); };
  window.addEventListener('resize', onResize);
  // width / height the frame must keep, in shares of the picture's sides; 0 when free.
  const cropShape = () => {
    if (cropRatio === 'free' || !img.naturalWidth) return 0;
    const pic = img.naturalWidth / img.naturalHeight;
    if (cropRatio === 'orig') return 1;
    const [a, b] = cropRatio.split(':').map(Number);
    const boxW = (1 - adj.crop_l - adj.crop_r) * img.naturalWidth, boxH = (1 - adj.crop_t - adj.crop_b) * img.naturalHeight;
    const tall = cropTall === null ? boxH > boxW : cropTall;
    return (tall ? Math.min(a, b) / Math.max(a, b) : Math.max(a, b) / Math.min(a, b)) / pic;
  };
  let cropTall = null;   // null: as the frame is now; else forced by "Turn frame"
  const LEAST = 0.1;
  const cropFit = () => {   // bring the frame to the chosen shape, inside what it holds now
    const s = cropShape();
    if (!s) return;
    let w = 1 - adj.crop_l - adj.crop_r, hh = 1 - adj.crop_t - adj.crop_b;
    const cx = adj.crop_l + w / 2, cy = adj.crop_t + hh / 2;
    if (w / hh > s) w = hh * s; else hh = w / s;
    if (cropTall !== null) {   // turned: as large as fits around the same middle
      const room = Math.min(2 * Math.min(cx, 1 - cx) / w, 2 * Math.min(cy, 1 - cy) / hh);
      const grow = Math.min(room, Math.sqrt(((1 - adj.crop_l - adj.crop_r) * (1 - adj.crop_t - adj.crop_b)) / (w * hh)));
      w *= grow; hh *= grow;
    }
    adj.crop_l = Math.max(0, cx - w / 2); adj.crop_r = Math.max(0, 1 - cx - w / 2);
    adj.crop_t = Math.max(0, cy - hh / 2); adj.crop_b = Math.max(0, 1 - cy - hh / 2);
  };
  cropLayer.addEventListener('pointerdown', (e) => {
    const edge = e.target.dataset.edge || (e.target === cropBox ? 'move' : null);
    if (!edge) return;
    e.preventDefault();
    try { cropLayer.setPointerCapture(e.pointerId); } catch (err) { /* no such pointer (a made-up event): the drag still works inside the layer */ }
    const box = cropLayer.getBoundingClientRect();
    const start = { x: e.clientX, y: e.clientY, l: adj.crop_l, t: adj.crop_t, r: 1 - adj.crop_r, b: 1 - adj.crop_b };
    const s = cropShape();
    const move = (ev) => {
      const dx = (ev.clientX - start.x) / box.width, dy = (ev.clientY - start.y) / box.height;
      let { l, t, r, b } = start;
      if (edge === 'move') {
        const mx = Math.min(1 - r, Math.max(-l, dx)), my = Math.min(1 - b, Math.max(-t, dy));
        l += mx; r += mx; t += my; b += my;
      } else {
        if (edge.includes('w')) l = Math.min(r - LEAST, Math.max(0, l + dx));
        if (edge.includes('e')) r = Math.max(l + LEAST, Math.min(1, r + dx));
        if (edge.includes('n')) t = Math.min(b - LEAST, Math.max(0, t + dy));
        if (edge.includes('s')) b = Math.max(t + LEAST, Math.min(1, b + dy));
        if (s) {
          // Keep the shape: a side handle sets one measure and the other follows
          // about the middle; a corner keeps its opposite corner where it is.
          let w = r - l, hh = b - t;
          if (edge === 'n' || edge === 's') w = hh * s;
          else if (edge === 'e' || edge === 'w') hh = w / s;
          else if (w / hh > s) w = hh * s; else hh = w / s;
          const fx = edge.includes('w') ? start.r : edge.includes('e') ? start.l : null;
          const fy = edge.includes('n') ? start.b : edge.includes('s') ? start.t : null;
          const cx = (start.l + start.r) / 2, cy = (start.t + start.b) / 2;
          // No further than the picture allows from the fixed corner or the middle.
          const roomW = fx === null ? 2 * Math.min(cx, 1 - cx) : edge.includes('w') ? fx : 1 - fx;
          const roomH = fy === null ? 2 * Math.min(cy, 1 - cy) : edge.includes('n') ? fy : 1 - fy;
          const k = Math.min(1, roomW / w, roomH / hh);
          w *= k; hh *= k;
          if (fx === null) { l = cx - w / 2; r = cx + w / 2; } else if (edge.includes('w')) { r = fx; l = fx - w; } else { l = fx; r = fx + w; }
          if (fy === null) { t = cy - hh / 2; b = cy + hh / 2; } else if (edge.includes('n')) { b = fy; t = fy - hh; } else { t = fy; b = fy + hh; }
        }
      }
      adj.crop_l = Math.max(0, l); adj.crop_t = Math.max(0, t); adj.crop_r = Math.max(0, 1 - r); adj.crop_b = Math.max(0, 1 - b);
      cropDraw();
    };
    const up = () => {
      cropLayer.removeEventListener('pointermove', move);
      cropLayer.removeEventListener('pointerup', up);
      cropLayer.removeEventListener('pointercancel', up);
      for (const k of CROP) adj[k] = Math.round(adj[k] * 10000) / 10000;
      changed();
    };
    cropLayer.addEventListener('pointermove', move);
    cropLayer.addEventListener('pointerup', up);
    cropLayer.addEventListener('pointercancel', up);
  });
  const cropButton = h('button', { class: 'btn', title: 'Cut the picture down to a frame you draw on it' }, 'Crop');
  const cropTools = h('div', { class: 'crop-tools', hidden: true },
    h('div', { class: 'editor-row' },
      h('select', {
        title: 'The shape the frame keeps while you drag it',
        onchange: (e) => { cropRatio = e.target.value; cropTall = null; cropFit(); cropDraw(); changed(); },
      }, [['free', 'Any shape'], ['orig', 'Shape of the photo'], ['1:1', 'Square'], ['5:4', '5 : 4'], ['4:3', '4 : 3'],
          ['3:2', '3 : 2'], ['7:5', '7 : 5'], ['16:9', '16 : 9']].map(([value, label]) => h('option', { value }, label))),
      h('button', { class: 'btn', title: 'Swap the frame between upright and lying', onclick: () => {
        if (cropRatio === 'free' || cropRatio === 'orig' || cropRatio === '1:1') { toast('Choose a shape with two different sides first, such as 3 : 2.'); return; }
        const boxW = (1 - adj.crop_l - adj.crop_r) * img.naturalWidth, boxH = (1 - adj.crop_t - adj.crop_b) * img.naturalHeight;
        cropTall = !(cropTall === null ? boxH > boxW : cropTall);
        cropFit(); cropDraw(); changed();
      } }, 'Turn frame'),
      h('button', { class: 'btn', title: 'Take the crop off: the whole picture again', onclick: () => {
        for (const k of CROP) adj[k] = 0;
        cropDraw(); changed();
      } }, 'Whole picture')),
    h('div', { class: 'muted small-text' }, 'Drag a corner or a side of the frame, or drag inside it to move it. "Done" shows the picture cropped.'));
  const cropMode = (on) => {
    cropping = on;
    cropButton.textContent = on ? 'Done' : 'Crop';
    cropButton.classList.toggle('on', on);
    cropTools.hidden = !on;
    // The frame goes on once the whole picture is on screen: at once when
    // that is what is showing, else when it has loaded (img's load, above).
    cropLayer.hidden = true;
    stage.classList.toggle('cropping', on);
    if (on && !isCropped()) cropDraw();
    turnSync();
    changed();
  };
  cropButton.onclick = () => cropMode(!cropping);
  const rotate = h('div', {},
    h('div', { class: 'editor-row' },
      h('button', { class: 'btn', title: 'Turn a quarter turn anticlockwise', onclick: () => turn(-1) }, '\u27F2 Rotate left'),
      h('button', { class: 'btn', title: 'Turn a quarter turn clockwise', onclick: () => turn(1) }, '\u27F3 Rotate right'),
      h('button', { class: 'btn', title: 'Mirror the picture left to right', onclick: flip }, '\u21C4 Flip'),
      cropButton),
    cropTools,
    turnNote);
  turnSync();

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
    row._set = (v) => { adj[key] = Math.min(ranges[key][1], Math.max(ranges[key][0], v)); input.value = adj[key]; sync(); };
    if (key === 'angle') {
      // A grid over the picture while this row is in use, to line things up against,
      // and a suggestion worked out from the straight lines in the photo.
      const grid = (on) => stage.classList.toggle('grid', on);
      row.addEventListener('pointerenter', () => grid(true));
      row.addEventListener('pointerleave', () => grid(false));
      const suggest = h('button', { class: 'btn small', title: 'Work out an angle from the straight lines in the photo' }, 'Suggest');
      suggest.onclick = async () => {
        suggest.disabled = true; suggest.textContent = 'Looking…';
        try {
          const r = await api(`/api/level?${query({ root: S.root, id: p.file_id })}`);
          if (r.angle === null && r.basis === 'faces') toast('It leans a little, but turning it would trim into a face near the edge, so it is left as it is. The slider still turns it if you want.');
          else if (r.angle === null) toast('Nothing clear enough in this photo to level by. Use the slider and the grid.');
          else { adj.angle = r.angle; input.value = r.angle; sync(); changed(); grid(true); }
        } catch (e) { toast(e.message); }
        suggest.disabled = false; suggest.textContent = 'Suggest';
      };
      row.append(h('div', { class: 'level-row' }, suggest,
        h('span', { class: 'muted small-text' }, 'Turning trims the edges a little.')));
    }
    sync();
    return row;
  });

  // Auto adjust: exposure, contrast, highlights, shadows, faces and leveling worked out from the picture
  // and put on the sliders. The same button then takes them off again.
  let beforeAuto = null;
  const setAll = (values) => { SLIDERS.forEach(([key], i) => { if (key in values) rows[i]._set(values[key]); }); changed(); };
  const auto = h('button', { class: 'btn', title: 'Work out exposure, contrast, highlights, shadows, faces and leveling from the picture' }, 'Auto adjust');
  auto.onclick = async () => {
    if (beforeAuto) { setAll(beforeAuto); beforeAuto = null; auto.textContent = 'Auto adjust'; return; }
    auto.disabled = true; auto.textContent = 'Looking…';
    try {
      const r = await api(`/api/auto?${query({ root: S.root, id: p.file_id })}`);
      if (S.editing !== index) return;
      const same = ['exposure', 'contrast', 'highlights', 'shadows', 'faces', 'angle'].every((k) => Math.abs(r[k] - adj[k]) < 1e-6);
      if (same) { toast('Auto adjust would change nothing in this photo.'); auto.textContent = 'Auto adjust'; }
      else { beforeAuto = { ...adj }; setAll(r); auto.textContent = 'Undo auto adjust'; }
    } catch (e) { toast(e.message); auto.textContent = 'Auto adjust'; }
    auto.disabled = false;
  };
  const go = (i) => { clearTimeout(saveTimer); save([p.file_id]).then(() => { S.editing = i; render(); }); };
  // Side by side: the photo as shot on the left, the corrected copy on the right.
  const original = h('img', { alt: '', src: imgUrl('view', p.file_id) });
  const stage = h('div', { class: `editor-stage${S.sideBySide ? ' split' : ''}` },
    S.sideBySide ? h('div', { class: 'pane' }, original, h('div', { class: 'badge' }, 'As shot')) : null,
    h('div', { class: 'pane' }, img, cropLayer, S.sideBySide ? h('div', { class: 'badge' }, 'Corrected') : badge, note));
  const split = h('button', {
    class: `btn${S.sideBySide ? ' on' : ''}`, title: 'Show the photo as shot next to the corrected copy',
    onclick: () => { clearTimeout(saveTimer); save([p.file_id]).then(() => { S.sideBySide = !S.sideBySide; render(); }); },
  }, S.sideBySide ? 'Single view' : 'Side by side');
  const compare = h('button', { class: 'btn', hidden: S.sideBySide }, 'Hold to see original');
  const press = () => { if (cropping) return; img.src = imgUrl('view', p.file_id); badge.hidden = false; };
  const release = () => { if (!badge.hidden) { badge.hidden = true; show(); } };
  compare.addEventListener('mousedown', press);
  compare.addEventListener('mouseup', release);
  compare.addEventListener('mouseleave', release);

  // This photo's own RAW source, when RawTherapee is there to choose.
  const FOLDER_SOURCE = { camera: 'camera\'s picture', auto: 'sensor data if needed', engine: 'sensor data', develop: 'built-in converter' };
  const sourceRow = p.kind === 'raw' && raw.engine ? h('div', { class: 'editor-row' }, h('select', {
    title: 'How this RAW becomes a picture. The camera\'s own picture is quick; developing from the sensor data (RawTherapee, ' +
      'about 6 seconds) keeps large exposure and colour corrections clean and brings back blown highlights.',
    onchange: (e) => {
      const source = e.target.value;
      clearTimeout(saveTimer);
      save([p.file_id])
        .then(() => api('/api/source', { root: S.root, file_ids: [p.file_id], source }))
        .then(() => { p.source = source || null; p.fixed_stale = !!p.fixed; S.stamp = Date.now(); render(); })
        .catch((err) => toast(err.message));
    },
  }, [['', `RAW: as the folder (${FOLDER_SOURCE[raw.source] || raw.source})`],
      ['camera', 'RAW: camera\'s own picture'],
      ['engine', 'RAW: develop from sensor data'],
  ].map(([value, label]) => h('option', { value, selected: value === (p.source || '') }, label)))) : null;
  const tiff = p.kind === 'raw' ? h('button', {
    class: 'btn', disabled: busy(),
    title: 'Write this photo as a 16-bit TIFF, developed from the sensor data with these adjustments: the file for an editor or a print lab. About 200 MB.',
    onclick: () => { clearTimeout(saveTimer); save([p.file_id]).then(() => exportTiff([p.file_id])); },
  }, busy() && S.job.action === 'tiff' ? 'Writing TIFF…' : 'Export 16-bit TIFF…') : null;

  // Why it looks as it does: every decision about this photo, with its undo.
  // "Undo" there moves the slider here, so the two always agree.
  const setSource = (source) => {
    clearTimeout(saveTimer);
    save([p.file_id])
      .then(() => api('/api/source', { root: S.root, file_ids: [p.file_id], source }))
      .then(() => { p.source = source || null; p.fixed_stale = !!p.fixed; S.stamp = Date.now(); render(); })
      .catch((err) => toast(err.message));
  };
  why = whyBox(p.file_id, {
    set: (key, value) => {
      const i = SLIDERS.findIndex(([k]) => k === key);
      if (i >= 0) rows[i]._set(value); else adj[key] = value;   // turn, flip
      turnSync(); cropDraw();
      changed();
    },
    setMany: (values) => {
      SLIDERS.forEach(([k], i) => { if (k in values) rows[i]._set(values[k]); });
      for (const k of CROP) if (k in values) adj[k] = values[k];
      turnSync(); cropDraw();
      changed();
    },
    source: setSource,
  });
  // Looks: give this photo a saved look, save its settings as one, or copy them to other photos.
  const flush = () => { clearTimeout(saveTimer); return save([p.file_id]); };
  const lookPick = h('select', {
    disabled: busy(), title: 'Set this photo to a saved look. Only what the look carries changes.',
    onchange: (e) => {
      const look = (S.looks || []).find((l) => l.id === e.target.value);
      if (look) flush().then(() => sendLook({ look: look.id, file_ids: [p.file_id] }, `"${look.name}"`));
    },
  }, h('option', { value: '' }, (S.looks || []).length ? 'Apply a look to this photo…' : 'No looks saved yet'),
    (S.looks || []).map((l) => h('option', { value: l.id, title: lookWords(l.values) }, l.name)));
  if (!S.looks) loadLooks().then(() => { if (S.editing === index && lookPick.isConnected) render(); }).catch(() => {});
  const lookBox = h('div', { class: 'why-fold' },
    h('div', { class: 'why-head' }, 'Looks and sync'),
    h('div', { class: 'editor-row' }, lookPick),
    h('div', { class: 'editor-row look-buttons' },
      h('button', { class: 'btn', title: 'Keep these settings under a name, to give to other photos in any folder',
        onclick: () => flush().then(() => saveLook(p, adj, defaults)) }, 'Save as look…'),
      S.photos.length > 1 ? h('button', { class: 'btn', disabled: busy(),
        title: 'Copy settings of this photo to its scene, to ticked photos or to every kept photo',
        onclick: () => flush().then(() => syncFrom(p, adj, defaults)) }, 'Copy to other photos…') : null));
  const wb = p.wb_mode ? `Camera white balance: ${p.wb_mode}` : 'Camera white balance not recorded';
  view.replaceChildren(h('div', { class: 'editor' },
    stage,
    h('div', { class: 'editor-panel' },
      h('div', { class: 'editor-row' },
        h('button', { id: 'edit-back', class: 'btn', onclick: () => go(null) }, '← All photos'),
        h('button', { id: 'edit-prev', class: 'btn', title: 'Previous photo (left arrow)', disabled: index === 0, onclick: () => go(index - 1) }, '‹ Previous'),
        h('button', { id: 'edit-next', class: 'btn', title: 'Next photo (right arrow)', disabled: index === S.photos.length - 1, onclick: () => go(index + 1) }, 'Next ›')),
      h('div', {}, h('b', {}, p.rel_path),
        h('div', { class: 'muted small-text' }, `${index + 1} of ${S.photos.length} · ${p.kind === 'raw' ? 'RAW' : 'photo'} · ${wb}`),
        h('div', { class: 'muted small-text' }, `${p.seen ? '\u2713 Reviewed. ' : ''}${S.photos.filter((x) => x.seen).length} of ${S.photos.length} reviewed so far.`)),
      h('div', { class: 'editor-row' }, auto),
      sourceRow,
      rotate,
      rows,
      h('div', { class: 'editor-row' },
        split,
        compare,
        h('button', { class: 'btn', title: 'Every slider back to rest, and no turning, mirroring or crop',
          onclick: () => { rows.forEach((r) => r._reset()); adj.turn = 0; adj.flip = 0; for (const k of CROP) adj[k] = 0; turnSync(); cropDraw(); changed(); } }, 'Reset')),
      lookBox,
      h('div', { class: 'why-fold' }, h('div', { class: 'why-head' }, 'Why it looks like this'), why),
      tiff ? h('div', { class: 'editor-row' }, tiff) : null,
      h('div', { class: 'muted small-text' },
        'Changes are saved as you go and only affect the copy written to _fixed. The original file is never changed. ' +
        'Press "Write corrected copies" on the previous page when you are done.'),
      infoSection({ id: p.file_id }))));
  show();
  develop();
  preload([index + 1, index - 1].map((i) => S.photos[i]).filter(Boolean)
    .map((q) => imgUrl('fixed', q.file_id, { edge: 1400, adj: JSON.stringify({ ...defaults, ...(q.adj || {}) }) })));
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
  const removeAside = (part, what) => async () => {
    if (await ask({
      title: `Permanently delete ${plural(u[part].files, 'file')}?`,
      body: `Everything in _${part} (${bytes(u[part].bytes)}) will be deleted for good. ` +
        `These are ${what}. This cannot be undone.`,
      ok: 'Delete permanently', danger: true,
    })) startJob('clean', { parts: [part] });
  };
  const removeDupes = removeAside('dupes', 'the duplicates and weaker shots the scan picked');
  const removeRejected = removeAside('rejected', 'the photos you set aside yourself');
  // Reset: everything back the way it was before the app touched the folder.
  const r = S.summary.reset || { aside: has('dupes') || has('rejected') ? 1 : 0, organised: 0, fixed: has('fixed') ? 1 : 0 };
  const canReset = has('index') || has('dupes') || has('rejected') || has('fixed');
  const resetFolder = async () => {
    if (busy()) { toast('Wait for the current job to finish, or stop it.'); return; }
    const line = (text) => h('li', {}, text);
    const body = h('div', { class: 'reset-text' },
      h('p', {}, 'This puts the folder back the way it was before Photo Focus worked on it:'),
      h('ul', {},
        line(S.summary.reset
          ? `${plural(r.aside, 'file')} in _dupes and _rejected ${r.aside === 1 ? 'goes' : 'go'} back to where ${r.aside === 1 ? 'it was' : 'they were'}.`
          : 'Files in _dupes and _rejected go back to where they were.'),
        r.organised ? line(`${plural(r.organised, 'file')} moved into dated folders ${r.organised === 1 ? 'goes' : 'go'} back, with ${r.organised === 1 ? 'its' : 'their'} old ${r.organised === 1 ? 'name' : 'names'}.`) : null,
        line(S.summary.reset
          ? `The ${plural(r.fixed, 'corrected copy', 'corrected copies')} in _fixed ${r.fixed === 1 ? 'is' : 'are'} deleted. They are copies the app made; your originals are not touched.`
          : 'The corrected copies in _fixed are deleted. They are copies the app made; your originals are not touched.'),
        line('The index is removed: your picks, edits and the scan results are forgotten.')),
      h('p', {}, 'None of your own photos or videos is deleted or changed. If another file now sits where one of them has to go back to, ' +
        'that file stays where it is, nothing is removed, and you are told which one.'),
      h('p', {}, 'This cannot be undone: getting the same result again means scanning and choosing again.'));
    if (await ask({ title: 'Reset this folder?', body, ok: 'Reset folder', danger: true })) startJob('reset');
  };
  const removeIndex = async () => {
    if (await ask({
      title: 'Remove the index?',
      body: 'The index, the cache, your own picks, your edits and the undo history for this folder are removed. ' +
        'Photos, _dupes, _rejected and _fixed stay as they are, but "Undo last move" will no longer work.',
      ok: 'Remove index', danger: true,
    })) startJob('clean', { parts: ['index'] });
  };
  const forget = () => closeFolder(S.root);
  // RawTherapee, when the app downloaded it: kept by the app, not in this folder.
  const raw = S.summary.raw || {};
  const removeEngine = async () => {
    if (busy()) { toast('Wait for the current job to finish, or stop it.'); return; }
    if (!await ask({
      title: 'Remove RawTherapee?',
      body: `The copy of RawTherapee the app downloaded (${bytes(raw.own_bytes)}) is deleted. RAW files in every folder then use the ` +
        'camera\'s own picture again. Copies already written stay as they are, and it can be downloaded again at any time.',
      ok: 'Remove RawTherapee',
    })) return;
    try { await api('/api/engine/remove', {}); toast('RawTherapee was removed.'); } catch (e) { toast(e.message); }
    S.photos = null;
    refresh();
  };

  // filter: replaceChildren() would write a missing card out as the word "null"
  view.replaceChildren(...[
    h('div', { class: 'card' }, h('h2', {}, 'What the app has put in this folder'),
      h('table', {},
        row('Corrected copies (_fixed)', 'The result: the set to upload. Removed only by "Reset this folder" below.', 'fixed', open('fixed')),
        row('Set aside by the scan (_dupes)', 'Exact copies and the weaker of similar shots. Deleting them is permanent.', 'dupes',
          open('dupes'), h('button', { class: 'btn small danger', disabled: !has('dupes'), onclick: removeDupes }, 'Delete permanently')),
        row('Set aside by you (_rejected)', 'Photos you marked yourself. Deleting them is permanent.', 'rejected',
          open('rejected'), h('button', { class: 'btn small danger', disabled: !has('rejected'), onclick: removeRejected }, 'Delete permanently')),
        row('Cache', 'Previews and thumbnails. Always safe to remove.', 'cache',
          h('button', { class: 'btn small', disabled: !has('cache'), onclick: removeCache }, 'Remove')),
        row('Index (.photofocus)', 'The index, your picks and adjustments, and the undo history. Includes the cache.', 'index',
          h('button', { class: 'btn small', disabled: !has('index'), onclick: removeIndex }, 'Remove')))),
    h('div', { class: 'card' }, h('h2', {}, 'Start over'),
      h('p', { class: 'muted' }, 'Put everything back the way it was before Photo Focus worked on this folder: set-aside and ' +
        'organised files return to their places, the corrected copies and the index are removed. Your photos and videos are not changed.'),
      h('button', { class: 'btn danger', disabled: !canReset, onclick: resetFolder }, 'Reset this folder…')),
    raw.own_bytes ? h('div', { class: 'card' }, h('h2', {}, 'Kept by the app, for every folder'),
      h('table', {}, h('tr', {},
        h('td', {}, h('b', {}, `RawTherapee ${raw.version}`), h('div', { class: 'muted small-text' },
          'Downloaded by the app to develop RAW files from sensor data. Removing it frees the space; it is fetched again when needed.')),
        h('td', { class: 'num' }, bytes(raw.own_bytes)),
        h('td', {}, h('div', { class: 'editor-row' }, h('button', { class: 'btn small', onclick: removeEngine }, 'Remove')))))) : null,
    h('div', { class: 'card' }, h('div', { class: 'editor-row' },
      h('button', { class: 'btn', onclick: () => window.host.openFolder(S.root) }, 'Open this folder in Explorer'),
      h('button', { class: 'btn', onclick: forget }, 'Close this folder')))].filter(Boolean));
}

// ---------------------------------------------------------------- upload
// Sending the finished set (or the kept originals) somewhere else. Destinations
// belong to the app and are set up once; what has been sent from this folder is
// recorded in the folder, so each destination shows how much is still to go.
async function loadDest() {
  try {
    S.dest = await api(`/api/destinations?${query({ root: S.root })}`);
  } catch (e) { S.dest = { kinds: {}, destinations: [] }; toast(e.message); }
  if (S.tab === 'upload') render();
}

const DEST_HELP = {
  folder: 'Another folder on this computer, an external drive or a network share. Files are copied there, each one checked for size.',
  s3: 'A bucket at Amazon S3, or at a service that works the same way (Backblaze B2, Cloudflare R2, Wasabi, MinIO): give that service\'s endpoint. The key needs permission to list the bucket and to put objects in it.',
  gphotos: 'Google only lets an app upload through a sign-in registered with Google. In the Google Cloud console, create a project, switch on the "Photos Library API", and create an OAuth client of type "Desktop app"; its client ID and secret go here. Then press "Connect to Google". Photo Focus can only add photos; it cannot see or change the rest of your library.',
};

function destSummary(d) {
  const t = d.settings;
  if (d.kind === 'folder') return t.path;
  if (d.kind === 's3') return `${t.endpoint ? `${t.endpoint} · ` : ''}bucket ${t.bucket}${t.prefix ? ` / ${t.prefix}` : ''}`;
  return d.connected ? 'Connected to Google' : 'Not connected to Google yet';
}

function editDest(kind, d) {
  const spec = S.dest.kinds[kind];
  const inputs = {};
  const field = (f, secret) => {
    const kept = secret && d && d.has.includes(f.key);
    const input = h('input', {
      type: secret ? 'password' : 'text', class: 'find wide-input', autocomplete: 'off', spellcheck: false,
      value: secret ? '' : ((d && d.settings[f.key]) || (kind === 's3' && f.key === 'region' ? 'us-east-1' : '')),
      placeholder: kept ? 'Kept. Type only to replace it.' : '',
    });
    inputs[f.key] = { input, secret };
    const pick = kind === 'folder' && f.key === 'path' ? h('button', { class: 'btn small', onclick: async () => {
      const chosen = await window.host.pickFolder('Choose the folder to upload to');
      if (chosen) input.value = chosen;
    } }, 'Choose…') : null;
    return h('label', { class: 'form-row' }, h('span', {}, f.label), h('div', { class: 'editor-row' }, input, pick));
  };
  const name = h('input', { type: 'text', class: 'find wide-input', value: d ? d.name : spec.label, spellcheck: false });
  const error = h('p', { class: 'update-error' });
  const body = h('div', { class: 'reset-text' },
    h('p', { class: 'muted small-text' }, DEST_HELP[kind]),
    h('label', { class: 'form-row' }, h('span', {}, 'Name'), name),
    spec.settings.map((f) => field(f, false)), spec.secrets.map((f) => field(f, true)),
    h('p', { class: 'muted small-text' }, spec.secrets.length
      ? 'Secrets are stored on this computer encrypted by Windows for your user account, and are never shown again.' : ''),
    error);
  const save = async () => {
    const data = { id: d && d.id, kind, name: name.value, settings: {}, secrets: {} };
    for (const [key, { input, secret }] of Object.entries(inputs)) (secret ? data.secrets : data.settings)[key] = input.value;
    try {
      S.dest = await api(`/api/destinations/save?${query({ root: S.root })}`, data);
      return true;
    } catch (e) { error.textContent = e.message; return false; }
  };
  // The box stays open until the destination is saved or the user cancels.
  const again = () => ask({ title: d ? `Change ${d.name}` : `Add: ${spec.label}`, body, ok: 'Save', wide: true })
    .then(async (yes) => { if (yes && !await save()) return again(); render(); return null; });
  again();
}

function viewUpload(view) {
  if (!S.dest) { view.replaceChildren(h('p', { class: 'muted' }, 'Loading…')); loadDest(); return; }
  const s = S.summary;
  const counts = { fixed: s.usage.fixed ? s.usage.fixed.files : 0 };
  const whatLabel = { fixed: 'The finished set (_fixed)', originals: 'The kept originals' };
  const what = h('select', { onchange: (e) => { S.uploadWhat = e.target.value; render(); } },
    Object.entries(whatLabel).map(([v, label]) => h('option', { value: v, selected: v === S.uploadWhat }, label)));
  const intro = h('div', { class: 'card' }, h('h2', {}, 'Upload'),
    h('p', { class: 'muted' }, 'Send this folder\'s photos and videos to a destination. Only files that are new or changed since the last ' +
      'upload are sent, nothing is deleted at the destination, and nothing in this folder is changed.'),
    h('div', { class: 'toolbar' }, h('span', {}, 'What to send:'), what,
      h('span', { class: 'muted small-text' }, S.uploadWhat === 'fixed'
        ? (counts.fixed ? 'Corrected copies and the kept videos.' : 'Nothing has been written to _fixed yet: write the copies first (step 5 on the Overview).')
        : 'The files as they came from the camera, leaving out everything set aside.')),
    h('label', { class: 'toolbar', title: 'For a folder or drive. Files with the same name in different subfolders get the subfolder added to their name, so none replaces another.' },
      h('input', {
        type: 'checkbox', checked: !!S.dest.flat, disabled: busy(),
        onchange: async (e) => {
          try {
            await api('/api/option', { root: S.root, key: 'upload_flat', value: e.target.checked ? '1' : '0' });
          } catch (err) { toast(err.message); }
          loadDest();
        },
      }),
      h('span', {}, 'To a folder or drive: put every file in one folder, without subfolders'),
      h('span', { class: 'muted small-text' }, 'Kept for this folder. A set already sent one way is sent in full the other way.')));

  const upload = async (d) => {
    const p = d.progress[S.uploadWhat];
    const flat = S.dest.flat && d.kind === 'folder';
    if (await ask({
      title: `Upload to ${d.name}?`,
      body: `${plural(p.pending, 'file')} (${bytes(p.pending_bytes)}) will be sent` +
        (p.total > p.pending ? `; the other ${p.total - p.pending} are already there.` : '.') +
        (d.kind === 'gphotos' ? ' They go into an album named after this folder.'
          : flat ? ' They all go into one folder named after this one, without subfolders.' +
            (p.renamed ? ` ${plural(p.renamed, 'file')} sharing a name with another ${p.renamed === 1 ? 'gets its' : 'get their'} subfolder added to the name.` : '')
          : ' They go under a folder named after this one.'),
      ok: 'Upload',
    })) startJob('upload', { dest: d.id, what: S.uploadWhat, flat });
  };
  const test = async (d, button) => {
    button.disabled = true; button.textContent = 'Testing…';
    try {
      const r = await api('/api/destinations/test', { id: d.id });
      toast(r.ok ? `${d.name}: ${r.message}` : `${d.name}: ${r.message}`);
    } catch (e) { toast(e.message); }
    button.disabled = false; button.textContent = 'Test';
  };
  const connect = async (d) => {
    try {
      const { url } = await api('/api/destinations/connect', { id: d.id });
      window.open(url);   // opens in the browser, where Google asks for consent
      toast('Finish signing in to Google in the browser window that opened.');
      const poll = async () => {
        await loadDest();
        const now = S.dest.destinations.find((x) => x.id === d.id);
        if (now && now.signin && now.signin.state === 'waiting' && S.tab === 'upload') setTimeout(poll, 1500);
        else if (now && now.signin && now.signin.state === 'failed') toast(`Google: ${now.signin.message}`);
      };
      setTimeout(poll, 1500);
    } catch (e) { toast(e.message); }
  };
  const remove = async (d) => {
    if (await ask({
      title: `Remove ${d.name}?`,
      body: 'The destination and its stored keys are removed from this computer. Nothing already uploaded is touched.',
      ok: 'Remove', danger: true,
    })) {
      S.dest = await api(`/api/destinations/remove?${query({ root: S.root })}`, { id: d.id });
      render();
    }
  };

  const rows = S.dest.destinations.map((d) => {
    const p = (d.progress || {})[S.uploadWhat];
    const state = !p ? '' : !p.total ? 'Nothing to send yet.'
      : !p.pending ? `All ${plural(p.total, 'file')} are there${p.last ? ` (last sent ${new Date(p.last * 1000).toLocaleString([], { dateStyle: 'medium', timeStyle: 'short' })})` : ''}.`
      : p.pending === p.total ? `${plural(p.total, 'file')} to send (${bytes(p.pending_bytes)}).`
      : `${p.pending} of ${plural(p.total, 'file')} still to send (${bytes(p.pending_bytes)}).`;
    const ready = d.connected && p && p.pending > 0;
    const testBtn = h('button', { class: 'btn small', onclick: () => test(d, testBtn) }, 'Test');
    return h('tr', {},
      h('td', {}, h('b', {}, d.name), h('div', { class: 'muted small-text' }, `${S.dest.kinds[d.kind].label} · ${destSummary(d)}`),
        d.signin && d.signin.state === 'waiting' ? h('div', { class: 'small-text' }, 'Waiting for the sign-in in the browser…') : null,
        d.signin && d.signin.state === 'failed' ? h('div', { class: 'small-text update-error' }, d.signin.message) : null),
      h('td', { class: 'muted' }, state),
      h('td', {}, h('div', { class: 'editor-row' },
        d.kind === 'gphotos' ? h('button', { class: `btn small${d.connected ? '' : ' primary'}`, onclick: () => connect(d) },
          d.connected ? 'Connect again' : 'Connect to Google') : null,
        h('button', { class: `btn small${ready ? ' primary' : ''}`, disabled: !ready || busy(), onclick: () => upload(d) }, 'Upload'),
        testBtn,
        h('button', { class: 'btn small', onclick: () => editDest(d.kind, d) }, 'Change'),
        h('button', { class: 'btn small', onclick: () => remove(d) }, 'Remove'))));
  });
  const list = h('div', { class: 'card' }, h('h2', {}, 'Destinations'),
    rows.length ? h('table', {}, rows)
      : h('p', { class: 'muted' }, 'No destination yet. Add one below; it is set up once and then used for any folder.'),
    h('div', { class: 'toolbar dest-add' }, h('span', { class: 'muted' }, 'Add a destination:'),
      Object.entries(S.dest.kinds).map(([kind, spec]) =>
        h('button', { class: 'btn', onclick: () => editDest(kind, null) }, spec.label))));
  view.replaceChildren(intro, list);
}

// ---------------------------------------------------------------- wiring
window.addEventListener('keydown', (e) => {
  if (e.ctrlKey || e.altKey || e.metaKey) return;
  if (!$('help').hidden) {
    if (e.key === 'Escape') $('help').hidden = true;
    return;
  }
  if (!$('modal').hidden) {
    if (e.key === 'Escape') ($('modal-cancel').hidden ? $('modal-ok') : $('modal-cancel')).click();
    return;
  }
  // Typing in a box, or moving a slider by keyboard: the keys are theirs.
  const t = e.target;
  if (t && (t.tagName === 'TEXTAREA' || t.tagName === 'SELECT' || t.isContentEditable
    || (t.tagName === 'INPUT' && t.type !== 'checkbox' && t.type !== 'button'))) return;
  if (!$('viewer').hidden) {
    const k = e.key;
    if (k === 'Escape') closeViewer();
    else if (k === 'ArrowRight') viewerStep(1);
    else if (k === 'ArrowLeft') viewerStep(-1);
    else if (k === 'ArrowDown' || k === 'PageDown') viewerJump(1);
    else if (k === 'ArrowUp' || k === 'PageUp') viewerJump(-1);
    else if (k === 'Home') viewerEnd(false);
    else if (k === 'End') viewerEnd(true);
    else if (k === 'e' || k === 'E') viewerEdit();
    else if (k === 'i' || k === 'I') toggleViewerInfo();
    else if (k === 'w' || k === 'W') toggleViewerWhy();
    else if (k === 'k' || k === 'K') viewerRole('keeper');
    else if (k === 'x' || k === 'X') viewerRole('move');
    else if (k === 'Enter') viewerOk();
    else return;
    e.preventDefault();
    return;
  }
  if (S.tab === 'colour' && S.editing !== null) {
    // The editor: the arrow keys do what its Previous and Next buttons do.
    const press = (id) => { const b = $(id); if (b && !b.disabled) b.click(); };
    if (e.key === 'Escape') press('edit-back');   // saved and ticked as reviewed, like the button
    else if (e.key === 'ArrowRight') press('edit-next');
    else if (e.key === 'ArrowLeft') press('edit-prev');
    else return;
    e.preventDefault();
  }
});

// A slider let go of with the mouse gives the arrow keys back to the page,
// so they go on to the next photo rather than nudging the slider.
document.addEventListener('pointerup', (e) => {
  if (e.target && e.target.type === 'range') e.target.blur();
});

async function init() {
  $('add-folder').onclick = addFolder;
  $('import-card').onclick = () => importCard();
  $('across').onclick = showAcross;
  for (const b of $('tabs').children) b.onclick = () => setTab(b.dataset.tab);
  $('job-stop').onclick = () => S.job && S.job.id && api('/api/job/cancel', { id: S.job.id }).catch(() => {});
  $('job-close').onclick = () => { S.job = null; renderJob(); };
  $('viewer-close').onclick = closeViewer;
  $('view').addEventListener('wheel', () => { restoreToken += 1; }, { passive: true });
  $('viewer-info-btn').onclick = toggleViewerInfo;
  $('viewer-why-btn').onclick = toggleViewerWhy;
  $('how').onclick = () => showHelp();
  $('help').onclick = (e) => { if (e.target === $('help')) $('help').hidden = true; };
  $('viewer-keep').onclick = () => viewerRole('keeper');
  $('viewer-move').onclick = () => viewerRole('move');
  $('viewer-edit').onclick = viewerEdit;
  $('viewer-ok').onclick = viewerOk;
  $('viewer-prev').onclick = () => viewerStep(-1);
  $('viewer-next').onclick = () => viewerStep(1);
  $('viewer-stage').onclick = (e) => { if (e.target !== $('viewer-video')) $('viewer-stage').classList.toggle('zoom'); };

  const cfg = await window.host.config();
  S.base = `http://127.0.0.1:${cfg.port}`;
  S.token = cfg.token;
  $('version').textContent = `Version ${cfg.version} · runs on this computer`;
  S.version = cfg.version;
  $('about').onclick = showAbout;
  $('update-note').onclick = showAbout;
  window.host.onUpdate(setUpdate);
  window.host.update('get').then(setUpdate).catch(() => {});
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
