// Builds the Photo Focus installer:
//
//     node app/build.js            (after  node app/setup.js  has been run once)
//
// The installer carries everything the app needs, so the computer it is
// installed on needs no Python, Node, uv, exiftool or ffmpeg of its own:
//
//   engine/python   a self-contained Python with photofocus and its libraries
//   engine/tools    exiftool and ffmpeg
//   engine/models   the face models used to pick the best shot, and the pose model used to level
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

// The tar that comes with Windows reads zip files; the one from Git does not
// and takes "C:" for a remote computer, so it is named in full.
function winTar() {
  const own = path.join(process.env.SystemRoot || 'C:\Windows', 'System32', 'tar.exe');
  return fs.existsSync(own) ? own : 'tar';
}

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

// ffmpeg for the installer: the LGPL build published by the FFmpeg-Builds
// project, with the libraries it needs beside it. The ffmpeg on this computer's
// PATH is not used: it may be a build that cannot be passed on, or one whose
// program file does not run without the rest of its folder.
// The project publishes each day's builds twice: under the tag "latest" with steady names
// (ffmpeg-n9.1-latest-...), and as a dated release whose names carry the commit
// (ffmpeg-n9.1-7-gb19b76de55-...). Which of the two GitHub calls the latest release has
// changed before, so the "latest" tag is asked for by name and both spellings are known.
const FFMPEG_ASSET = /^ffmpeg-n[\d.]+-(latest|\d+-g[0-9a-f]+)-win64-lgpl-shared-[\d.]+\.zip$/;

async function bundleFfmpeg(dest) {
  const api = await fetch('https://api.github.com/repos/BtbN/FFmpeg-Builds/releases/tags/latest',
    { headers: { 'User-Agent': 'photofocus-build', Accept: 'application/vnd.github+json' } });
  if (!api.ok) fail(`could not list the ffmpeg builds (HTTP ${api.status}).`);
  const assets = (await api.json()).assets.filter((a) => FFMPEG_ASSET.test(a.name));
  // The newest release line: n9.1 before n8.1.
  const num = (a) => a.name.match(/-n([\d.]+)-/)[1].split('.').map(Number);
  assets.sort((a, b) => { const x = num(a), y = num(b); return (y[0] - x[0]) || ((y[1] || 0) - (x[1] || 0)); });
  const asset = assets[0];
  if (!asset || !/^sha256:/.test(asset.digest || '')) fail('no ffmpeg build with a checksum was found.');
  const sha = asset.digest.slice(7);

  const cache = path.join(home(), 'build-cache');
  fs.mkdirSync(cache, { recursive: true });
  const zip = path.join(cache, `${sha.slice(0, 16)}-${asset.name}`);
  const sum = (file) => require('crypto').createHash('sha256').update(fs.readFileSync(file)).digest('hex');
  if (!fs.existsSync(zip) || sum(zip) !== sha) {
    console.log(`   downloading ${asset.name} (${Math.round(asset.size / 1e6)} MB)`);
    const res = await fetch(asset.browser_download_url, { headers: { 'User-Agent': 'photofocus-build' } });
    if (!res.ok) fail(`could not download ffmpeg (HTTP ${res.status}).`);
    fs.writeFileSync(zip, Buffer.from(await res.arrayBuffer()));
    if (sum(zip) !== sha) { fs.unlinkSync(zip); fail('the ffmpeg download does not match its checksum.'); }
  }
  const out = path.join(cache, 'ffmpeg-unpacked');
  fs.rmSync(out, { recursive: true, force: true });
  fs.mkdirSync(out);
  run(winTar(), ['-xf', zip, '-C', out]);   // Windows ships a tar that reads zip files
  const exe = find(out, 'ffmpeg.exe');
  if (!exe) fail('the ffmpeg download did not contain ffmpeg.exe.');
  const bin = path.dirname(exe);
  fs.mkdirSync(dest, { recursive: true });
  for (const n of fs.readdirSync(bin)) {
    if (n === 'ffmpeg.exe' || /\.dll$/i.test(n)) fs.copyFileSync(path.join(bin, n), path.join(dest, n));
  }
  const licence = find(out, 'LICENSE.txt');
  if (licence) fs.copyFileSync(licence, path.join(dest, 'LICENSE.txt'));
  fs.rmSync(out, { recursive: true, force: true });
  return asset.name.replace(/\.zip$/, '');
}

