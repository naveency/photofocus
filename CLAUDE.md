# photofocus: notes for Claude

Photo Focus is a desktop app (Electron window over a Python engine) that cleans
up a folder of photos: finds duplicates, picks the best shot, organises and
renames, writes colour-corrected copies, uploads. README.md describes it for
users; PLAN.md is the working record: what is decided, what is done (with the
measurements it was judged by, and what was *not* tried), and what is open.
Read PLAN.md before starting anything, and add to it when you finish something.

## Rules the owner has set

- **The app is the only interface.** The owner is a photographer, not someone
  who types commands. A feature is done only when it can be used in the desktop
  app (`app/renderer/`); a command-line-only feature does not exist for them.
  Do not hand them commands as the way to use something. Helper programs
  (exiftool, ffmpeg, RawTherapee) are fetched and run by the app.
- **Folder-contained, nothing remembered.** All state about a photo folder
  lives in that folder's `.photofocus/` (the index is `.photofocus/index.db`).
  The app keeps no list of folders or cache elsewhere. Choices made in the app
  for a folder go in the index (`options` table), not in a per-user store.
  (Upload destinations belong to the app instead, as they are not about any
  folder; what was uploaded from a folder is recorded in that folder. Looks
  are kept in the folder and go to another by export and import: the owner
  decided that on 2026-12-02.)
- **Originals are never modified or deleted.** Files are only moved within the
  folder (`_dupes`, `_rejected`), undoably; corrected copies go to `_fixed`.
- **Test photos are private and never committed.** The owner's real photos
  live outside the repository (on the first machine: `Downloads\test`, 96
  Canon CR3 files and 2 videos from an EOS R and an EOS R6 Mark III, and
  `Downloads\krc`, 193 event JPEGs). Ask where they are on this machine if
  they are not there. Never add them, copies, crops or screenshots showing
  them to the repository or publish them anywhere. Work on copies in a
  scratch folder and delete the copies when done, so the real folders never
  get a `.photofocus`, `_fixed` or `_dupes`.
- **Test each change through the app, on a representative set.** Copy the 16
  representative CR3 files to a scratch folder, start from no `.photofocus`
  and no `_fixed`, and drive the app through the whole flow (open, scan,
  choose RAW source, Edit, write copies). Look at the screenshots, not only
  the logs. The whole flow catches what a function test misses, and 16 photos
  keep a run short. The set (both cameras, ISO 100 to 12800, upright and
  level, groups, eyes closed, exposure compensation, slow shutter, a blown
  window):
  `179A1232 179A1238 179A1240 179A1245 179A1253 179A1261 179A1266 7C2A1282
  7C2A1280 7C2A1305 7C2A1343 7C2A1346 7C2A1348 7C2A1354 7C2A1295 7C2A1293`
- **Commit, push and release only when asked.** Report what was measured and
  what was not; PLAN.md entries follow the same habit.

## Setting up a new machine

