# photofocus — Plan

A photo/video de-duplication tool for a local media library (exported from
Google Photos or anywhere). It runs directly on the machine as a desktop app and
a command line; the original container packaging was dropped on 2026-11-28 once
the engine was shown to run natively. **Deterministic by design**; AI (Claude Code CLI,
`claude -p`) is invoked only at the end, and only for the small fraction of groups
that deterministic scoring cannot resolve.

## Inputs / outputs (decided)

- **Input:** a local folder the user points at (e.g. organized `year/month`).
  Processed incrementally — you can run it on one month or the whole tree.
- **Output / action:** identified duplicates are **moved into a subfolder
  (`_dupes/`) inside the provided root**, mirroring relative paths. Fully
  reversible via a move-manifest (original → new path). Default is **dry-run**;
  `--apply` performs the moves. Nothing is ever hard-deleted.
- **Formats:** JPEG/HEIC/PNG + RAW (Canon CR2/CR3, Olympus ORF, and others) +
  video (MP4/MOV/etc.).

## Key constraints & decisions

0. **Folder-contained, nothing remembered** (decided 2026-11-28). The workflow is:
   copy a card to a folder, point the tool at it, work there. Originals are
   never modified, only moved within the folder (undoably). All state lives in
   the folder's `.photofocus/`; the app keeps no list of folders, no cache and
   no other record of a folder once it is closed, and reads everything back
   from the folder when it is opened again. New features must keep to this.
   **The app is the interface** (decided 2026-11-28): everything is used from
   the desktop app, and the command line stays out of sight. A feature is not
   done until it is in the app; helper programs are fetched and run by it.

1. **RAW can't be opened by Pillow.** Extract the embedded JPEG preview with
   `exiftool -b -JpgFromRaw` / `-PreviewImage` for perceptual hashing and AI
   thumbnails. Fall back to `rawpy` (libraw) only when no preview exists.
2. **RAW+JPEG pairs are not redundant.** Same shot saved as RAW *and* out-of-camera
   JPEG → keep both by default; flagged as their own category, never auto-moved.
   Setting `raw_jpeg_policy`: `keep_both` (default) | `keep_raw` | `keep_jpeg`.
3. **Cross-run / cross-month dupes.** A persistent SQLite index lives at the root
   so a file that duplicates one from a previously-processed month is still caught.
4. **Move, never delete.** Reversible. An `undo` command replays the move-manifest
   in reverse.

## Pipeline (each stage writes to the SQLite manifest; resumable)

| Stage | What | AI? |
|---|---|---|
| 0. Ingest | Walk tree, register every media file (path, size, type, mtime). | No |
| 1. Metadata | `exiftool` → capture time, camera model, dimensions, duration, GPS. For RAW also extract embedded preview to a cache dir. | No |
| 2. Exact dupes | SHA-256 of bytes. Identical hash → exact duplicate group. Byte-identical, highest confidence. | No |
| 3. Near-dup candidates | **Photos:** pHash + dHash (`imagehash`) on the image / RAW-preview, bucketed by Hamming distance via a BK-tree; also group by capture-time window + camera to catch DSLR bursts. **Videos:** `ffmpeg` keyframe extraction → perceptual-hash frames + duration match. | No |
| 4. Deterministic rank | Within each group score members on objective proxies: pixel resolution, bitrate/file size, metadata richness, sharpness (Laplacian variance), original-vs-edited, RAW>JPEG master preference. If one clearly dominates → auto-pick keeper. | No |
| 5. AI decision | **Only** for near-ties / semantic calls (best burst frame: eyes open, in focus, composition; or "these are actually different shots, keep all"). `claude -p --model opus` gets small thumbnails + the deterministic scorecard, returns structured JSON `{keeper, move[], reason, confidence}`. | **Yes** |
| 6. Output | `report.html` + `manifest.json` (groups, keeper, proposed moves, reasons, confidence). `--apply` moves non-keepers to `_dupes/`. | No |

AI touches only unresolved groups, via cheap thumbnails, to keep cost low.

## AI integration (planned, see the roadmap)

- AI call: `claude -p --output-format stream-json --model opus`, scorecard injected
  via `--append-system-prompt-file`, using the Claude Code install and login
  already on the machine. Opus gives the best visual judgment on tricky
  burst/near-tie groups; model is overridable.

