# Development scripts

Checks used while building photofocus. They are not part of the app or the
installer, and they are not a test suite yet (PLAN.md, item C). All of them work
on **copies** of photos in a scratch folder you name: never point them at the
real test folders, since several delete `.photofocus` or write next to the photos.

Run them from the repository root with the project's Python, with the tools
folder named so exiftool and RawTherapee are found:

```
$env:PHOTOFOCUS_TOOLS = "$env:LOCALAPPDATA\photofocus\tools"
.\.venv\Scripts\python.exe dev\<script>.py <arguments>
```

`<scratch>` below is any empty working folder. Scripts that say `raw16` expect
`<scratch>\raw16` to hold copies of the 16 representative CR3 files (listed in
CLAUDE.md).

| Script | What it does |
|---|---|
| `scan_bench.py <folder>` | Deletes the folder's index, scans it, prints seconds per stage. `--keep` keeps the index (times a rescan). |
| `compare_index.py <a.db> <b.db>` | Compares two indexes of the same folder table by table (hashes, faces, figures, groups). Used to show a change leaves scan results alone: scan, copy `index.db` aside, change the code, scan again, compare. |
| `scan_cancel.py <folder>` | Stops a scan in each slow stage, then scans to the end. Shows how long stopping takes and that no worker thread is left. |
| `engine_e2e.py <scratch>` | The RawTherapee route on four photos from `raw16`: automatic and per-photo source, copies redone when a photo crosses a threshold, 16-bit TIFF export, the refusal to export into the photo folder. |
| `engine_measure.py <scratch>` | Converts all of `raw16` as the app does and prints, against the camera's own JPEG: whole-frame brightness, centre and corner, noise in flat areas, edge sharpness, the corner gain fitted, seconds. |
| `banding.py <scratch>` | Counts unused levels after a strong contrast change, adjusting at 8 bits against 16. |
| `explain_print.py <folder>` | Scans a copy (`--auto` also auto adjusts, `--source auto` sets the RAW source) and prints every sentence the app would show: group lines, the two summaries, each photo's Why panel. For reading the wording of many photos at once. |
| `why_steps.py <scratch>` | Writes `<scratch>\why_steps.json`, which drives the app through the Why panel, the summaries, hover text and `WHY.txt` on `<scratch>\set16` (a copy of `raw16`). |
| `app_steps.py <scratch>` | Writes `<scratch>\steps.json`, which drives the desktop app through scan, RAW source, editor, writing copies and TIFF export on `<scratch>\set16c` (a copy of `raw16`). See "Driving the app" in CLAUDE.md. |
| `skin_measure.py <folder>` | Scans a copy (unless `--no-scan`) and prints, for every kept photo with faces, the main faces' skin (CIELAB lightness, hue, chroma, colour ratios) before and after the automatic white balance; writes `<name>-skin.csv` beside the folder. |
| `skin_check.py <folder>` | On a scanned copy, works out every photo's white balance without and with the skin check (`skin.py`) and prints how many photos skin held back, by how much, and the seconds each took. `-v` lists them. |
| `flow_steps.py <scratch> <name>` | Writes `<scratch>\<name>-steps.json`, which drives the app through the whole flow on any folder `<scratch>\<name>` by its buttons: scan, automatic RAW source, "Auto adjust all", "Write corrected copies", then the editor on the photos with most shadows and most highlights. Prints counts after each step. |
| `looks_steps.py <scratch> <name>` | Writes `<scratch>\<name>-looks.json`, which drives the app through looks and sync on `<scratch>\<name>` by its buttons and dialogs: save a look, copy to a scene, apply to every photo and to ticked ones, the Why line, both undos in either order, auto adjust over a look, written copies, "Undo look" until nothing is left, export, remove and import (the file's path is given, the dialogs are not reached). Prints what every photo has after each step. |
| `faces_steps.py <scratch> <name> <photo>` | Writes `<scratch>\<name>-steps.json`, which drives the app through the flow with the Faces slider in view on `<scratch>\<name>`: scan, automatic RAW source, "Auto adjust all", the editor on the photo given the most Faces (sliders and Why lines), Faces set by hand on `<photo>`, "Write corrected copies". The 16 have no photo that gets Faces from auto adjust: add 7C2A1283 and 179A1265. |
| `frame_steps.py <scratch> <name> <photo to crop> [<photos to tick> ...]` | Writes `<scratch>\<name>-frame.json`, which drives the app through turning, mirroring, leveling and cropping on `<scratch>\<name>`: ticks on the Edit tab with "Rotate right", "Rotate left" and "Flip"; "Level all", "Undo leveling" and "Level all" again; "Auto adjust all" on top; then the editor on one photo: Flip, Crop (the frame dragged by a corner and a side, a shape chosen, "Turn frame", moved past the edge), the Why lines and the crop's Undo, a square crop, Rotate with the crop on; auto adjust again; "Write corrected copies". The frame is dragged with made-up pointer events, not a mouse. |
| `hdr_steps.py <scratch> <name>` | Writes `<scratch>\<name>-hdr.json`, which drives the app through the flow on a folder of iPhone photos `<scratch>\<name>`: scan, "Auto adjust all", the photos taken in HDR found by their Why line, two turned with "Rotate right", one mirrored with the editor's "Flip", one cropped (saved as the editor saves it, the frame not dragged), the HDR line and its help section, "Write corrected copies" twice. |
| `hdr_check.py <folder> [-v]` | After copies are written: checks every copy's HDR against the photo it came from. An untouched copy must be the same bytes; a corrected copy of an HDR photo must hold the gain map where its list says, described the same by XMP and ISO 21496-1, and give the phone's brightness when read back (difference printed in stops); a photo without HDR must get a plain JPEG. Reads only. |
| `review_steps.py <scratch> <name>` | Writes `<scratch>\<name>-review-1.json` to `-5.json`, five sittings on `<scratch>\<name>` with the app closed and started again between them: groups ticked on Review ("Looks right", a changed pick, Enter in the large view), the filters, photos ticked on Edit (through the editor and by the button), a photo left open; the Overview's "Where you left off" and "Continue" to the editor and to the review; a second scan, "Mark all as reviewed", copies written; and (4 and 5, a dozen groups needed) left mid-list and continued there. |
| `adjust_check.py [<scratch>]` | Checks on made-up pictures, no photos needed: a quarter turn and a mirror of an adjustment give the picture turned and mirrored, crop and leveling included; 8 and 16 bits agree; a written JPEG keeps its EXIF block and colour profile; a JPEG lying on its side is written upright; a kept-open exiftool answers as a fresh one. Prints one line a check. The nearest thing to a test so far (PLAN.md, item C). |
| `copies_bench.py <folder> [--source camera\|auto\|engine] [--scan] [--auto]` | Times "Write corrected copies" on a scanned copy as the app runs it (`_fixed` is removed first) and prints a checksum of everything written, to show a change leaves the copies as they were. Run it alternately with the old and the new code: this machine's speed varies by a third from one run to the next. |

Figures these produced are recorded in PLAN.md next to the feature they belong to.
