// Photo Focus desktop app: a window over the Python engine.
//
// The engine runs as a child process (python -m photofocus.server) listening on
// 127.0.0.1 only. This process starts it, hands the window its port and a
// one-time token, and provides the few things a web page cannot do itself:
// the folder picker and opening folders in Explorer.

const { app, BrowserWindow, dialog, ipcMain, shell } = require('electron');
const { spawn } = require('child_process');
const crypto = require('crypto');
const fs = require('fs');
const path = require('path');
const updates = require('./updates');

const repo = path.resolve(__dirname, '..');
const token = crypto.randomBytes(24).toString('hex');
let engine = null;
let port = null;
let win = null;

// The installed app carries its own engine (see build.js): a Python with
// photofocus in it, exiftool, ffmpeg and the face models, under resources/engine.
const bundled = app.isPackaged ? path.join(process.resourcesPath, 'engine') : null;

function findPython() {
  const candidates = [
    process.env.PHOTOFOCUS_PYTHON,
    bundled && path.join(bundled, 'python', 'python.exe'),
    bundled && path.join(bundled, 'python', 'bin', 'python3'),
    path.join(repo, '.venv', 'Scripts', 'python.exe'),
    path.join(repo, '.venv', 'bin', 'python'),
  ].filter(Boolean);
  return candidates.find((p) => fs.existsSync(p));
}

function engineEnv() {
  const env = {
    ...process.env,
    PHOTOFOCUS_TOKEN: token,
    PHOTOFOCUS_PARENT_PID: String(process.pid),   // the engine exits when this process does
    PYTHONUTF8: '1',
    PYTHONUNBUFFERED: '1',
  };
  if (bundled) {
    // Its own tools first; a RawTherapee the user installed is still found.
    env.PHOTOFOCUS_TOOLS = [path.join(bundled, 'tools'), process.env.PHOTOFOCUS_TOOLS].filter(Boolean).join(path.delimiter);
    env.PHOTOFOCUS_MODELS = path.join(bundled, 'models');
    env.PYTHONNOUSERSITE = '1';        // nothing from a Python the user may have
    delete env.PYTHONPATH;
    delete env.PYTHONHOME;
  }
  return env;
}

function startEngine() {
  return new Promise((resolve, reject) => {
    const python = findPython();
    if (!python) {
      reject(new Error(
        'No Python environment found for the engine.\n\n' +
        `Expected ${path.join(repo, '.venv')} (see "Desktop app" in README.md), ` +
        'or set PHOTOFOCUS_PYTHON to a python.exe that has photofocus installed.'));
      return;
    }
    engine = spawn(python, ['-m', 'photofocus.server'], {
      cwd: bundled || repo,
      windowsHide: true,
      stdio: ['ignore', 'pipe', 'pipe'],
      env: engineEnv(),
    });
    let out = '';
    let err = '';
    engine.stdout.on('data', (chunk) => {
      if (port) return;
      out += chunk;
      const m = out.match(/PORT=(\d+)/);
      if (m) { port = Number(m[1]); resolve(port); }
    });
    engine.stderr.on('data', (chunk) => {
      // The face models print start-up chatter here ("INFO: [file.cc:36] ..."); it is
      // no longer silenced in the engine (see faces._QuietStderr), and must not
      // push a real error out of what the dialog below shows.
      const said = String(chunk).split(/\r?\n/).filter((l) => !/^(INFO|WARNING): \[[\w.]+:\d+\]/.test(l)).join('\n');
      err = (err + said).slice(-4000);
      process.stderr.write(chunk);
    });
    engine.on('error', reject);
    engine.on('exit', (code) => {
      const wasRunning = port !== null;
      engine = null;
      if (!wasRunning) {
        reject(new Error(`The engine stopped while starting (exit code ${code}).\n\n${err}`));
      } else if (!app.isQuitting) {
        dialog.showErrorBox('Photo Focus', `The engine stopped unexpectedly (exit code ${code}).\n\n${err}`);
        app.quit();
      }
    });
  });
}

