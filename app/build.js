// Builds the Photo Focus installer:
//
//     node app/build.js            (after  node app/setup.js  has been run once)
//
// The installer carries everything the app needs, so the computer it is
// installed on needs no Python, Node, uv, exiftool or ffmpeg of its own:
//
//   engine/python   a self-contained Python with photofocus and its libraries
//   engine/tools    exiftool and ffmpeg
//   engine/models   the face models used to pick the best shot
//
// It is assembled under app/build/engine and packed by electron-builder into
// app/dist. Windows only for now; the layout is the same for other platforms.

const { spawnSync } = require('child_process');
const fs = require('fs');
const os = require('os');
const path = require('path');

const repo = path.resolve(__dirname, '..');
const win = process.platform === 'win32';
const stage = path.join(__dirname, 'build', 'engine');

function fail(message) {
  console.error(`\nBuild stopped: ${message}`);
  process.exit(1);
}

function run(cmd, args, opts = {}) {
  const res = win && (cmd === 'npm' || cmd === 'npx')
    ? spawnSync(`${cmd} ${args.join(' ')}`, { stdio: 'inherit', shell: true, ...opts })
    : spawnSync(cmd, args, { stdio: 'inherit', ...opts });
  if (res.error || res.status !== 0) fail(`${cmd} ${args.join(' ')} failed.`);
}

function capture(cmd, args) {
  const res = spawnSync(cmd, args, { encoding: 'utf8' });
  if (res.error || res.status !== 0) fail(`${cmd} ${args.join(' ')} failed.\n${res.stderr || ''}`);
  return res.stdout.trim();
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

function size(dir) {
  let n = 0;
  for (const entry of fs.readdirSync(dir, { withFileTypes: true })) {
    const full = path.join(dir, entry.name);
    n += entry.isDirectory() ? size(full) : fs.statSync(full).size;
  }
  return n;
}

function prune(dir, names) {
  for (const entry of fs.readdirSync(dir, { withFileTypes: true })) {
    const full = path.join(dir, entry.name);
    if (!entry.isDirectory()) continue;
    if (names.has(entry.name)) fs.rmSync(full, { recursive: true, force: true });
    else prune(full, names);
  }
}

function home() {
  if (process.env.PHOTOFOCUS_HOME) return process.env.PHOTOFOCUS_HOME;
  return win && process.env.LOCALAPPDATA
    ? path.join(process.env.LOCALAPPDATA, 'photofocus')
    : path.join(os.homedir(), '.photofocus');
}

function main() {
  if (!win) fail('only the Windows installer is built so far.');
  const mb = (n) => `${Math.round(n / 1e6)} MB`;

  // 1. A Python of its own. uv's Pythons are self-contained and can be moved,
  //    so a copy of one, with the libraries installed into it, is the runtime.
  console.log('== Python runtime');
  fs.rmSync(stage, { recursive: true, force: true });
  fs.mkdirSync(stage, { recursive: true });
  run('uv', ['python', 'install', '3.12']);
  // Asked from outside the project, so the project's own .venv is not the answer;
  // base_prefix is the real installation even if a virtual environment is found.
  const managed = spawnSync('uv', ['python', 'find', '--managed-python', '3.12'], { encoding: 'utf8', cwd: os.tmpdir() });
  if (managed.status !== 0) fail(`uv could not find a managed Python 3.12.\n${managed.stderr || ''}`);
  const pyHome = capture(managed.stdout.trim(), ['-c', 'import sys; print(sys.base_prefix)']);
  if (!fs.existsSync(path.join(pyHome, 'Lib'))) fail(`unexpected Python layout at ${pyHome}`);
  const py = path.join(stage, 'python');
  // uv reaches its Pythons through a link; copy the real files, not the link.
  fs.cpSync(fs.realpathSync(pyHome), py, { recursive: true, dereference: true });
  const python = path.join(py, 'python.exe');
  // Start from the bare runtime, whatever had been installed into the original.
  fs.rmSync(path.join(py, 'Lib', 'site-packages'), { recursive: true, force: true });
  fs.mkdirSync(path.join(py, 'Lib', 'site-packages'));

  console.log('== photofocus and its libraries');
  run('uv', ['pip', 'install', '--python', python, '--break-system-packages', '--no-cache', repo]);
  prune(py, new Set(['__pycache__', 'tests', 'test', 'idlelib', 'tkinter', 'turtledemo', 'ensurepip']));
  fs.rmSync(path.join(py, 'tcl'), { recursive: true, force: true });
  run(python, ['-c', 'import photofocus.server, photofocus.fix, photofocus.faces, cv2, mediapipe, rawpy, pillow_heif; print("engine imports fine")']);
  console.log(`   ${mb(size(py))}`);

  // 2. exiftool and ffmpeg.
  console.log('== exiftool and ffmpeg');
  const tools = path.join(stage, 'tools');
  fs.mkdirSync(tools, { recursive: true });
  const exif = find(path.join(home(), 'tools'), 'exiftool.exe');
  if (!exif) fail('exiftool was not found. Run  node app/setup.js  first.');
  fs.cpSync(path.dirname(exif), path.join(tools, 'exiftool'), { recursive: true });
  const ffmpeg = capture('where', ['ffmpeg']).split(/\r?\n/)[0];
  fs.copyFileSync(ffmpeg, path.join(tools, 'ffmpeg.exe'));
  console.log(`   ${mb(size(tools))}`);

  // 3. The face models.
  console.log('== face models');
  const models = path.join(stage, 'models');
  fs.mkdirSync(models, { recursive: true });
  const cache = process.env.PHOTOFOCUS_MODELS || path.join(os.homedir(), '.cache', 'photofocus-models');
  const found = fs.existsSync(cache) ? fs.readdirSync(cache).filter((n) => /\.(onnx|task)$/.test(n)) : [];
  if (found.length < 2) fail(`the face models were not found in ${cache}. Run  node app/setup.js  first.`);
  for (const n of found) fs.copyFileSync(path.join(cache, n), path.join(models, n));

  // 4. The engine must work from the staged copy alone.
  console.log('== check');
  run(python, ['-m', 'photofocus', 'doctor'], {
    env: { ...process.env, PHOTOFOCUS_TOOLS: tools, PHOTOFOCUS_MODELS: models, PATH: process.env.SystemRoot + '\\System32' },
  });

  // 5. The installer.
  console.log('== installer');
  run('npx', ['electron-builder', '--win', 'nsis', '--publish', 'never'], { cwd: __dirname });
  const dist = path.join(__dirname, 'dist');
  const setup = fs.readdirSync(dist).find((n) => /Setup.*\.exe$/.test(n));
  console.log(`\nBuilt ${path.join(dist, setup || '')} (${setup ? mb(fs.statSync(path.join(dist, setup)).size) : 'missing'}).`);
}

main();
