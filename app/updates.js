// Updates for the installed app.
//
// New versions are published as releases on GitHub. The installed app asks
// GitHub which version is the newest; nothing about the computer or its photos
// is sent, only that request. A newer version is offered, never forced: it is
// downloaded when the user says so and installed when the app restarts.
//
// The one thing kept between runs is whether to check at start, in
// settings.json in the app's own profile folder. It says nothing about any
// photo folder.

const { app } = require('electron');
const fs = require('fs');
const path = require('path');

const settingsFile = () => path.join(app.getPath('userData'), 'settings.json');

function readSettings() {
  try { return JSON.parse(fs.readFileSync(settingsFile(), 'utf8')); } catch (e) { return {}; }
}

function writeSettings(change) {
  const next = { ...readSettings(), ...change };
  try {
    fs.mkdirSync(path.dirname(settingsFile()), { recursive: true });
    fs.writeFileSync(settingsFile(), JSON.stringify(next, null, 2));
  } catch (e) { /* a setting that cannot be saved is asked again next time */ }
  return next;
}

// state: off      not the installed app (run from source): nothing to update
//        idle     not checked yet
//        checking
//        current  this is the newest version
//        available / downloading / ready   a newer version, on its way in
//        error
const status = {
  state: 'idle', version: null, percent: 0, message: '', checked: null,
  auto: readSettings().checkForUpdates !== false,
};

let updater = null;
let notify = () => {};

function set(change) {
  Object.assign(status, change);
  notify({ ...status });
}

function plain(error) {
  const text = String((error && error.message) || error || '');
  if (/ENOTFOUND|ECONNREFUSED|ETIMEDOUT|ERR_INTERNET_DISCONNECTED|ERR_NAME_NOT_RESOLVED|ERR_NETWORK/i.test(text)) {
    return 'Could not reach GitHub. Check the internet connection and try again.';
  }
  if (/404|latest\.yml|No published versions/i.test(text)) return 'No published version was found.';
  if (/sha512|checksum/i.test(text)) return 'The download was damaged on the way and was thrown away. Try again.';
  return text.split('\n')[0].slice(0, 200) || 'The update could not be checked.';
}

function start(send) {
  notify = send;
  if (!app.isPackaged && !process.env.PHOTOFOCUS_UPDATE_TEST) {
    status.state = 'off';
    return;
  }
  try {
    updater = require('electron-updater').autoUpdater;
  } catch (e) {
    status.state = 'off';
    return;
  }
  updater.autoDownload = false;            // 250 MB: only when asked
  updater.autoInstallOnAppQuit = true;     // a downloaded update goes in when the app closes
  updater.allowPrerelease = false;
  if (process.env.PHOTOFOCUS_UPDATE_TEST) updater.forceDevUpdateConfig = true;
  updater.on('checking-for-update', () => set({ state: 'checking', message: '' }));
  updater.on('update-available', (info) => set({ state: 'available', version: info.version, checked: Date.now() }));
  updater.on('update-not-available', () => set({ state: 'current', version: null, checked: Date.now() }));
  updater.on('download-progress', (p) => set({ state: 'downloading', percent: Math.round(p.percent || 0) }));
  updater.on('update-downloaded', (info) => set({ state: 'ready', version: info.version, percent: 100 }));
  updater.on('error', (e) => set({ state: 'error', message: plain(e) }));
  if (status.auto) setTimeout(check, 4000);   // after the window is up
}

async function check() {
  if (!updater || status.state === 'checking' || status.state === 'downloading' || status.state === 'ready') return;
  try { await updater.checkForUpdates(); } catch (e) { set({ state: 'error', message: plain(e) }); }
}

async function download() {
  if (!updater || status.state !== 'available') return;
  set({ state: 'downloading', percent: 0 });
  try { await updater.downloadUpdate(); } catch (e) { set({ state: 'error', message: plain(e) }); }
}

function install() {
  if (!updater || status.state !== 'ready') return;
  app.isQuitting = true;
  // Not silently: the installer shows its progress bar, since unpacking takes a
  // minute and an app that vanishes with nothing on screen looks broken. The new
  // version starts by itself afterwards.
  updater.quitAndInstall(false, true);
}

function act(action) {
  if (action === 'check') check();
  else if (action === 'download') download();
  else if (action === 'install') install();
  else if (action === 'auto-on' || action === 'auto-off') {
    set({ auto: writeSettings({ checkForUpdates: action === 'auto-on' }).checkForUpdates });
  }
  return { ...status };
}

module.exports = { start, act };