function createWindow() {
  win = new BrowserWindow({
    width: 1440,
    height: 920,
    minWidth: 960,
    minHeight: 600,
    backgroundColor: '#15171a',
    autoHideMenuBar: true,
    title: 'Photo Focus',
    icon: path.join(__dirname, 'resources', 'icon.png'),
    webPreferences: {
      preload: path.join(__dirname, 'preload.js'),
      // A session that lives in memory only: no cache of thumbnails or anything
      // else about a photo folder is left on disk when the app closes.
      partition: 'photofocus-in-memory',
      contextIsolation: true,
      nodeIntegration: false,
      sandbox: true,
    },
  });
  // The page is local and never navigates; anything else opens in the browser.
  win.webContents.setWindowOpenHandler(({ url }) => {
    if (/^https?:\/\//.test(url)) shell.openExternal(url);
    return { action: 'deny' };
  });
  win.webContents.on('will-navigate', (e) => e.preventDefault());
  win.loadFile(path.join(__dirname, 'renderer', 'index.html'));
}

// A folder given on the command line (or dropped on the launcher) opens at start.
function folderArgument() {
  const given = process.argv.slice(1).filter((a) => !a.startsWith('-'));
  return given.reverse().find((a) => {
    try {
      return path.resolve(a) !== __dirname && fs.statSync(a).isDirectory();
    } catch (e) { return false; }
  }) || null;
}

ipcMain.handle('config', () => ({
  port, token, version: app.getVersion(),
  openFolder: folderArgument() && path.resolve(folderArgument()),
}));

// Updates: 'get' reads the state; 'check', 'download', 'install', 'auto-on' and
// 'auto-off' act on it. Changes are pushed to the window as 'update-state'.
ipcMain.handle('update', (_e, action) => updates.act(String(action || 'get')));

ipcMain.handle('pick-folder', async (_e, title) => {
  const res = await dialog.showOpenDialog(win, {
    title: typeof title === 'string' && title ? title : 'Choose a folder of photos',
    properties: ['openDirectory', 'createDirectory'],
  });
  return res.canceled ? null : res.filePaths[0];
});

// Where to write a file (`save`), or which file to read: for a folder's looks.
ipcMain.handle('pick-file', async (_e, opts) => {
  const o = opts && typeof opts === 'object' ? opts : {};
  const common = {
    title: typeof o.title === 'string' ? o.title : 'Choose a file',
    filters: [{ name: typeof o.kind === 'string' ? o.kind : 'Files', extensions: ['json'] }],
  };
  if (o.save) {
    const res = await dialog.showSaveDialog(win, { ...common,
      defaultPath: typeof o.name === 'string' ? path.join(app.getPath('documents'), path.basename(o.name)) : undefined });
    return res.canceled ? null : res.filePath;
  }
  const res = await dialog.showOpenDialog(win, { ...common, properties: ['openFile'] });
  return res.canceled ? null : res.filePaths[0];
});

ipcMain.handle('open-folder', async (_e, target) => {
  if (typeof target !== 'string' || !fs.existsSync(target)) return false;
  if (fs.statSync(target).isDirectory()) return (await shell.openPath(target)) === '';
  shell.showItemInFolder(target);
  return true;
});

// Development aid: PHOTOFOCUS_SHOTS names a JSON file of [{name, js, wait}]
// steps; each runs `js` in the window, waits, and saves a screenshot.
async function runShots() {
  const steps = JSON.parse(fs.readFileSync(process.env.PHOTOFOCUS_SHOTS, 'utf8'));
  const dir = process.env.PHOTOFOCUS_SHOT_DIR || path.dirname(process.env.PHOTOFOCUS_SHOTS);
  const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
  await sleep(1500);
  for (const step of steps) {
    try {
      if (step.js) {
        const r = await Promise.race([win.webContents.executeJavaScript(step.js, true),
          new Promise((_, no) => setTimeout(() => no(new Error('the page did not answer in 10 minutes')), 600000))]);
        if (r !== undefined) console.log(`[${step.name}]`, JSON.stringify(r));
      }
    } catch (e) {
      console.log(`[${step.name}] error: ${e.message}`);
    }
    await sleep(step.wait || 800);
    if (step.name) {
      // Capturing fails while the screen is locked or off (UnknownVizError):
      // say so and go on, so the steps still run and print their results.
      try {
        // ... or never answers (seen once, with the window covered): give it 15 seconds.
        const image = await Promise.race([win.webContents.capturePage(),
          new Promise((_, no) => setTimeout(() => no(new Error('the capture did not answer')), 15000))]);
        fs.writeFileSync(path.join(dir, `${step.name}.png`), image.toPNG());
      } catch (e) {
        console.log(`[${step.name}] no screenshot: ${e.message}`);
      }
    }
  }
  app.quit();
}

app.on('before-quit', () => {
  app.isQuitting = true;
  if (engine) engine.kill();
});
app.on('window-all-closed', () => app.quit());

// The window's session lives in memory, so nothing about a photo folder is
// written to the app's profile folder. Versions before that did cache
// thumbnails there (and under the tool's earlier name): clear those out.
async function clearOldTraces() {
  const { session } = require('electron');
  try {
    await session.defaultSession.clearCache();
    await session.defaultSession.clearStorageData();
    fs.rmSync(path.join(app.getPath('appData'), 'Photo Dedup'), { recursive: true, force: true });
  } catch (e) { /* in use or already gone: nothing to do */ }
}

// One copy at a time. Two copies would each run an engine on the same folders,
// and an update cannot replace the files of a copy that is still open. Starting
// the app again brings the open window forward instead. (Not for the screenshot
// runs used in development, which must work beside an open app.)
const only = process.env.PHOTOFOCUS_SHOTS ? true : app.requestSingleInstanceLock();
if (!only) app.quit();
app.on('second-instance', () => {
  if (!win || win.isDestroyed()) return;
  if (win.isMinimized()) win.restore();
  win.show();
  win.focus();
});

app.whenReady().then(async () => {
  if (!only) return;
  await clearOldTraces();
  try {
    await startEngine();
  } catch (e) {
    dialog.showErrorBox('Photo Focus could not start', e.message);
    app.quit();
    return;
  }
  createWindow();
  updates.start((state) => { if (win && !win.isDestroyed()) win.webContents.send('update-state', state); });
  if (process.env.PHOTOFOCUS_SHOTS) {
    win.webContents.on('console-message', (e) => console.log('[page]', e.message));
    win.webContents.once('did-finish-load', runShots);
  }
});