// What is inside the installer besides photofocus itself, and under which terms.
function notices(ffmpegVersion, exiftoolDir) {
  return [
    'Photo Focus is released under the MIT licence (see LICENSE).',
    '',
    'The installed app also contains these separate programs and libraries, each',
    'under its own licence. They are run as they are, unmodified.',
    '',
    `ffmpeg (${ffmpegVersion})`,
    '  GNU Lesser General Public License 3. Built by the FFmpeg-Builds project:',
    '  https://github.com/BtbN/FFmpeg-Builds   Source: https://ffmpeg.org/',
    '  Licence text: engine/tools/ffmpeg/LICENSE.txt',
    '',
    `ExifTool (${path.basename(exiftoolDir)}) by Phil Harvey`,
    '  Same terms as Perl: the Artistic License or the GNU General Public License.',
    '  https://exiftool.org/',
    '',
    'Python and the Python libraries (Pillow, pillow-heif, ImageHash, NumPy, rawpy',
    'with LibRaw, OpenCV, MediaPipe, tqdm and what they depend on)',
    '  Each library\'s licence is in its folder under',
    '  engine/python/Lib/site-packages/<name>.dist-info/',
    '',
    'Models: YuNet (OpenCV Zoo, MIT) and the MediaPipe face and pose landmarkers (Apache 2.0).',
    '',
    'Electron and Chromium: see LICENSE.electron.txt and LICENSES.chromium.html',
    'in the app\'s folder.',
    '',
  ].join('\r\n');
}

async function main() {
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
  const ffmpegVersion = await bundleFfmpeg(path.join(tools, 'ffmpeg'));
  console.log(`   ${mb(size(tools))}`);

  // 3. The face models.
  console.log('== face models');
  const models = path.join(stage, 'models');
  fs.mkdirSync(models, { recursive: true });
  const cache = process.env.PHOTOFOCUS_MODELS || path.join(os.homedir(), '.cache', 'photofocus-models');
  const found = fs.existsSync(cache) ? fs.readdirSync(cache).filter((n) => /\.(onnx|task|tflite)$/.test(n)) : [];
  if (found.length < 4) fail(`the face and pose models were not found in ${cache}. Run  node app/setup.js  first.`);
  for (const n of found) fs.copyFileSync(path.join(cache, n), path.join(models, n));

  fs.copyFileSync(path.join(repo, 'LICENSE'), path.join(stage, 'LICENSE'));
  fs.writeFileSync(path.join(stage, 'THIRD-PARTY-NOTICES.txt'), notices(ffmpegVersion, path.dirname(exif)));

  // 4. The engine must work from the staged copy alone.
  console.log('== check');
  run(python, ['-m', 'photofocus', 'doctor'], {
    env: { ...process.env, PHOTOFOCUS_TOOLS: tools, PHOTOFOCUS_MODELS: models, PATH: process.env.SystemRoot + '\\System32' },
  });

  // 5. The installer.
  console.log('== installer');
  run('npx', ['electron-builder', '--win', 'nsis', '--publish', 'never'], { cwd: __dirname });
  const dist = path.join(__dirname, 'dist');
  const version = require('./package.json').version;
  const setup = fs.readdirSync(dist).find((n) => n === `PhotoFocus-Setup-${version}.exe`);
  console.log(`\nBuilt ${path.join(dist, setup || '')} (${setup ? mb(fs.statSync(path.join(dist, setup)).size) : 'missing'}).`);
}

main().catch((e) => fail(e.message));
