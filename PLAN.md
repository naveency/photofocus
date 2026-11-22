# photo-dedup — Plan

A containerized photo/video de-duplication tool for a local media library (exported
from Google Photos or anywhere). **Deterministic by design**; AI (Claude Code CLI,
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

## Container & AI integration (mirrors myswitchboard)

- Base `python:3.12-slim` + `exiftool`, `ffmpeg`, `libraw`/`rawpy`, `Pillow`,
  `imagehash`, Node + **Claude Code CLI**, `uv`.
- Its **own** baked-in Claude Code install + a **creds volume** (decoupled from the
  host login), exactly like myswitchboard.
- AI call: `claude -p --output-format stream-json --model opus`, scorecard injected
  via `--append-system-prompt-file`. Opus gives the best visual judgment on tricky
  burst/near-tie groups; model is overridable.
- `docker-compose.yml`: media root mounted **read-write** (needed to move dupes),
  a hash/preview cache volume, and the Claude creds volume.

## Data model (SQLite, at `<root>/.photo-dedup/index.db`)

- `files(id, path, rel_path, size, mtime, kind, sha256, ...)`
- `meta(file_id, capture_time, camera, width, height, duration, gps, ...)`
- `hashes(file_id, phash, dhash)` (+ per-keyframe rows for video)
- `groups(id, kind[exact|near|raw_jpeg], reason)` / `group_members(group_id, file_id, score, role[keeper|move|keep_both])`
- `moves(file_id, from_path, to_path, applied_at)` — for undo.

## CLI surface

```
photo-dedup scan   <root>            # stages 0–4, populate manifest (no AI)
photo-dedup decide <root>            # stage 5, AI only on unresolved groups
photo-dedup report <root>            # render report.html / manifest.json
photo-dedup apply  <root>            # move non-keepers to _dupes/
photo-dedup undo   <root>            # reverse the last apply
```

`scan`→`report` is fully deterministic and runs with no AI/credentials at all;
`decide` is the only stage that needs the Claude creds.

## Build phases

1. Scaffold repo + Dockerfile + compose (no app logic). Verify `claude -p` works in-container.
2. Stages 0–2 (ingest, metadata, exact dupes) + manifest + `report`. Useful on its own.
3. Stage 3–4 (perceptual near-dup grouping + deterministic ranking), incl. RAW preview path.
4. Stage 5 AI adjudication via `claude -p` with structured-output schema.
5. `apply` / `undo` + HTML report polish.
