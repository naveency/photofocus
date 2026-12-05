# photofocus

Clean up a folder of photos and videos: remove duplicates, keep the best frame of
each burst (everyone's eyes open, sharpest), and write colour-corrected copies with
the white balance fixed. Works on JPEG/HEIC/PNG, RAW (Canon CR2/CR3 and others) and
video.

The name spells out what the tool does:

| | | |
|---|---|---|
| **F** | **F**ind duplicates | exact copies, near-duplicates, bursts, RAW+JPEG pairs |
| **O** | **O**rganise | move kept photos into dated folders, optionally with dated names |
| **C** | **C**orrect colour | white balance, exposure, contrast, highlights and shadows, faces, saturation |
| **U** | **U**pload | send the finished set to an album (planned; today `_fixed/` is ready to drag in) |
| **S** | **S**elect the best shot | eyes open, sharpest, in every burst |

Formerly called photo-dedup. A folder indexed under that name is picked up as it
is: its `.photo-dedup` index folder is renamed to `.photofocus` the first time
the tool opens it.

Nothing is ever deleted or overwritten by the pipeline. Set-aside files are **moved**
into the folder's own subfolders (reversible with `undo`): `_dupes/` for what the
scan picked (exact copies and the weaker of similar shots) and `_rejected/` for
what you set aside by hand. Corrected photos are written to
`_fixed/` next to the untouched originals. Everything runs locally. No photo leaves
the machine unless you upload it yourself, to a destination you set up.

## Install (Windows)

Download `PhotoFocus-Setup-<version>.exe` from the
[latest release](https://github.com/naveency/photofocus/releases/latest) and run
it. It installs for the current user without administrator rights, adds
"Photo Focus" to the Start menu and the desktop, and needs nothing else on the
computer: Python, the libraries, exiftool, ffmpeg and the face and pose models are inside
it. The installer is not signed, so Windows asks for confirmation the first time
("More info", then "Run anyway").

**Updates.** When it starts, the installed app asks GitHub whether a newer
version has been released; nothing about the computer or its photos is sent. A
newer version is offered in the sidebar and under "About Photo Focus": it is
downloaded when you press Download and installed when the app restarts. The
check can be switched off in the same place.

To build the installer from this repository, after the setup below:

```
node app/build.js
```

It is written to `app/dist/`. To publish a version (set the version number,
build, and create the GitHub release that installed copies update from):

```
node app/release.js 0.4.0
```

What the installer contains besides photofocus, and under which licences, is
listed in `THIRD-PARTY-NOTICES.txt` inside the installed app's `resources/engine`
folder. The ffmpeg in it is an LGPL build downloaded when the installer is built.

## Uploading

The Upload tab sends a folder's photos and videos somewhere else. A destination
is set up once and used for any folder:

- **A folder or drive.** An external drive, a network share, a synced folder.
- **Amazon S3 or compatible** (Backblaze B2, Cloudflare R2, Wasabi, MinIO: give
  the service's endpoint). Needs a bucket and an access key that may list the
  bucket and put objects in it. Large files go up in parts.
- **Google Photos.** Google only allows uploads through a sign-in registered
  with Google, so you create one: in the Google Cloud console make a project,
  switch on the *Photos Library API*, and create an OAuth client of type
  *Desktop app*. Its client ID and secret go into the destination; "Connect to
  Google" then opens the consent page in your browser. Only the append-only
  permission is asked for: the app can add photos and albums, and cannot read
  or change the rest of the library. Each folder gets an album of its name.

What is sent is either the finished set in `_fixed` or the kept originals.
Everything goes under the photo folder's own name at the destination. What has
been sent is recorded in the folder's index, so uploading again sends only what
is new or changed, and a stopped upload is simply started again. Nothing is ever
deleted at a destination.

Access keys and the Google sign-in are stored in the app's data folder
(`destinations.json`), encrypted by Windows for your user account. Nothing about
any photo folder is kept there.

## Setup (to run from source)

Runs directly on Windows, macOS and Linux. You need [uv](https://docs.astral.sh/uv/),
Node.js and ffmpeg on PATH; on macOS and Linux also exiftool
(`brew install exiftool`, or `sudo apt install libimage-exiftool-perl`). Then, once:

```
node app/setup.js
```

It creates the Python environment in `.venv`, fetches exiftool on Windows,
downloads the face and pose models, installs Electron, and finishes with a check
that everything is in place. It is safe to run again.

Developed and tested on Windows. macOS and Linux use the same code and the same
setup script but have not been tried yet.

## Desktop app

```
photofocus-app.cmd        (Windows)
./photofocus-app.sh       (macOS, Linux)
```

Open a folder, press Scan, then work through the four tabs. A folder can also be
given when starting the app: `photofocus-app.cmd "D:\Photos\birthday"`.

**Where things are kept.** The intended use is: copy a card's photos into a
folder, open that folder, do the work there. Three rules hold throughout:

- Original files are never changed. They can be *moved* inside the folder
  (duplicates to `_dupes/`, your own rejects to `_rejected/`, or into dated
  folders by Organise), and each of those moves can be undone. The only way an
  original is ever deleted is the explicit "Delete permanently" of `_dupes/`
  or `_rejected/`.
- **Reset this folder** (Clean up tab) puts everything back the way it was
  before the tool worked on the folder: set-aside and organised files return to
  their places, and the corrected copies and the index are removed.
- Everything the tool produces or knows stays inside the folder: the index,
  your picks and adjustments and the undo history in `.photofocus/`, the
  corrected copies in `_fixed/`.
- Once closed, the app remembers nothing about any folder: no list of folders,
  no cached thumbnails. Open the folder again and everything is read back from
  the folder itself. (Windows' own folder picker may still list recently used
  folders; that is the system, not the app.)

| Tab | What you do there |
|---|---|
| Overview | Scan, see what the scan did and the unusual camera settings, move the set-aside photos to `_dupes` and `_rejected` (and undo it), organise the kept photos into dated folders and rename them, for example to `Diwali_001`, `Diwali_002` … (and undo it), write the corrected copies. |
| Review | Every group as thumbnails. **Keep this** / **Set aside** changes a pick, **Keep all** says "these are not duplicates", **Back to automatic** forgets your changes in a group. Click a photo for the large viewer: the arrow buttons or the left and right arrow keys step through photos and on into the next group, up and down jump a group, `K` keeps, `X` sets aside. **Looks right** (Enter in the viewer) ticks a group as reviewed and goes to the next; the tab counts how many are done and can show only the rest. The ticks and your place are kept in the folder, so you can close the app and continue later from the Overview. |
| All photos | Every photo and video of the folder, with filters, a name search, a camera list and sorting: the place to browse a shoot. Click a photo to see it full screen, then step through with the arrow buttons at its sides or the left and right arrow keys (`Home` and `End` for the first and last), in the order the grid shows. The strip at the bottom shows the photos either side; `K` keeps, `X` sets aside, `E` opens it in Edit, `I` shows its details, `Esc` goes back to the grid at that photo. |
| Edit | Every kept photo as its corrected copy will look. Click one to edit it with a live preview (**Previous** / **Next**, or the left and right arrow keys, go to the neighbouring photo): **Rotate left / right** turns it a quarter turn at a time, **Flip** mirrors it, and **Crop** cuts it down to a frame you drag on the picture (any shape, the photo's own, square, 5:4, 4:3, 3:2, 7:5 or 16:9; **Turn frame** swaps upright and lying); how much of the automatic white balance to use, warmth, tint, exposure, contrast, highlights, shadows, faces and saturation. **Highlights** brings bright areas such as a window or a white wall down (or up), **Shadows** lifts (or deepens) dark areas, **Faces** brightens the people (their faces and bare skin: neck, arms, hands) and nothing else, each without changing the rest of the picture. **Save as look** keeps the settings you tick under a name, with the folder; **Apply a look** (in the editor, on the Edit tab, or for photos ticked on All photos) gives a look to one photo, to some or to every kept photo, and **Copy to other photos** does the same with one photo's settings without naming them. Only the ticked settings change: each photo keeps the rest, such as the exposure auto adjust gave it. **Undo look** puts the photos back, one look at a time, up to 20 back. **Export looks** and **Import looks** (in the Apply a look box) take a folder's looks to another folder as a file. The **Level** slider turns a tilted photo up to 10° either way and trims the corners; **Suggest** proposes the angle from the straight lines in the picture. On the Edit tab itself, tick photos to **Rotate** or **Flip** several at once; **Level** turns level the ticked photos that lean, or every kept photo when none is ticked, and changes nothing else (**Undo leveling** takes it back). |
| Upload | Send the finished set (`_fixed`) or the kept originals to a destination: another folder or drive, an S3 bucket (Amazon or compatible), or Google Photos. Destinations are set up once for the app; only new or changed files are sent each time. |
| Clean up | What the app has put in the folder, with buttons to remove the cache, the index, or (permanently) the duplicates. |

**Why the app did what it did.** Every photo has a **Why** panel listing each
decision about it in plain sentences, with the figures behind it and a button
to undo or change it. It is beside the photo in the Edit tab, in the Review
viewer and when browsing All photos (`W` shows or hides it). For
example:

- "Kept as the best of 3 shots taken within a second: everyone's eyes are open
  (5 faces), and its faces are the sharpest. Set aside: 179A0990 (less sharp);
  179A0991 (much darker: the flash probably did not fire)." **Set aside** /
  **Keep this** change the pick; **Back to automatic** forgets yours.
- "Highlights -50: about two fifths of the picture is bright surroundings (a
  window, a white wall, a lamp or a screen) and had gone nearly white. Brought
  down so detail shows there again." **Undo** puts the slider back.
- "Developed from the RAW's sensor data by RawTherapee, because bright areas are
  brought down (Highlights -50) and a fifth of the camera's JPEG had gone pure
  white: that detail is only in the sensor data."
- "Shadows left alone: the faces are already well lit (49 of 100)." What was
  looked at and left alone is folded under the decisions.

Brightness is given from 0 (black) to 100 (white). After a scan the Overview
says **What the scan did**, and after **Auto adjust all** the Edit tab says
**What auto adjust did** ("4 had bright windows, walls or lamps brought down,
4 had faces in shade lifted …"); **Show** beside a line shows just those
photos. Hovering over a photo on the Review tab tells why it was kept or set
aside. `_dupes` and `_rejected` each hold a `WHY.txt` listing every file there
and why, kept up to date as files are moved there or put back, so the reason
is not lost outside the app. **How Photo Focus decides** (bottom of the
sidebar, and "How is this decided?" beside each line) gives the rules and
thresholds. A folder scanned with an earlier version shows the reasons after
its next scan, and for tone after the next auto adjust.

The Review tab also lists two kinds of group that are not duplicates within
the folder:

- **Worth a second look**: blurry photos, nearly black or blown-out frames,
  screenshots and very short videos. Nothing here is set aside for you; set
  aside the ones you agree with.
- **Copies in another folder**: see below.

With two or more folders open at once, **Duplicates across folders** (bottom of the
sidebar) lists files that are byte-for-byte identical in two folders. You choose
which folder keeps its copies; the other folder's copies are marked to be set
aside and move only when you press Move duplicates in that folder. Only exact
copies are compared across folders, and only folders that have been scanned. The
mark records where the kept copy was at that moment: if you later remove that
copy, restore the marked one from `_dupes` before deleting it.

Picks and adjustments made by hand are stored in the folder's index. They survive
a rescan, and the command line honours them too: `apply` moves what you set
aside, and `fix` writes your adjustments. Adjustments only ever affect the copy
in `_fixed`; `fix` rewrites just the photos adjusted since it last ran, and
removes the copy of a photo you have set aside since.

Outside photo folders the tool keeps only its own tools (exiftool on Windows,
in `%LOCALAPPDATA%\photofocus`) and the face and pose models (`~/.cache/photofocus-models`),
nothing about your photos. The engine runs as a local process that listens on
`127.0.0.1` only and accepts requests only from the app's own window. See
[PLAN.md](PLAN.md) for what is planned next.

## Command line

The same engine without the window (`./photofocus.sh` on macOS and Linux):

```powershell
.\photofocus auto  "D:\Photos\birthday"            # index, pick best shots, write the report
# open D:\Photos\birthday\.photofocus\report.html and check the picks
.\photofocus apply "D:\Photos\birthday" --confirm  # move duplicates to _dupes\
.\photofocus fix   "D:\Photos\birthday"            # write corrected copies to _fixed\
.\photofocus clean "D:\Photos\birthday"            # see what can be cleaned up
```

`auto` changes nothing in the folder apart from adding the `.photofocus` index.

## Commands

| Command | What it does |
|---|---|
| `auto` | `scan` + `settings` + `pick` + `report` in one go. Moves and fixes nothing. |
| `scan` | Index the folder; find exact duplicates (SHA-256), near-duplicates (perceptual hashes + burst timing) and RAW+JPEG pairs. |
| `settings` | Report what the camera was set to and flag unusual settings (white balance off auto, monochrome picture style, exposure compensation, reduced JPEG size, ...). |
| `pick` | Choose the best shot in every burst/retake group, then list what is worth a second look (blurry, black, blown out, screenshots, very short videos) without setting any of it aside. `--redo` chooses again. |
| `report` | Write `report.html` and `manifest.json`. The report shows every group as thumbnails with the keeper marked; click a photo for a large viewer (arrow keys step through photos and groups, click to zoom). It displays JPEG copies, so HEIC and RAW photos are viewable in any browser. Next to every kept photo it shows a white-balance-corrected preview (purple border) of what `fix` would write, so you can judge the correction before running it; `--strength 0-1` sets the preview strength, `--no-wb` leaves the previews out. |
| `apply` | Move non-keepers aside: the scan's picks to `_dupes/`, yours to `_rejected/`. Dry run unless `--confirm`. |
| `undo` | Reverse the last `apply`. |
| `fix` | Fill `_fixed/` with everything worth uploading: a colour-corrected copy of every kept photo (named `IMG_1234_wb.jpg`), an unchanged copy of photos that needed nothing, and the kept videos. `--strength 0-1` sets how far auto-white-balance photos are corrected (default 0.6); `--force` redoes photos already fixed; `--raw camera|engine|develop` chooses where a RAW's picture comes from (see below). |
| `organise` | Move kept photos and videos into dated folders: `--layout year`, `year/month` (default) or `year/month/day`; `--rename` also puts the date and time in front of each name. A RAW, its JPEG and a Live Photo clip move together; files with no capture date, and files set aside as duplicates, stay put. Dry run unless `--confirm`; `--undo` puts the last run back. Copies already in `_fixed/` keep their old layout until `fix --force`. |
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

- **RAW** files carry a full-size JPEG made by the camera, even when the camera
  is set to RAW only. By default that JPEG is the picture: it has the camera's
  colour, noise reduction and lens correction, and it is corrected like any
  other JPEG. A photo that needs no correction gets the camera's JPEG exactly as
  it is (`IMG_1234.jpg`), not compressed a second time.
- With `fix --raw engine` (or `PHOTOFOCUS_RAW_SOURCE=engine`) a RAW is converted
  by [RawTherapee](https://www.rawtherapee.com/), a separate free program, if
  it is installed (in the app's tools folder as `rawtherapee`, on `PATH`, or in
  its usual place). It is not part of the installer: on Windows the app
  downloads it (about 116 MB, checked against a known SHA-256) the first time
  "develop from sensor data" is chosen. White balance and exposure are applied to the sensor data,
  so large corrections stay clean; clipped highlights are reconstructed; lens
  distortion is corrected; the corners are lightened as far as the camera
  lightened its own (RawTherapee's own correction goes much further); the tone curve is
  matched to the camera's rendering; noise reduction is set from the ISO; and
  edges are sharpened to about the camera's sharpness. The picture is kept at
  16 bits a colour through contrast, saturation and leveling, and cut to the 8
  bits of a JPEG once, at the end. It takes about
  7 seconds a photo. The editor in the app shows the real conversion: a
  quick picture at once, replaced by the developed one a few seconds after the
  sliders rest. The small pictures on the Edit page use the last conversion
  of a photo if there is one, and the camera's JPEG otherwise.
  Without RawTherapee this falls back to the camera's JPEG.
- With `fix --raw auto` (in the app: "RAW: camera's picture, sensor data where
  needed") the camera's JPEG is used, except for photos corrected a long way:
  half a stop of exposure or more, red or blue changed by a fifth or more, or a
  photo darkened by a quarter stop that has blown highlights. Those are
  converted by RawTherapee, and so are photos with blown highlights whose
  Highlights are brought down by 30 or more. A single photo can also be given
  a source of its own in the editor, whatever the folder's is.
- **Highlights from the RAW.** When a photo converted by RawTherapee has its
  Highlights brought down, RawTherapee also compresses the highlights that
  the camera's JPEG cuts off at white, so a window or a bright wall gets its
  detail back. The camera's JPEG has nothing above white to bring back.
- **16-bit TIFF.** A kept RAW can be exported as a TIFF with 16 bits a colour
  ("Export 16-bit TIFF…" in the editor, or for the ticked photos on All
  photos): converted by RawTherapee with the photo's adjustments, into a folder
  you choose outside the photo folder. It is the file for an editor or a print
  lab, 120 to 160 MB a photo; `_fixed` is not touched.
- With `fix --raw develop` (or `PHOTOFOCUS_RAW_SOURCE=develop`) a RAW is
  converted from the sensor data instead, so a wrong camera setting costs
  nothing: an auto white balance is refined, a preset or manual temperature is
  ignored and the light re-estimated, and brightness is matched to the camera's
  rendering. A RAW with no full-size JPEG inside is always developed. Changing
  the setting rewrites the copies on the next `fix`.
- **JPEG** has the white balance baked in. A moderate cast is corrected; a severe
  one is only improved (the correction is capped). Monochrome JPEGs are copied
  unchanged.
- Photos taken within 90 seconds of each other are treated as one scene and share
  most of their correction, so a burst stays consistent.
- **Faces hold a correction back.** When the camera was on automatic white
  balance and the faces in its picture look like ordinary skin, the correction
  is shortened until it moves their colour only a little: a wall of warm cloth
  behind people can fool the estimate, and the faces would turn grey. A camera
  preset (Shade, Fluorescent, ...) is not trusted this way, and skin never
  pushes a correction further.
- When a shot exists as RAW and JPEG, only the RAW is used.

Developed RAWs get no camera picture style, lens correction or noise reduction, so
they look flatter than the camera's JPEG and noisier at high ISO, and files from
cameras the converter does not know yet (the EOS R6 Mark III, as of LibRaw 0.22)
come out with wrong colour. Automatic white
balance can also "correct" intentional coloured party lighting; lower `--strength`
if results look washed out.

## Uploading to an album

`_fixed/` is the complete set for an album, so it can be dragged into Google
Photos or Amazon Photos as it is:

- A photo whose colour was changed is a JPEG with `_wb` in its name
  (`IMG_1234.CR3` and `IMG_1234.HEIC` both become `IMG_1234_wb.jpg`).
- A photo that needed no correction is an exact copy under its original name.
- An iPhone photo taken in HDR keeps it: the corrected JPEG carries the phone's
  HDR brightness in the form Google Photos, Android, Chrome and Apple's
  programs read ("Ultra HDR"); elsewhere it shows as an ordinary JPEG.
- Kept videos are exact copies. Live Photo clips (the few-second `.MOV` beside an
  iPhone photo) are left out; they stay in the original folder. A clip is
  recognised by sharing a name with a photo, or by the marker the iPhone writes
  into it when its photo is not beside it.

RAW files and the originals of corrected photos are not in `_fixed/`. Videos are
copied, not moved, so they take their space twice until one copy is deleted.

## Disk use and cleanup

Everything the tool writes about a set of photos is inside the folder you point
it at, so different photo sets never mix and nothing accumulates elsewhere.

| Location | Contents | Remove with |
|---|---|---|
| `.photofocus/cache/` | reduced RAW previews, report thumbnails, viewer copies and white-balance previews | `clean --cache` (always safe, rebuilt on demand) |
| `_dupes/` | duplicates and weaker shots the scan picked, moved aside by `apply` | `clean --dupes` (**permanent deletion**) |
| `_rejected/` | photos you set aside by hand, moved aside by `apply` | `clean --rejected` (**permanent deletion**) |
| `.photofocus/` | index, report, undo history | `clean --index` |
| `_fixed/` | corrected photos, unchanged photos and videos, i.e. the result | never removed by `clean` |

`clean --all --confirm` removes the first three once you are happy with the result.

## Settings

Environment variables, all optional:

| Variable | Effect |
|---|---|
| `PHOTOFOCUS_RAW_JPEG_POLICY` | What happens to RAW+JPEG pairs: `keep_both` (default), `keep_raw`, `keep_jpeg`. |
| `PHOTOFOCUS_RAW_SOURCE` | Where a RAW's picture comes from: `camera` (default, the full-size JPEG inside the RAW), `auto` (that JPEG, RawTherapee for photos corrected a long way), `engine` (convert with RawTherapee) or `develop` (the plain built-in converter). |
| `PHOTOFOCUS_RAWTHERAPEE` | Full path of `rawtherapee-cli`, when it is not found by itself. |
| `PHOTOFOCUS_TOOLS` | Extra folders to search for exiftool and ffmpeg. |
| `PHOTOFOCUS_MODELS` | Folder holding the face and pose models, instead of `~/.cache/photofocus-models`. |
| `PHOTOFOCUS_WORKERS` | How many photos are worked on at once (scan, auto adjust, writing copies, TIFF export). By default the app uses every core but one, and for RAW conversions as many as the computer's memory holds; `1` means one at a time. |
| `PHOTOFOCUS_PYTHON` | The Python the app starts the engine with, instead of `.venv`. |

## Licence

photofocus is released under the [MIT licence](LICENSE).

It works with other programs that keep their own licences and are run as
separate programs, not built in: [exiftool](https://exiftool.org/),
[ffmpeg](https://ffmpeg.org/) and, optionally,
[RawTherapee](https://www.rawtherapee.com/) (GPL v3). The Python libraries it
uses are listed in `pyproject.toml`, each under its own licence.
