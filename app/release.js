// Publishes a version of Photo Focus:
//
//     node app/release.js 0.4.0        set the version, build, publish
//     node app/release.js              publish the version already in the files
//
// It writes the version into the three places that carry it, commits and pushes
// that change, builds the installer (app/build.js) and creates the release
// "v<version>" on GitHub with the installer and the two small files the
// installed app reads to update itself (latest.yml and the block map).
// Installed copies then offer the new version the next time they start.
//
// Needs the GitHub CLI (gh), signed in with rights to the repository.
//   --notes "text"   what changed, shown on the release page (default: the
//                    list of commits since the last release)
//   --no-build       publish what is already in app/dist

const { spawnSync } = require('child_process');
const fs = require('fs');
const path = require('path');

const repo = path.resolve(__dirname, '..');
const dist = path.join(__dirname, 'dist');

function fail(message) {
  console.error(`\nRelease stopped: ${message}`);
  process.exit(1);
}

function out(cmd, args, allowFail) {
  const res = spawnSync(cmd, args, { cwd: repo, encoding: 'utf8' });
  if (res.error) fail(`${cmd} could not be run: ${res.error.message}`);
  if (res.status !== 0 && !allowFail) fail(`${cmd} ${args.join(' ')}\n${res.stderr || res.stdout}`);
  return { ok: res.status === 0, text: (res.stdout || '').trim() };
}

function run(cmd, args) {
  const res = spawnSync(cmd, args, { cwd: repo, stdio: 'inherit' });
  if (res.error || res.status !== 0) fail(`${cmd} ${args.join(' ')} failed.`);
}

// The version is written in three files; they must always agree.
const FILES = [
  [path.join(__dirname, 'package.json'), /("version":\s*")([^"]+)(")/],
  [path.join(repo, 'pyproject.toml'), /(\nversion\s*=\s*")([^"]+)(")/],
  [path.join(repo, 'photofocus', '__init__.py'), /(__version__\s*=\s*")([^"]+)(")/],
];

function versions() {
  return FILES.map(([file, re]) => {
    const m = fs.readFileSync(file, 'utf8').match(re);
    if (!m) fail(`no version found in ${file}`);
    return m[2];
  });
}

function setVersion(v) {
  for (const [file, re] of FILES) {
    fs.writeFileSync(file, fs.readFileSync(file, 'utf8').replace(re, `$1${v}$3`));
  }
  // The lock file names the app's own version twice, at its top.
  const lock = path.join(__dirname, 'package-lock.json');
  const data = JSON.parse(fs.readFileSync(lock, 'utf8'));
  data.version = v;
  if (data.packages && data.packages['']) data.packages[''].version = v;
  fs.writeFileSync(lock, JSON.stringify(data, null, 2) + '\n');
}

const newer = (a, b) => {
  const x = a.split('.').map(Number), y = b.split('.').map(Number);
  for (let i = 0; i < 3; i++) if ((x[i] || 0) !== (y[i] || 0)) return (x[i] || 0) > (y[i] || 0);
  return false;
};

function main() {
  const args = process.argv.slice(2);
  const flag = (name) => args.includes(name);
  const notesAt = args.indexOf('--notes');
  const notes = notesAt >= 0 ? args[notesAt + 1] : null;
  const wanted = args.find((a, i) => /^\d+\.\d+\.\d+$/.test(a) && i !== notesAt + 1);

  if (out('git', ['rev-parse', '--abbrev-ref', 'HEAD']).text !== 'main') fail('releases are made from the main branch.');
  if (out('git', ['status', '--porcelain']).text) fail('there are changes that are not committed. Commit them first.');
  if (!out('gh', ['auth', 'status'], true).ok) fail('the GitHub CLI is not signed in. Run  gh auth login.');

  const last = out('gh', ['release', 'list', '--limit', '1', '--exclude-drafts', '--json', 'tagName', '--jq', '.[0].tagName // ""']).text;

  if (wanted && wanted !== versions()[0]) {
    if (last && !newer(wanted, last.replace(/^v/, ''))) fail(`${wanted} is not newer than the last release, ${last}.`);
    setVersion(wanted);
    run('git', ['commit', '-am', `Version ${wanted}`]);
  }
  const all = versions();
  if (new Set(all).size !== 1) fail(`the version differs between files: ${all.join(', ')}. Run with the version to set, e.g.  node app/release.js 0.4.0`);
  const version = all[0];
  const tag = `v${version}`;
  if (last && !newer(version, last.replace(/^v/, ''))) {
    fail(`version ${version} is not newer than the last release, ${last}. Installed copies would not see it.\nGive the new version:  node app/release.js <version>`);
  }
  if (out('gh', ['release', 'view', tag], true).ok) fail(`release ${tag} already exists.`);

  run('git', ['push', 'origin', 'main']);
  out('git', ['fetch', 'origin', 'main']);
  if (out('git', ['rev-parse', 'HEAD']).text !== out('git', ['rev-parse', 'origin/main']).text) {
    fail('this copy and GitHub are not at the same commit. Pull or push first.');
  }

  if (!flag('--no-build')) run('node', [path.join(__dirname, 'build.js')]);

  const setup = path.join(dist, `PhotoFocus-Setup-${version}.exe`);
  const files = [setup, `${setup}.blockmap`, path.join(dist, 'latest.yml')];
  for (const f of files) if (!fs.existsSync(f)) fail(`${f} is missing. Build first (leave out --no-build).`);
  const yml = fs.readFileSync(files[2], 'utf8');
  if (!yml.includes(`version: ${version}`) || !yml.includes(path.basename(setup))) {
    fail(`app/dist/latest.yml does not describe version ${version}. Build again (leave out --no-build).`);
  }

  console.log(`\n== publishing ${tag}`);
  run('gh', ['release', 'create', tag, ...files, '--target', 'main', '--title', `Photo Focus ${version}`,
    ...(notes ? ['--notes', notes] : ['--generate-notes'])]);
  console.log(`\nPublished. ${out('gh', ['release', 'view', tag, '--json', 'url', '--jq', '.url']).text}`);
}

main();
