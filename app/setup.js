// One-time setup for Photo Focus on Windows, macOS or Linux:
//
//     node app/setup.js
//
// Sets up the Python engine, exiftool, the face models and Electron. Safe to run
// again; it only does what is still missing. Needs uv (https://docs.astral.sh/uv/)
// and ffmpeg on PATH.

const { spawnSync } = require('child_process');
const fs = require('fs');
const os = require('os');
const path = require('path');

const repo = path.resolve(__dirname, '..');
const win = process.platform === 'win32';
const python = path.join(repo, '.venv', win ? 'Scripts' : 'bin', win ? 'python.exe' : 'python');

// The tar that comes with Windows reads zip files; the one from Git does not
// and takes "C:" for a remote computer, so it is named in full.
function winTar() {
  const own = path.join(process.env.SystemRoot || 'C:\Windows', 'System32', 'tar.exe');
  return fs.existsSync(own) ? own : 'tar';
}

function fail(message) {
  console.error(`\nSetup stopped: ${message}`);
  process.exit(1);
}

function run(cmd, args, opts = {}) {
  // npm is a script on Windows, so it needs the shell (as one command line);
  // everything else is started directly.
  const res = win && cmd === 'npm'
    ? spawnSync(`npm ${args.join(' ')}`, { stdio: 'inherit', shell: true, ...opts })
    : spawnSync(cmd, args, { stdio: 'inherit', ...opts });
  if (res.error || res.status !== 0) fail(`${cmd} ${args.join(' ')} failed.`);
}

function onPath(tool) {
  return spawnSync(win ? 'where' : 'which', [tool], { stdio: 'ignore' }).status === 0;
}

function find(dir, name) {
  if (!fs.existsSync(dir)) return null;
  for (const entry of fs.readdirSync(dir, { withFileTypes: true })) {
    const full = path.join(dir, entry.name);
    if (entry.isFile() && entry.name === name) return full;
    if (entry.isDirectory()) {
      const hit = find(full, name);
      if (hit) return hit;
    }
  }
  return null;
}

// Where the engine looks for its own state and tools (photofocus/runtime.py).
function home() {
  if (process.env.PHOTOFOCUS_HOME) return process.env.PHOTOFOCUS_HOME;
  return win && process.env.LOCALAPPDATA
    ? path.join(process.env.LOCALAPPDATA, 'photofocus')
    : path.join(os.homedir(), '.photofocus');
}

async function installExiftoolWindows() {
  const tools = path.join(home(), 'tools');
  if (find(tools, 'exiftool.exe')) return;
  fs.mkdirSync(tools, { recursive: true });
  const version = (await (await fetch('https://exiftool.org/ver.txt')).text()).trim();
  console.log(`Downloading exiftool ${version}...`);
  const res = await fetch(`https://sourceforge.net/projects/exiftool/files/exiftool-${version}_64.zip/download`);
  if (!res.ok) fail(`could not download exiftool (HTTP ${res.status}).`);
  const zip = path.join(tools, 'exiftool.zip');
  fs.writeFileSync(zip, Buffer.from(await res.arrayBuffer()));
  run(winTar(), ['-xf', zip, '-C', tools]);   // Windows ships a tar that reads zip files
  fs.unlinkSync(zip);
  // The download is named so that double-clicking it waits for a key; the plain name does not.
  const packed = find(tools, 'exiftool(-k).exe');
  if (!packed) fail('the exiftool download did not contain exiftool(-k).exe.');
  fs.renameSync(packed, path.join(path.dirname(packed), 'exiftool.exe'));
}

async function main() {
  if (!onPath('uv')) fail('uv is not on PATH. Install it from https://docs.astral.sh/uv/ and run this again.');
  if (!onPath('ffmpeg')) {
    fail('ffmpeg is not on PATH. Install it (Windows: winget install ffmpeg; ' +
      'macOS: brew install ffmpeg; Linux: your package manager) and run this again.');
  }

  // 1. The engine. Python 3.12: every dependency has a ready-made build for it.
  console.log('== Python engine');
  if (!fs.existsSync(python)) run('uv', ['venv', '--python', '3.12', path.join(repo, '.venv')]);
  run('uv', ['pip', 'install', '--python', python, '-e', repo]);

  // 2. exiftool. On Windows it goes into the app's own tools folder; elsewhere
  //    the system package is the right one.
  console.log('== exiftool');
  if (win) await installExiftoolWindows();
  else if (!onPath('exiftool')) {
    fail('exiftool is not on PATH. Install it (macOS: brew install exiftool; ' +
      'Debian/Ubuntu: sudo apt install libimage-exiftool-perl) and run this again.');
  }

  // 3. The face models used to pick the best shot and the pose model used to
  //    level, so both work offline.
  console.log('== face models');
  run(python, ['-c', 'from photofocus import faces; [faces._model_path(n) for n in faces._MODELS]']);

  // 4. Electron.
  console.log('== Electron');
  run('npm', ['install'], { cwd: __dirname });
  if (!fs.existsSync(path.join(__dirname, 'node_modules', 'electron', 'path.txt'))) {
    run(process.execPath, [path.join(__dirname, 'node_modules', 'electron', 'install.js')]);
  }

  // 5. Check the engine can see everything it needs.
  console.log('== check');
  run(python, ['-m', 'photofocus', 'doctor']);
  console.log(`\nReady. Start the app with ${win ? 'photofocus-app.cmd' : './photofocus-app.sh'}.`);
}

main().catch((e) => fail(e.message));