## Data model (SQLite, at `<root>/.photofocus/index.db`)

- `files(id, path, rel_path, size, mtime, kind, sha256, ...)`
- `meta(file_id, capture_time, camera, width, height, duration, gps, ...)`
- `hashes(file_id, phash, dhash)` (+ per-keyframe rows for video)
- `groups(id, kind[exact|near|raw_jpeg], reason)` / `group_members(group_id, file_id, score, role[keeper|move|keep_both])`
- `moves(file_id, from_path, to_path, applied_at)` — for undo.

## CLI surface

```
photofocus scan   <root>            # stages 0–4, populate manifest (no AI)
photofocus decide <root>            # stage 5, AI only on unresolved groups
photofocus report <root>            # render report.html / manifest.json
photofocus apply  <root>            # move non-keepers to _dupes/
photofocus undo   <root>            # reverse the last apply
```

`scan`→`report` is fully deterministic and runs with no AI/credentials at all;
`decide` is the only stage that needs the Claude creds.

## Desktop app roadmap

The desktop app (Electron window over the engine running natively on Windows,
see README) is built in steps. Done so far: the whole existing pipeline in a
window, several remembered folders, picks changed by hand, per-photo colour
adjustment (white-balance amount, warmth, tint, exposure, contrast, saturation).

Also done: culling beyond duplicates (blurry, nearly black, blown out,
screenshots, very short videos, as suggestions only), organising into dated
folders with undo, and exact duplicates across the remembered folders.

### To do

Photo quality comes first: the aim is Lightroom's results at bulk scale, without
its per-photo hand work. Items 1-6 are that plan, in order (noted 2026-11-28).

