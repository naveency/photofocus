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

Figures these produced are recorded in PLAN.md next to the feature they belong to.
