# photo-dedup

Clean up a folder of photos and videos: remove duplicates, keep the best frame of
each burst (everyone's eyes open, sharpest), and write colour-corrected copies with
the white balance fixed. Works on JPEG/HEIC/PNG, RAW (Canon CR2/CR3 and others) and
video.

Nothing is ever deleted or overwritten by the pipeline. Duplicates are **moved** to
a `_dupes/` subfolder (reversible with `undo`), and corrected photos are written to
`_fixed/` next to the untouched originals. Everything runs locally; no photo leaves
the machine.

## Quick start (Windows)

Docker Desktop must be running. From this folder:

```powershell
.\photo-dedup.ps1 auto  "D:\Photos\birthday"            # index, pick best shots, write the report
# open D:\Photos\birthday\.photo-dedup\report.html and check the picks
.\photo-dedup.ps1 apply "D:\Photos\birthday" --confirm  # move duplicates to _dupes\
.\photo-dedup.ps1 fix   "D:\Photos\birthday"            # write corrected copies to _fixed\
.\photo-dedup.ps1 clean "D:\Photos\birthday"            # see what can be cleaned up
```

The first run builds the container image. `auto` changes nothing in the folder
apart from adding the `.photo-dedup` index.

## Commands

| Command | What it does |
|---|---|
| `auto` | `scan` + `settings` + `pick` + `report` in one go. Moves and fixes nothing. |
| `scan` | Index the folder; find exact duplicates (SHA-256), near-duplicates (perceptual hashes + burst timing) and RAW+JPEG pairs. |
| `settings` | Report what the camera was set to and flag unusual settings (white balance off auto, monochrome picture style, exposure compensation, reduced JPEG size, ...). |
| `pick` | Choose the best shot in every burst/retake group. `--redo` chooses again. |
| `report` | Write `report.html` and `manifest.json`. The report shows every group as thumbnails with the keeper marked; click a photo for a large viewer (arrow keys step through photos and groups, click to zoom). It displays JPEG copies, so HEIC and RAW photos are viewable in any browser. Next to every kept photo it shows a white-balance-corrected preview (purple border) of what `fix` would write, so you can judge the correction before running it; `--strength 0-1` sets the preview strength, `--no-wb` leaves the previews out. |
| `apply` | Move non-keepers to `_dupes/`. Dry run unless `--confirm`. |
| `undo` | Reverse the last `apply`. |
| `fix` | Fill `_fixed/` with everything worth uploading: a colour-corrected copy of every kept photo (named `IMG_1234_wb.jpg`), an unchanged copy of photos that needed nothing, and the kept videos. `--strength 0-1` sets how far auto-white-balance photos are corrected (default 0.6); `--force` redoes photos already fixed. |
| `clean` | Show what the tool left in the folder and remove chosen parts (see below). Dry run unless `--confirm`. |
| `doctor` | Verify the runtime environment. |

`decide` (AI adjudication through the Claude Code CLI, see [PLAN.md](PLAN.md)) is
not implemented; `pick` does that job locally.

## How the best shot is picked

Faces are found with OpenCV's YuNet detector, then MediaPipe's face landmarker
reads how closed each eye is. Within a group the winner is the shot with the
fewest closed-eye faces, then the sharpest faces, then the highest resolution. A
RAW and its camera JPEG count as one shot and are kept or moved together.

Limits worth knowing:

- Faces much smaller than the largest face in the frame are treated as background
  people and ignored.
- Eye state is unreliable for profiles, sunglasses and very small faces; such a
  face is reported as "unreadable" rather than guessed.
- Grouping is by visual similarity. Retakes where people moved a lot may not be
  grouped at all, and are then simply all kept.

Always look at the report before `apply`.

## How white balance is fixed

- **RAW** is developed from the sensor data, so a wrong camera setting costs
  nothing. If the camera was on auto white balance its choice is refined; if it
  was on a preset or manual temperature, the setting is ignored and the light is
  re-estimated. Brightness is matched to the camera's own rendering, with any
  exposure compensation undone.
- **JPEG** has the white balance baked in. A moderate cast is corrected; a severe
  one is only improved (the correction is capped). Monochrome JPEGs are copied
  unchanged.
- Photos taken within 90 seconds of each other are treated as one scene and share
  most of their correction, so a burst stays consistent.
- When a shot exists as RAW and JPEG, only the RAW is developed.

Developed RAWs get no camera picture style, lens correction or noise reduction, so
they look flatter than the camera's JPEG and noisier at high ISO. Automatic white
balance can also "correct" intentional coloured party lighting; lower `--strength`
if results look washed out.

## Uploading to an album

`_fixed/` is the complete set for an album, so it can be dragged into Google
Photos or Amazon Photos as it is:

- A photo whose colour was changed is a JPEG with `_wb` in its name
  (`IMG_1234.CR3` and `IMG_1234.HEIC` both become `IMG_1234_wb.jpg`).
- A photo that needed no correction is an exact copy under its original name.
- Kept videos are exact copies. Live Photo clips (the few-second `.MOV` beside an
  iPhone photo) are left out; they stay in the original folder. A clip is
  recognised by sharing a name with a photo, or by the marker the iPhone writes
  into it when its photo is not beside it.

RAW files and the originals of corrected photos are not in `_fixed/`. Videos are
copied, not moved, so they take their space twice until one copy is deleted.

## Disk use and cleanup

Everything the tool writes is inside the folder you point it at. The container is
removed after each run, so different photo sets never mix and nothing accumulates
elsewhere.

| Location | Contents | Remove with |
|---|---|---|
| `.photo-dedup/cache/` | reduced RAW previews, report thumbnails, viewer copies and white-balance previews | `clean --cache` (always safe, rebuilt on demand) |
| `_dupes/` | duplicates moved aside by `apply` | `clean --dupes` (**permanent deletion**) |
| `.photo-dedup/` | index, report, undo history | `clean --index` |
| `_fixed/` | corrected photos, unchanged photos and videos, i.e. the result | never removed by `clean` |

`clean --all --confirm` removes the first three once you are happy with the result.

## Running without the wrapper

```bash
docker build -t photo-dedup .
docker run --rm -v "/path/to/photos:/media" photo-dedup auto /media
```

`docker compose` works too: set `PHOTO_DIR` in `.env` (see `.env.example`) and use
`docker compose run --rm photo-dedup <command> /media`.

`PHOTODEDUP_RAW_JPEG_POLICY` (`keep_both` default, `keep_raw`, `keep_jpeg`)
controls what happens to RAW+JPEG pairs.