- [ ] **1. RAW quality.** Today a RAW is converted plainly: no camera profile
      (flatter than the camera's JPEG), no noise reduction, no lens correction,
      clipped highlights. Preferred route: use an established RAW engine
      (darktable or RawTherapee, via their command lines) as the renderer, with
      photofocus choosing the settings per scene. Alternative: build it in (lens
      database, ISO-based noise reduction, highlight recovery, tone and colour
      matched to each camera's embedded JPEG). Before building, compare both on
      a dozen real RAW files. *Covers the earlier "noise reduction and lens
      correction" item.*
- [ ] **2. High-precision pipeline and output.** Process in 16-bit throughout
      (edits on 8-bit data can band in skies) and add a 16-bit TIFF export.
- [ ] **3. Auto tone per scene.** Exposure, highlights, shadows and contrast
      chosen automatically and kept consistent across a burst, as white balance
      already is.
- [ ] **4. Looks and sync.** Save a set of adjustments as a named look; apply it
      to a scene, a selection or the whole folder.
- [ ] **5. Auto straighten and crop.** Detect the horizon and level it. *Covers
      the earlier "straighten" item.*
- [ ] **6. Face-aware corrections.** Expose for faces and protect skin tones when
      correcting white balance (faces are already detected); subject and sky
      masks from a local model later.

Improvements to tackle one by one (agreed 2026-11-28), in this order:

- [x] **A. Commit and push.** Done 2026-11-28.
- [x] **B. Run it on a real shoot.** Done 2026-11-28 on 159 CR3 (EOS R and
      EOS R6 Mark III) and 3 videos. Scan 157 s, no failures; grouping, eyes-open
      picking and culling checked by eye and correct. Writing all 159 corrected
      copies took 331 s (about 2 s each). Two findings, both for item E:
      - *EOS R6 Mark III files come out wrong.* The decoder (LibRaw 0.22.2 via
        rawpy) reports black levels of [0, 37, 110, 76] where the sensor's real
        level is about 2048, so these files are developed hazy with a purple /
        green cast, worst at high ISO. EOS R files decode correctly (2048).
      - *Even correctly decoded files are rendered poorly:* low contrast, lifted
        blacks, dull colour, and skin pulled cold by the automatic white balance.
      Also: the "blurry" label fits low-detail shots badly; and `scan` on its own
      leaves groups undecided until `pick` runs (command line only).
- [ ] **C. Tests in the repo.** The end-to-end tests (pipeline through the API,
      cull / organise / across folders, non-ASCII names) live in a temp folder;
      move them into the repo as a test suite.
- [x] **D. Import from card.** Done 2026-11-28 (`photofocus/importer.py`, job
      `import`, "Import from card…" in the app). Choose the card and the
      folder; the app shows what would be copied and the free space, then
      copies each file, reads it back from the destination and compares
      SHA-256 with the card, and scans the folder. The card is only read.
      Files land directly in the folder; two card files with the same name are
      kept apart in a subfolder. Re-running skips what is already there; a
      file whose name is taken by different content is reported, never
      overwritten. The Overview then says whether the card can be formatted.
      Tested with a simulated card (copies of real files in a DCIM layout),
      not with a real card reader.
- [ ] **E. RAW quality.** Item 1 above. Decided 2026-11-28: photofocus keeps
      the full editing features, even though a shoot may sometimes stop at
      organising.
      - [x] *Camera's JPEG as the default source* (done 2026-11-28). Every RAW
        holds a full-size JPEG made by the camera (about quality 82); `fix` now
        uses it unless told `--raw develop`. Fixes the EOS R6 Mark III output.
        On the real shoot: 159 photos in 196 s, 71 needed no correction and got
        the camera's JPEG untouched.
      - [ ] *A RAW engine for photos that need more* (large exposure or white
        balance changes, highlight recovery, high ISO). Canon's own converter
        has no command line, and its developer kit cannot be shipped inside
        another tool. RawTherapee 5.13 compared on six files on 2026-11-28
        (three per camera, ISO 2500 to 12800, bundled "Auto-Matched Curve"
        profiles, about 6 s a photo):
        - It decodes the EOS R6 Mark III correctly: no haze, no colour cast.
        - Tone and colour land close to the camera's JPEG; skin a little warmer.
        - At ISO 2500 it shows more fine detail than the camera's JPEG.
        - At ISO 4000 and above the bundled high-ISO profile smooths faces
          more than the camera does. Its noise reduction needs tuning per ISO
          before it beats the camera there.
        So: usable as the engine, not as the default. Canon's converter cannot
        be automated; darktable was not tried, since RawTherapee does the job.
        Done 2026-11-28: `fix --raw engine` (`photofocus/rawengine.py`), with
        white balance and exposure passed into the conversion, lens correction
        on, and noise reduction set from the ISO (lighter than the bundled
        profile; at ISO 8000 to 12800 it keeps more detail and more grain than
        the camera's JPEG). Checked on four photos.
        Done 2026-11-29: preview from the engine in the colour editor. One
        conversion per photo is kept in the folder's cache (`cache/engine`)
        with the white balance and exposure it was made with. The editor asks
        for a quick picture at once (that conversion brought to the new
        settings, or the camera's JPEG the first time) and, 0.7 s after the
        sliders rest, for the real conversion, which replaces it (about 6 s;
        `fix.render(develop=True)`, one at a time). The grid never starts a
        conversion. Measured on one CR3: the written copy and the developed
        preview differ by under 1 level of 255 on average; the quick picture
        after a +0.5 EV and warmth change is off by about 9, so it is a
        stand-in, not the result.
        Found while doing it: with no adjustment RawTherapee's picture is
        clearly brighter than the camera's JPEG (mean 127 against 112 on that
        file), which the tone matching was meant to prevent.
        Still to do: find out why it is brighter; run the whole shoot through
        it and judge the noise settings on more photos.
      - [x] *Choose the source in the app* (done 2026-11-28). A dropdown on the
        "Write corrected copies" step, per folder, stored in the folder's index
        (`options` table). Per photo, or automatic for large corrections, is
        still open.
      - [x] *Install RawTherapee from the app* (done 2026-11-29). Choosing
        "develop from sensor data" when it is missing asks, then downloads the
        5.13 release zip from RawTherapee's GitHub releases (Windows x64 and
        arm64; 116 MB), compares it with a SHA-256 kept in `rawengine.py`,
        unpacks it into the app's tools folder, checks that it starts, and
        switches the folder to it (job `engine_install`). Not in the installer:
        that would add 116 MB for a converter most shoots do not use. Run for
        real on Windows x64 through the app, then two CR3 files converted with
        the downloaded copy. Not tried: arm64, a download cut off half way.
        A newer RawTherapee means a new version and checksum in the code.
        It is unzipped, not installed: nothing in Windows' list of apps. So it
        is removed from the app (Clean up > "Kept by the app, for every
        folder", tried in the app) and by the uninstaller
        (`app/resources/installer.nsh`, skipped during an update; the installer
        builds with it, but an uninstall was not run). A folder set to the
        engine uses the camera's JPEG again once it is gone.
      - [ ] *Speed.* Two exiftool calls per photo make the camera route slower
        than it needs to be (about 1.2 s a photo).
- [ ] **F. iPhone HDR.** Corrected copies of HEIC photos are written as JPEG,
      which probably drops the HDR gain map (unverified). If so: copy untouched
      HEICs as they are, or write HEIC back out.
- [ ] **G. Faster scans.** Hashing, thumbnails and face detection run one file
      at a time; run them in parallel.
- [ ] **H. Side-by-side compare.** Two burst frames next to each other with zoom
      locked on the same face.
- [ ] **I. Blank frames grouped as duplicates.** Two different flat frames (one
      black, one white) hash alike and are grouped as near-duplicates.
- [ ] **J. Two windows on one folder.** Nothing stops the app being opened twice
      on the same folder; both would write to the same index.

- [x] **K. Workflow clear in the app** (asked and done 2026-11-28). The
      Overview is the workflow: Scan, Review the picks, Move duplicates aside,
      Organise (optional), Write corrected copies, Upload. Each step is marked
      Done / Next / Optional / Nothing to do, exactly one is the next thing to
      do, and a line at the top says what that is. "Reviewed" is noted in the
      folder when the Duplicates tab is opened; the copies step counts copies
      that are missing or out of date. Still open: Import from card (item D)
      belongs in front as step 0, and Upload only opens the folder until the
      Google Photos upload exists.

- [x] **L. Keep track of what was set aside** (asked and done 2026-11-28).
      After a move and a rescan the index forgot the moved files, so the app
      showed nothing about them and left their copies in `_fixed`. Now: the
      Overview counts what is in `_dupes`; Duplicates has a "Set aside in
      _dupes" view with a picture of each file and "Put back" per file (it is
      rescanned and marked as kept by hand); `fix` removes leftover copies of
      moved photos from `_fixed`; and the tile and step 5 say how many photos
      were colour-corrected and how many were left as shot.

- [x] **M. See everything, and compare** (asked and done 2026-11-28). An "All
      photos" tab shows every photo and video of the folder, including those in
      `_dupes`, with filters (kept, marked, in _dupes, colour-corrected, left as
      shot, no copy yet, adjusted, picked by hand, second look, not in a group,
      videos), a name search, a camera list and sorting. Clicking one shows it
      large, with a jump to the colour editor. The colour editor has a "Side by
      side" view: as shot on the left, corrected on the right. Open: zoom in
      either view (item H).
- [x] **N. Set aside by hand what the scan did not group** (asked and done
      2026-11-28). In All photos, tick any photos and press "Set aside" or
      "Keep". A photo set aside that is in no group goes into a group of kind
      `manual` ("Set aside by you"), rebuilt from the `decisions` table on every
      reapply, so the review shows it and "Move duplicates" takes it.
- [ ] **O. Looser matching on request.** Repetitive shots that differ too much
      to be grouped (the same subject from other angles) are only caught by
      hand today. Offer a "find more similar shots" strength for the scan, and
      group by time and subject as well as by look.

Not part of 1-6, still to do:

- [ ] **Hand-off to Lightroom / darktable.** Write picks and basic settings as
      standard sidecar files, so an editor opens the shoot already culled and
      roughly corrected. Brushes, healing and hand-drawn masks are deliberately
      left to those editors.
- [ ] **Near-duplicates across folders.** Across folders only byte-identical
      files are found today; a resized or re-saved copy is not.
- [x] **Leveling.** Done 2026-11-28: a Level slider in the colour editor turns
      the copy up to 10 degrees either way and trims the corners (`level.py`,
      `angle` in `adjust.py`), with a grid and a "Suggest" button that reads
      the angle off the long straight lines when they agree. Per photo and on
      request only; no automatic leveling of a whole folder.
- [x] **Upload.** Done 2026-11-28 as a feature of its own (Upload tab):
      destinations belong to the app (`destinations.py`, secrets through
      `vault.py`), what was sent is recorded per folder (`uploads` table).
      Kinds: a folder or drive, S3 and compatible (`s3.py`, own SigV4 client,
      checked against Amazon's published signing examples and a stand-in
      server, including multipart), Google Photos (`gphotos.py`, the user's
      own OAuth client, append-only scope). Google Photos was exercised only
      against a stand-in for Google's services, never the real ones; real S3
      was not tried either.
- [x] **Same-scene groups (looser matching).** Done 2026-11-28: shots by one
      camera moments apart with overlapping colour histograms become a group
      of kind `scene`, all kept (`scenes.py`). Per-folder level on the Review
      tab: off, careful (default), wide. Since 2026-11-29 the best shot of
      each group is chosen as in `pick.py` and marked; a second per-folder
      choice (`scene_pick`) says whether the others are kept (default) or set
      aside by the scan.
- [x] **Blank frames.** Done 2026-11-28: a photo, or a video's middle frame,
      whose brightness hardly varies is suggested under "Worth a second look".
- [x] **Photos / videos filter** as a second row on All photos and Review.
- [x] **Installer (Windows).** Done 2026-11-28: `node app/build.js` produces
      `app/dist/Photo Focus Setup <version>.exe` (264 MB; 884 MB installed). It
      carries its own Python with the libraries, exiftool, ffmpeg and the face
      models under `resources/engine`, installs per user with no administrator
      rights, and adds Start menu and desktop shortcuts. The packaged app was
      run with a bare PATH: it started its bundled Python, scanned a folder and
      wrote copies. The installer itself was not run here. Later the same day:
      an app icon (`app/resources`); the bundled ffmpeg replaced by an LGPL
      build with its libraries (the first installer carried only `ffmpeg.exe`
      of a build that needs its DLLs, so videos had no preview on another
      computer; `doctor` now fails a tool that is found but does not start);
      `THIRD-PARTY-NOTICES.txt` in the installer. Installer is now 316 MB.
      Still open: code signing (Windows warns about an unknown publisher) and
      macOS and Linux builds.
- [x] **Two set-aside folders.** Done 2026-11-28: what the scan picks goes to
      `_dupes`, what the user sets aside by hand goes to `_rejected`; each has
      its own list, "Put back" and "Delete permanently". Copies of set-aside
      videos are now taken out of `_fixed` too.
- [x] **Review tab** (was Duplicates), with the filters in two rows: what is in
      the folder to review, and what has already been moved out.
- [x] **Details panel.** All of a file's metadata, read with exiftool when
      asked, beside the large viewer (key I) and under a photo in the boxes.
      Not yet in the colour editor.
- [x] **Close a folder** from the sidebar.
- [x] **Reset a folder.** Done 2026-11-28: Clean up > "Reset this folder" puts
      every set-aside and organised file back (newest move first), then removes
      `_fixed` and the index. A file whose old place is taken stays put and
      nothing is removed. `photofocus/reset.py`.
- [x] **Updates.** Done 2026-11-28: `node app/release.js <version>` sets the
      version, builds and publishes a GitHub release; the installed app checks
      it at start (electron-updater), offers a newer version in the sidebar and
      the About box, downloads on request and installs on restart. The check
      can be switched off in the About box (kept in the app's own
      `settings.json`, which holds nothing about photo folders). Tested against
      a local feed up to "available"; download and install are untested until
      there are two real releases.
      Released: 0.3.1 on 2026-11-28 (first public release); a second machine
      installed 0.3.0, passed an independent check with nothing else installed,
      and updated itself to 0.3.1. 0.3.2: one copy of the app at a time, the
      installer shows its progress during an update, set-aside videos play in
      the app.
- [ ] **Try macOS and Linux.** Same code and setup script, but only Windows has
      been run so far.
- [ ] **AI adjudication (`decide`).** Deferred by decision on 2026-11-28: to be
      added later as an optional feature. Claude judges near-tie groups from
      thumbnails (stage 5 above). Sends images off the machine, so it stays off
      unless switched on.

## Build phases

1. Scaffold repo (originally as a container image; since replaced by native setup, `app/setup.js`).
2. Stages 0–2 (ingest, metadata, exact dupes) + manifest + `report`. Useful on its own.
3. Stage 3–4 (perceptual near-dup grouping + deterministic ranking), incl. RAW preview path.
4. Stage 5 AI adjudication via `claude -p` with structured-output schema.
5. `apply` / `undo` + HTML report polish.