Needs git, Node.js, [uv](https://docs.astral.sh/uv/), ffmpeg on PATH, and the
GitHub CLI (`gh`, signed in) for releases. Then once, from the repository root:

```
node app/setup.js
```

It creates `.venv` (Python 3.12), fetches exiftool into
`%LOCALAPPDATA%\photofocus\tools`, downloads the face and pose models, installs
Electron and ends with a check. Start the app from source with
`photofocus-app.cmd`.

RawTherapee is not set up by that: open a folder with RAW files in the app and,
on the Overview under "Write corrected copies", choose a RAW source that uses
sensor data. The app downloads it (116 MB, checked against a SHA-256) into the
same tools folder. The scripts in `dev/` and the app runs below need it for
anything on the RawTherapee route.

## Where things are

- `photofocus/`: the engine. `server.py` is the local HTTP API the app talks
  to; `jobs.py` runs long work (scan, fix, tiff, ...) with progress and stop;
  `db.py` is the index's schema. Stages of a scan: `ingest`, `metadata`,
  `hashing`, `perceptual`, `neardup`, `settings`, `pick` (faces via
  `faces.py`), `cull`, `scenes`. `parallel.py` runs per-file work on every
  core. `fix.py` writes the corrected copies and decides how each RAW becomes
  a picture; `rawengine.py` drives RawTherapee; `adjust.py` holds the hand
  adjustments (8-bit and 16-bit); `auto.py` is auto adjust; `looks.py` is
  looks and sync (named sets of adjustments given to many photos); `level.py`
  leveling; `hdr.py` keeps an iPhone photo's HDR on its corrected copy;
  `upload.py` and friends the Upload tab. `review.py` keeps what the user has
  reviewed (per photo, never per group) and where they were, for picking a
  folder up again. `explain.py` turns the
  reasons each stage records (table `reasons`) into the sentences of the Why
  panel, the summaries, the hover text and `WHY.txt`: wording goes there.
- `app/`: `main.js` (Electron, starts the engine), `renderer/app.js` (the whole
  page, plain JavaScript, no framework), `renderer/style.css`, `setup.js`,
  `build.js` (installer), `release.js` (version, build, GitHub release).
- `dev/`: scripts used to measure and check changes (see `dev/README.md`).

## Driving the app for a test

`app/main.js` has a development aid: with `PHOTOFOCUS_SHOTS` naming a JSON file
of `[{name, js, wait}]` steps, the app runs each `js` in its window, waits, and
saves a screenshot `<name>.png` (the value `js` returns is printed). Top-level
functions and state of `renderer/app.js` are reachable from `js` (`S`, `api`,
`startJob`, `setTab`, `selectFolder`, `render`, `busy`).

```
$s = "<scratch>"
$env:PHOTOFOCUS_SHOTS = "$s\steps.json"       # the steps
$env:PHOTOFOCUS_SHOT_DIR = "$s\shots"          # where screenshots go
$env:PHOTOFOCUS_HOME = "$s\home"               # a throwaway per-user folder
$env:PHOTOFOCUS_TOOLS = "$env:LOCALAPPDATA\photofocus\tools"   # exiftool, RawTherapee
& app\node_modules\electron\dist\electron.exe app
```

`dev/app_steps.py` writes a full steps file for the RawTherapee flow and is the
pattern to copy. What this cannot reach: native dialogs (the folder picker).
Start such a job directly (`startJob('tiff', {file_ids, dest})`) and say that
the dialog was not exercised.

Editing gotcha on Windows: a Python or JavaScript snippet passed through a bash
heredoc loses its backslashes. Write the script to a file and run the file.

## Releasing

Everything must be committed, on `main`. Then:

```
node app/release.js <version> --notes "what changed, for users"
```

It sets the version in three files, commits "Version x", pushes, builds the
installer (about 10 minutes, 324 MB) and publishes the GitHub release that
installed copies update from. The feature commit comes first, written for the
owner in plain words (see `git log`); the version commit is made by the script.

## State at hand-off (2026-12-05, version 0.4.23)

Released in 0.4.23 (PLAN.md, T): **the work can be put down and
picked up again**. Groups are ticked as reviewed on Review ("Looks right"),
photos on Edit (by going through the editor); the counts and the place are
kept in the folder and the Overview offers "Continue". Checked through the app
on the 16 and on krc, closed and reopened between sittings.

Released in 0.4.22 (PLAN.md, F):

- **iPhone HDR is kept on corrected copies** (`hdr.py`): the phone's gain map
  goes into the JPEG, framed as the picture was, in the "Ultra HDR" form
  (MPF, hdrgm XMP and ISO 21496-1). Checked through the app and by
  `dev/hdr_check.py` on 53 iPhone photos. **Nobody has looked at a copy on an
  HDR screen, in Google Photos or on an iPhone yet**: ask the owner to.

Released in 0.4.21 (the owner asked for "all the photo quality items";
PLAN.md has each with its figures):

- **The Faces lift follows the person's skin**, not an oval on the head: face,
  neck, arms, hands, marked by a fourth model (`faces.skin`, MediaPipe's
  selfie multiclass, fetched by setup and bundled by the build). The oval is
  the fallback. Marked skin is checked against the face it belongs to
  (colour, light, length of a patch): keep those checks, the model alone took
  a playground post for an arm.
- **Flip and Crop** in the editor, **Rotate / Flip / Level for ticked photos**
  and **Level all** with its undo on the Edit tab (`adjust.FRAME`,
  `auto.reframe`, `auto.level_all`). Turning, mirroring, cropping and leveling
  are not tone: such a photo is still auto adjusted, and auto adjust's and
  the looks' undo records follow the change (`auto._follow`).
- **Writing copies**: exiftool is kept running (`runtime.exiftool_kept`; never
  pass it `-q`, that silences the line it waits for), JPEGs are compressed by
  OpenCV (`fix._save_jpeg`), pictures are worked on as arrays
  (`adjust.apply_tone_a`, 8 and 16 bits through one path).

Done in the sessions before, all recorded in PLAN.md with figures:

- **Faces** (0.4.20): a slider that brightens the faces of a picture and
  nothing else, set by auto adjust when faces are still in shade after
  exposure and shadows (people small in a bright scene). Darkening now keeps
  white where it is.
- **The index could be damaged on Windows** (fixed in 0.4.20): OpenCV wrote
  its warnings into whatever file had taken over a closed stderr handle, often
  `index.db`. Never redirect file descriptor 2 in the engine again
  (`faces._QuietStderr` says why).
- **Highlights and shadows** (0.4.11): two sliders that work on areas of the
  picture, set by auto adjust; with the RAW source on RawTherapee, blown
  highlights are brought back from the sensor data.

- **G. Faster scans** (0.4.9): every per-file stage on all cores. 96 CR3:
  64 s to 11 s; 193 JPEGs: 142 s to about 30 s; results identical.
- **darktable tried and not adopted**: no released version supports the EOS R6
  Mark III, and it has no matching of tone to the camera's JPEG.
- **The RawTherapee route finished** (0.4.10): corners matched to the
  camera's, sharpening, 16-bit editing, 16-bit TIFF export, a per-photo RAW
  source and an automatic one ("camera's picture, sensor data where needed").

Second machine (from 2026-11-30): the test photos are in `Downloads\Thanksgiving`
(all 16 representative CR3 files among them) and `Downloads\krc`, with more
shoots beside them. The owner had 0.4.9 installed there and updated it to
0.4.10 from the app. "Auto adjust all" with the automatic RAW source was run
there from source (see PLAN.md, E).

Not verified:

- The TIFF export's folder dialog has not been clicked through by hand.
- Everything on the RawTherapee route was measured with one lens (EF 24-105
  f/4L) and two cameras.

Open work, in PLAN.md's order (photo quality first):

1. Auto tone (item 3): exposure, contrast, highlights and shadows are done,
   with blown highlights brought back from the RAW by RawTherapee; tuned on
   the 16 and run through the app on all six shoots in Downloads
   (2026-11-30, `dev/flow_steps.py`). Shadows are each photo's own since
   then, shared only within a burst (3 seconds). Faces in shade against a
   lighter background get an exposure lift of their own, with highlights
   held (2026-12-01, "backlit" in `auto.py`; found on a light-skinned family
   at the riverside). Faces still in shade after that are brightened by
   themselves (2026-12-03, the Faces slider), and with the face the rest of
   the person's bare skin (same day, unreleased). Open: clothes and hair are
   not lifted; the figures were set on these shoots only; a local vision
   model for picking was tried and is no use (PLAN.md).
2. Looks and sync (item 4): done 2026-12-02, released in 0.4.19 (see
   PLAN.md). Looks are kept in the folder, exported and imported as a file;
   "Undo look" goes back 20. The two file dialogs were not clicked by hand.
3. Straighten and crop (item 5): done 2026-12-03, unreleased. Left: a crop
   is not carried to other photos, and the frame was dragged by made-up
   pointer events only, never by a real mouse.
4. Face-aware corrections (item 6): faces and skin are done; what is left is
   masks for other things (a sky).
5. Smaller items: C tests in the repo (the scripts in `dev/` are the start),
   H side-by-side compare with zoom, I blank frames grouped as
   duplicates, J two windows on one folder, O looser matching on request.
   Writing copies is now held back by the work on each picture itself
   (highlights and shadows on 30 megapixels), not by exiftool or by saving.
6. Shipping gaps: code signing, macOS and Linux never run, Google Photos and
   S3 uploads only ever exercised against stand-in servers, import tested with
   a simulated card only, the README still calls Upload "planned" in its
   table.
