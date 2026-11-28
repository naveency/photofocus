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
- [ ] **B. Run it on a real shoot.** Only synthetic images have been through the
      tool. Real CR3 files, real faces (eyes-open picking) and the blur
      thresholds are all unverified. Test CR3 files are being copied over.
- [ ] **C. Tests in the repo.** The end-to-end tests (pipeline through the API,
      cull / organise / across folders, non-ASCII names) live in a temp folder;
      move them into the repo as a test suite.
- [ ] **D. Import from card.** Copy a card into a new folder and verify every
      file by checksum, so the copy is known complete before the card is
      formatted.
- [ ] **E. RAW quality.** Item 1 above.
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

Not part of 1-6, still to do:

- [ ] **Hand-off to Lightroom / darktable.** Write picks and basic settings as
      standard sidecar files, so an editor opens the shoot already culled and
      roughly corrected. Brushes, healing and hand-drawn masks are deliberately
      left to those editors.
- [ ] **Near-duplicates across folders.** Across folders only byte-identical
      files are found today; a resized or re-saved copy is not.
- [ ] **Upload to album.** Send `_fixed` to Google Photos from the app. Needs the
      user's own Google Cloud OAuth client; the first feature that sends photos
      off the machine, so strictly opt-in.
- [ ] **Installer.** Bundle Python, exiftool and ffmpeg so the app installs
      without uv/Node on the machine, per platform (Windows, macOS, Linux).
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
