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
- [x] **2. High-precision pipeline and output.** Process in 16-bit throughout
      (edits on 8-bit data can band in skies) and add a 16-bit TIFF export.
      Done 2026-11-30 for RAW files converted by RawTherapee, the only source
      with more than 8 bits to keep (see E). The camera's JPEG and ordinary
      JPEGs start at 8 bits and are edited as before.
- [ ] **3. Auto tone per scene.** Exposure, highlights, shadows and contrast
      chosen automatically and kept consistent across a burst, as white balance
      already is.
      Auto adjust (0.4.6) does exposure and contrast; highlights and shadows
      are not done. 2026-11-29, after the user found adjusted photos "a
      little on the lighter side": on the 16 representative photos it had
      brightened three by +0.85 to +1.0 stop, two of them portraits that were
      exposed correctly (dark clothes, a black fireplace pulling the middle of
      the picture down; faces at 0.37 and 0.49 of white lifted to 0.48 and
      0.60). Now (`auto.py`): a middle below 0.30 (was 0.38) counts as dark,
      it is brought 0.6 of the way to 0.40 (was 0.7 of the way to 0.45), by
      0.7 stop at most (was 1.0), and with faces only when they are darker
      than 0.35, and never past 0.42. On the same 16: the two portraits are
      left alone, the backlit kitchen gets +0.7. Tuned on those three photos
      only, with the camera's JPEG as source; not tried with RawTherapee.
      Highlights and shadows done 2026-11-30 (`adjust.apply_regions`, two
      sliders in the editor, set by auto adjust). Each pixel gets a gain from
      how light its *surroundings* are (brightness smoothed by a guided filter
      on a 640-pixel copy, so the change stops at edges), in linear light on
      all three colours, bent so black and white stay put. Up to 1.5 stops at
      ±1; shadows act fully on black surroundings, half at 0.3; highlights
      fully on white, half at 0.7. Two things tried and dropped on the 16:
      a narrower range (shadows ending at 0.5 did nearly nothing to faces at
      0.3), and a plain gain that pulled white down too (a bright room went
      hazy grey: 7C2A1343 lost 21 levels of 255 on average). Auto adjust sets
      highlights from the share of the picture whose surroundings are above
      0.8 (from 8%, x1.6, at most -0.5) and shadows only for faces still
      darker than 0.40 after exposure (x5, at most +0.5): dark clothes and dark
      rooms stay dark (7C2A1293, black trousers and sweater, is left alone).
      Both evened out per scene like exposure; below 0.1 nothing is set. On
      the 16: 6 photos get highlights or shadows (7C2A1305, bright kitchen
      behind two faces at 0.30: -0.5 / +0.5; 7C2A1343, white room: -0.45;
      179A1253, a TV screen: -0.3 / +0.1; 7C2A1295 +0.3; 179A1261 +0.15;
      7C2A1282 -0.15). Run in the app from no index: auto adjust 3.6 s,
      copies 40.8 s (38.3 s without), nothing left to write. Cost: 0.63 s on
      a 24 MP JPEG (a lookup table per stop and level), 1.2 s on a 32 MP
      RawTherapee conversion (16 bits, no levels lost). Judged by eye on
      sheets of the 16 and one full-size crop (no halo at a head against a
      window). Limits: on the camera's JPEG a blown window can only go light
      grey, as nothing is kept above white.
      Highlights from the RAW, same day (asked by the user: "if you need to
      do something with rawtherapee, go ahead"). RawTherapee rebuilt clipped
      highlights already, but its curve, matched to the camera's, cut them
      at white again. Now Highlights below 0 also switch on RawTherapee's
      highlight compression in step (`rawengine.compression_for`: 300 at
      -1, 150 at -0.5), and under `auto` a photo with Highlights at -0.3 or
      lower and 1 % or more of its camera picture above 0.96 is converted by
      RawTherapee ("bright areas brought down, with blown highlights to
      bring back"). Tried on five photos with windows, a white room and a
      TV, converting with no adjustment: compression 300 took pure white
      from 3-17 % of the picture to under 1 %, 100 only to 2-11 %;
      converting a stop darker and lifting back with the exposure shoulder
      left 1-9 % and darkened more. Faces moved by under 0.02 of white.
      Where the sensor itself clipped (a window in 7C2A1305) rebuilt colour
      shows as faint patches instead of white; "Blend" keeps them neutral
      where "Coloropp" tinted them, so Blend is used when compressing, and
      Coloropp as before otherwise (a conversion without compression was
      checked to be identical to the earlier one, to the bit, so no copy
      is redone). In the app on the 16, from no index, after Auto adjust
      all: 4 converted by RawTherapee (179A1253, 7C2A1305, 7C2A1343 for
      highlights, 7C2A1280 for exposure), copies in 62.9 s (40.8 s before),
      nothing left to write. Pure white in the bright part, written copy
      against the camera's JPEG with the same adjustment: 7C2A1305 56 % to
      26 %, 7C2A1343 26 % to 17 %, 179A1253 (a TV) 67 % to 52 %; detail
      comes back in the kitchen and on the screen. The price: RawTherapee's
      colour is a little cooler and less saturated than the camera's (seen
      on the TV), as found before. Not tried: compression on other cameras
      and lenses, and the -0.3 threshold beyond these photos.
      Every shoot on the second machine, same day (asked by the user): copies
      of all seven folders in Downloads (2,779 photos: CR3 from both
      cameras indoors and in harsh sun, krc's flash JPEGs, iPhone HEIC, old
      phone photos and scanned prints), scanned and auto adjusted from a
      script, then before/after sheets looked at. Outdoor sun (riverside):
      shadows lift faces in shade, highlights stay at -0.1 to -0.2. krc:
      -0.15 to -0.4 on the bright walls, quiet and right. The fault found:
      light pictures whose brightest parts never reach white (faded prints,
      a soft white background behind a portrait, 179A1046 in jla) got up to
      -0.5 and only turned greyer. Highlights now need the picture's 99th
      percentile, after exposure and contrast, at 0.95 or more for full
      strength, fading to nothing at 0.90. Photos given highlights went 335
      to 273 and 328 to 263 in the two phone folders, 4 to 0 in jla, 19 to
      15 in krc (four darker shots that had it only from their scene), 43 to
      34 in riverside; Thanksgiving (the 16) unchanged, so no app run again.
      Shadows: about a quarter of the phone photos (190 of about 820 each)
      get the full +0.5. Looked at large, these are faces at 0.26-0.31
      after exposure, and the lift helps or is neutral, so left as is; the
      same rule gives iPhone party photos (Dallas) +0.3 to +0.5. Not tried:
      the app flow on these folders (script only), a shoot of very light
      skin in shade (whether 0.40 is too high for it).
      The app flow on every shoot, 2026-11-30 (`dev/flow_steps.py`: open,
      "Scan this folder", automatic RAW source, "Auto adjust all" and its
      dialog, "Write corrected copies", the editor on the photo with most
      shadows and most highlights), on copies of the six folders now in
      Downloads, each from no index. Kept photos / adjusted / seconds for
      scan, auto adjust, copies: jla 13 / 6 / 4, 1, 5; krc 82 / 60 / 27, 8,
      19; Dallas (HEIC) 16 / 14 / 15, 4, 6; Thanksgiving 111 / 47 / 19, 9,
      52 (5 by RawTherapee); riverside 215 / 78 / 43, 24, 285 (59 by
      RawTherapee); the Google Takeout 827 / 567 / 45, 76, 50. Nothing left
      to write in five; every index passes SQLite's integrity check. Three
      things found:
      (1) *Good photos skipped as "could not be read"*: 2 in Thanksgiving, 3
      in riverside, always among the first in the Edit grid. The grid and
      auto adjust make the same cached preview at the same moment, and
      Windows refuses to replace a file another thread has open
      (`imaging._save_whole`); auto adjust took the refusal as a photo it
      could not read. A script never showed it, since no grid is loading
      there; with the grid's requests imitated it did. Now the refusal
      counts as done when the picture is there. After: 0 skipped in both, in
      the app, and in 14 imitated runs. (One of those runs, before the
      cleanup of the script was made strict, ended with a malformed index;
      11 runs since and all six app runs are sound. Taken as the script
      deleting an index in use, not shown to be.)
      (2) *A scene's exposure given to a photo whose faces are lit.* Old
      flash photos a minute apart share a scene: DSC01917, face at 0.80,
      got +0.35 with the others, DSC01883 (0.57) too. The rule from
      2026-11-29 (faces not lifted past 0.42, not darkened below 0.55) now
      also holds for the scene's value (`auto._for_faces`), and the Why panel
      says so. Held back: 3 in the Takeout, 2 in riverside, 1 in
      Thanksgiving, 0 elsewhere; no other photo's exposure changed.
      (3) *Faces in shade left alone in long scenes.* Shadows took the
      scene's middle value, and a scene chains shots under 90 seconds apart:
      22 shots in the Thanksgiving living room, 24 at the riverside. Where
      most of them need no lift, the ones with dark faces get none: 37 of
      215 at the riverside and 12 of 111 at Thanksgiving wanted +0.3 or more
      and got at least 0.25 less (5 of 82 in krc, 25 of 820 in the Takeout).
      7C2A1305, +0.5 in the 16, gets 0 in its real folder: the 16 have no
      long scenes, so they flatter this. Side by side, the photo's own value
      is the better picture in every one looked at (16). The owner chose
      each photo's own ("Do it"), judged at the exposure and contrast the
      photo ends up with (`auto._shadows_for`). Tried alone first, that made
      bursts uneven: of 43 riverside pairs taken within 3 seconds, 9
      differed by more than 0.25 (0 against +0.5), because a face is found
      in one frame and missed in the next, or another face is the one
      measured (a bag of ice once). So frames no more than 3 seconds apart
      (`_BURST`, a chain) share the middle value of those with faces, and
      the Why panel says which. In the app, all six again from no index:
      every pair within 3 seconds has one value (43 riverside, 38 Takeout,
      5 Thanksgiving, 2 Dallas, 1 krc); photos given shadows went 22 to 37
      at Thanksgiving, 34 to 67 at the riverside, 5 to 16 in krc, 3 to 3 in
      jla, 13 to 13 in Dallas, 361 to 344 in the Takeout (fewer got a
      neighbour's lift than lost one); photos left 0.25 or more short of
      their own value: 4 at the riverside, 7 in the Takeout, 0 elsewhere,
      all in bursts. Times as above; nothing left to write; indexes sound.
      Exposure, contrast and highlights are still the scene's. Not tried:
      another burst length than 3 seconds; the lifted copies looked at
      full size (sheets only).
      Very light skin in shade, and faces against a lighter background
      (2026-12-01, asked by the user: "check the photos in downloads folder
      if you have any light color skin"). Every main face in the six shoots
      measured (about 3,700, read only): the riverside has a light-skinned
      family backlit in open shade (7C2A1717-1720, faces at 0.30-0.34) and a
      light-skinned woman between two dark-skinned men (7C2A1740-1741, 0.55
      against 0.13-0.15). Nothing else very light. What auto adjust did with
      them: the mixed group was right (Shadows +0.5 for the men's faces moved
      hers 0.55 to 0.56: shadows work on dark surroundings, so a light face
      beside dark ones is left alone), but the family got Shadows +0.40-0.45
      and their faces moved only 0.32 to 0.34. Shadows hardly reach a face
      whose surroundings are a bright park, and exposure was left alone as
      the middle of the picture (0.46-0.50) is not dark. Not skin: the same
      happens to any face in shade against a lighter background.
      Now (`auto.fill_for`, "backlit"): when the *lightest* main face is
      below 0.35, the picture's middle is 0.12 or more lighter than it, and
      the biggest face is at least 0.07 of the long side wide, exposure lifts
      that face 0.6 of the way to 0.42 (at most 0.7 stop), and highlights go
      down by 0.6 of the lift (at most -0.5) so the background stays where
      it was. Judging by the lightest face means one well lit face rules it
      out: the light is fine and darker faces are darker skin (7C2A1740 is
      untouched). The lift is each photo's own, not the scene's, shared
      within a burst like shadows; the scene's shared exposure, contrast and
      highlights are worked out from what each photo would have had without
      it. The Why panel says "The faces are in shade against a lighter
      background (the lightest face at 34 of 100, a typical spot at 50 of
      100): brightened for the faces, with bright areas held down so the
      background stays as it was", and the summary "had faces against a
      lighter background brightened".
      Tried and changed on the way, all six shoots auto adjusted by script
      with the previous commit and with this, side by side on sheets: with
      no size limit 233 photos changed, most of them people small in a sunny
      field or on a bike under a helmet (riverside), whose face is never
      what the photo is of, and +0.7 there washed out the grass; the face
      sizes split cleanly (distant figures 0.058 and smaller, the family and
      close portraits 0.079 and up), hence 0.07. A gap of 0.15 missed
      7C2A1720 (0.13). Two bugs found by the comparison and fixed: photos
      the scene darkened lost it (a lift of 0 counted as more than -0.5),
      and a backlit photo's lift leaked into its scene's shared values.
      Now, against the previous commit: changed only where backlit, none
      darker: jla 1 of 13, krc 0 of 82, Dallas 0 of 16, Thanksgiving 12 of
      111 (portraits on the sofa against the windows), riverside 7 of 215,
      Takeout 55 of 820 (phone portraits against a wall or the sky). The
      family's faces 0.32 to 0.37 and 0.30 to 0.36 (+0.45 and +0.5 stop,
      highlights -0.3), the park kept. Time to auto adjust the Takeout: 108
      and 113 s before, 114 and 114 s now. In the app from no index on the
      16: scan 4.6 s, auto adjust 2.2 s (10 of 16 adjusted, 2 "against a
      lighter background": 7C2A1305 now +0.45 / -0.5 / +0.3, was 0 / -0.5 /
      +0.5; 7C2A1295 +0.4 / -0.25), copies 37.3 s, 4 by RawTherapee, nothing
      left to write, index sound. Screenshots looked at.
      Not tried: very light skin beyond one family (the rule does not read
      skin tone, so it should not matter, but it is one family); full-size
      copies (sheets and the editor only); the 0.12 / 0.07 / 0.6 figures
      beyond these shoots. Not done: people small in a scene stay as dim as
      before.
      (Done 2026-12-03 with a lift for the faces alone: see "Faces brightened
      by themselves" under item 6.)
      Also found: the app's screenshot aid stopped at the first capture that
      failed (UnknownVizError, the screen locked); it now says so and goes
      on (`app/main.js`). Once, a scratch copy's index was "malformed" right
      after a script's scan and auto adjust ended on an error in the script;
      three runs since were sound and it did not happen again (the second
      such case, see above; cause not found).
- [x] **4. Looks and sync.** Save a set of adjustments as a named look; apply it
      to a scene, a selection or the whole folder.
      Done 2026-12-02 (asked by the user: "do item 4"; `looks.py`; released
      in 0.4.19). *Looks are kept in the folder they were made in* (option
      `looks` of its index), decided by the owner the same day ("keep the
      looks in the folder and give the option to export them"); the first
      build kept them with the app, as upload destinations are. To use them
      on another shoot: "Export looks" in the "Apply a look" dialog writes
      them to a file (a save dialog, in Documents to begin with), "Import
      looks" in the other folder reads it (also offered when the folder has
      none); an imported look of a name the folder has replaces that one.
      What a look did to the photos is ordinary adjustments in the index,
      with the reason and the undo.
      *A look carries only the settings ticked when it was saved*, and
      applying it sets those and leaves each photo's other settings alone:
      a look of warmth and saturation goes over the exposure, shadows and
      leveling auto adjust gave each photo. Leveling and rotation are never
      part of one. Sync is the same without a name: ticked settings of one
      photo copied to others. Ticked to begin with in both dialogs: what is
      set on the photo other than by auto adjust (`looks.by_hand`).
      In the app: the editor has "Looks and sync" under the sliders (a list
      to give the photo a look, "Save as look", "Copy to other photos" with
      its scene, the photos ticked on All photos, the photos the Edit tab is
      narrowed to, or every other kept photo as the target; this replaces
      "Apply to all N photos of this scene", which copied every setting);
      the Edit grid has "Apply a look" (every kept photo, ticked, or shown
      only; a look can be removed there) and "Undo look (N)"; All photos has
      "Apply a look" for the ticked photos. The grid's tag names the look
      ("Warm evening", "auto + Warm evening", "synced"). The Why panel says
      'The look "Warm evening" set Warmth +20 and Saturation +10' or 'Copied
      from 7C2A1346: ...' with an Undo that puts those sliders back; a second
      look over a first keeps the first's line for what it still holds. The
      help page has a section.
      *With auto adjust* (`auto.run`): a photo with nothing on it but a look
      is not the user's own work, so "Auto adjust all" adjusts it too, and
      what the look set stays (a look's contrast is not overwritten, and
      nothing is said of that value as auto adjust's). Each of the two undos
      works without the other, in either order (`looks.carry`: when one
      changes a photo the other holds an undo for, that record follows).
      "Undo look" puts back the last look or sync, and pressed again the one
      before, up to 20 back (asked by the owner: "any number of looks should
      be undone if required... select a reasonable limit"; `looks.LEVELS`,
      and 20,000 photo records in all, `looks.RECORDS`, so a folder of
      thousands keeps fewer levels: about 450 bytes a record, read with
      every list of photos). A photo changed since keeps what it has; the
      button's hover text and the message after each undo name what comes
      next. Auto adjust's changes follow down the whole list
      (`looks.carry_all`). Also changed: a photo auto adjust leaves exactly as
      it was (only turned, or only a look) is no longer counted as adjusted
      by it.
      Through the app on the 16, from no index, three times
      (`dev/looks_steps.py`, 104 steps, by the buttons and dialogs): scan,
      automatic RAW source, "Apply a look" with none saved (says how to make
      one), Auto adjust all (10 of 16), warmth +20 and saturation +10 on an
      auto-adjusted photo of a scene of three, Save as look (only those two
      ticked, exposure and the rest not), Copy to its scene (2 photos), the
      look to every kept photo (13 changed, 3 had it; exposure, shadows and
      angle of all 16 unchanged), the Why line and its Undo (sliders back to
      0), Undo auto adjust under the look (8 put back, 2 changed by hand
      left; the look still on 14 and still undoable for 12), Auto adjust all
      over the look (dialog "14 photos", 8 adjusted, same exposures as the
      first time), Undo look (12 put back, auto adjust's values and its undo
      of 8 intact), the look again, Write corrected copies (16 written in
      33 s, 4 by RawTherapee, nothing left), a second look (contrast +20,
      saturation -100) on 3 photos ticked on All photos (ticks cleared
      after), 4 copies shown as out of date, the second look from the
      editor's list on a photo that had the first (two Why lines), copies
      again (5 redone, 11 already done, nothing left to write), a look
      removed (photos keep it). Screenshots looked at: both dialogs, the
      grid's tags, the editor's box and Why lines. By script on the same
      index: auto adjust run again keeps the second look's contrast on its 4
      photos; a look to all 16 and its undo take 5 and 7 ms and leave every
      adjustment as before; SQLite's integrity check passes.
      Again through the app on the 16 from no index after the move to the
      folder (144 steps), all of the above with the same figures, then:
      "Undo look" pressed until the button went, four times (the look from
      the editor's list, 1 photo; the second look, 3; the first look, 12
      with 1 changed since left alone; the copied settings, 2), leaving only
      the two photos set by hand and auto adjust's 8 with its undo; the
      looks exported (2 written), both removed (photos keep their
      settings), the box for a folder with none (it offers the import), the
      file imported (2 back), imported again (2 replaced, still 2). The
      app's own data folder had no file of looks. By script: 25 looks one
      over the other on 16 photos keep 20 levels (145 KB in the index), 20
      undos take 0.2 s and stop at what the fifth look set; a file that is
      not JSON, not a file of looks, or empty is refused in words.
      Found and fixed on the way: the Auto adjust dialog counted photos with
      a look as "adjusted yourself"; a second look made the Why panel credit
      the first look's settings to "you".
      Not tried: a folder of hundreds or thousands (the dialogs and one
      request for all of them); a look carrying exposure or highlights
      against auto adjust in the app (contrast only, by script); ticked
      photos that include set-aside files and videos (the engine leaves them
      out; not clicked); replacing a look by saving one of the same name
      (the dialog warns; not clicked); a real mouse and keyboard (clicks
      and typing were sent to the page). Not done: renaming a look or
      changing what it carries (save again under the same name); looks that
      come with the app (a black and white, say); choosing which looks to
      export (all of the folder's go). Not tried for export and import: the
      two file dialogs themselves (the path was given to the functions
      behind the buttons), a file from a second real folder (the same
      folder's file was read back), a folder of thousands at the limit of
      records.
- [x] **5. Auto straighten and crop.** Detect the horizon and level it. *Covers
      the earlier "straighten" item.* Done 2026-12-03 with the leftovers below
      (several at once, flipping, cropping by hand, leveling a folder).
      Rotate (2026-11-29, asked by the user, with the Colour tab renamed
      Edit since it is no longer colour only; the tab is still `colour` in
      the code). "Rotate left / right" in the editor turns the copy a quarter
      turn at a time (`turn` in `adjust.py`, 0 to 3, applied before
      leveling). Like leveling it is each photo's own, not shared across a
      scene. A photo that is only turned still gets auto adjust, and stays
      turned. Run in the app on three CR3: turned, auto adjusted, written
      (4640 x 6960 from 6960 x 4640). Not done: turning several photos at
      once from the grid, flipping, cropping by hand.
      The leftovers, 2026-12-03 (asked by the user: "do all the photo quality
      items"; not released yet).
      *Flip and crop* are new settings of a photo (`adjust.py`: `flip`, and
      `crop_l`, `crop_t`, `crop_r`, `crop_b`, each a share of the picture cut
      from that side). The order is fixed: turn, mirror, level, crop, then
      tone. Like the turn and the angle they are each photo's own, never part
      of a look or a sync. In the editor: "Flip" beside the Rotate buttons,
      and "Crop", which shows the whole picture with a frame over it: drag a
      corner, a side, or the inside; a shape can be held (the photo's own,
      square, 5:4, 4:3, 3:2, 7:5, 16:9) and "Turn frame" swaps upright and
      lying; "Whole picture" takes the crop off; "Done" shows it cropped. A
      crop goes round with the picture when it is rotated or mirrored
      afterwards, and a mirrored picture's leveling runs the other way
      (`adjust.quarter`, `adjust.mirrored`; the page does the same sums). The
      Why panel says "You mirrored it left to right." and "You cropped it:
      20 % of the picture is kept (cut 47 % from the left, ...)", each with
      its Undo.
      *Several at once.* The Edit grid has the ticks of All photos (the same
      ticks) and a bar: Rotate left, Rotate right, Flip for the ticked photos
      (`/api/frame`, `auto.reframe`), and Level.
      *Leveling a folder.* "Level" turns level the ticked photos that lean,
      or every kept photo when none is ticked ("Level all"), and changes
      nothing else about them (job `level`, `auto.level_all`). A photo
      already leveled, or cropped, is left as it is. "Undo leveling" unturns
      those that still have the angle it gave.
      *None of this is tone.* A photo that is only turned, mirrored, cropped
      or leveled is still auto adjusted, and keeps its frame and its angle
      (a cropped photo keeps its angle in any case: the crop was drawn on the
      picture as leveled then). The first build missed this: after "Level
      all", auto adjust said "4 you had adjusted yourself left alone". And
      the undo records of auto adjust and of looks follow such a change
      (`auto._follow`, `auto.framed`), from the grid or the editor: a photo
      auto adjusted and then cropped is still "auto", and both undos work.
      *Through the app* on the 16 (`dev/frame_steps.py`, 73 steps, from no
      index): 3 photos ticked, rotated right (turn 1), left (nothing set
      again), flipped and back; "Level all": 4 of 16 turned (3.3, -1.1, -1.5,
      -0.5 degrees; 12 had nothing clear enough), 1.5 s; "Undo leveling (4)":
      0 turned; "Level all" again; "Auto adjust all": 7 of 16 adjusted, 9
      needed nothing, none "left alone", both undo buttons shown; in the
      editor on 7C2A1343: Flip ("Mirrored"), Crop, the frame dragged by a
      corner and a side, 3:2 held while dragged (width to height 1.500),
      "Turn frame" (0.667), moved, and dragged far past the edge (stops at
      it); Done: the picture shown 514 x 770; the crop's Undo in the Why
      panel; a square crop (512 x 512); Rotate right and left with the crop
      on; auto adjust again leaves frame and "auto" as they were; copies: 16
      written in 23 s (3 by RawTherapee), nothing left to write, index sound.
      The written copy of the cropped photo is 2546 x 2549 with the camera
      and date in it; the leveled ones are trimmed (6416 x 4276 from 6960 x
      4640 at 3.3 degrees). Screenshots looked at (the tick bar, the frame
      with its handles and thirds, the cropped picture).
      Checks without photos (`dev/adjust_check.py`): a quarter turn or a
      mirror of an adjustment gives exactly the picture turned or mirrored,
      crop included, four turns give the start again; 27 checks pass.
      Found on the way: *a JPEG that lies on its side by its EXIF was
      adjusted as it lies*. For such a file (a camera's upright JPEG; krc has
      them) the Faces lift looked for faces sideways and found none in the
      written copy, though the preview showed it. Written copies of JPEGs are
      now made upright first (`fix._correct_image`), which a crop needs in
      any case. Checked on a made-up file only.
      Not done, not tried: the frame dragged with a real mouse or a touch
      screen (made-up pointer events only); a crop given to several photos;
      the square is square to within 3 pixels of 2500 (the frame is drawn on
      a 1400-pixel picture); typing a size; a crop is not shown on the level
      grid; "Level" on a folder of hundreds (16 here); arrow keys while the
      frame is up still go to the next photo.
- [ ] **6. Face-aware corrections.** Expose for faces and protect skin tones when
      correcting white balance (faces are already detected); subject and sky
      masks from a local model later.
      (State 2026-12-03: exposing for faces, skin and white balance, the
      magenta faces on Fluorescent, and a mask of each person's skin are all
      done, see below. What is left of this item is masks for other things: a
      sky, a whole subject.)
      Exposing for faces is done under item 3 (exposure and shadows judged on
      faces). Skin and white balance done 2026-12-01 (asked by the user; the
      owner agreed beforehand: main faces only, skin only holds a correction
      back and never pushes one, bursts share the decision, masks later and
      separately). Measured first (`dev/skin_measure.py`) on copies of all six
      shoots: the main faces' skin in CIELAB, as the camera made it and after
      the automatic white balance, about 1,140 photos with faces. Skin hue in
      the camera's colour is 47-50 degrees in every shoot. What the correction
      does to it: Thanksgiving, jla, Dallas, riverside, the Takeout barely
      move it; krc (flash, a wall of pink, orange and gold cloth behind
      everyone) loses a quarter of its colour on all 46 photos shot on Auto
      (chroma 38 to 28: faces paler and greyer side by side, every one of five
      looked at), and its 34 shot on Fluorescent go from magenta to grey.
      Two rules tried and dropped, by simulation on those figures and sheets:
      (a) *keep skin inside a normal range* (hue 30-68, saturation range):
      what it caught outside krc were bad readings (a flower taken for a
      face, a face behind arms, a tiny bright face) and it held back
      7C2A1697, where the full correction is right (grass the Shade preset
      made yellow); krc's Auto photos stay "in range", so it missed them.
      (b) *move skin no more than 6 for every photo*: right for krc, wrong
      for riverside, where 20 photos shot on Shade in sunshine need their
      full cooling (looked at: held back they stay too warm).
      What was kept (`skin.py`): only when the camera chose its own white
      balance, and the main faces read as ordinary skin (hue 35-62, chroma
      0.3-0.9 of lightness, lightness 20-80, chroma 8 or more), the automatic
      correction is shortened along its own direction until the faces' colour
      moves no more than 6 (a*, b*). A preset is no evidence: it may be what
      is wrong. The share kept is evened out like the correction itself
      (`fix._hold_for_skin`): three quarters the scene's middle value, one
      quarter the burst's (frames 3 s apart or less); photos without faces
      take their scene's. Skin is read from the picture the estimate already
      loads (about 1500 px for a camera JPEG), so the cost is the face
      detection only. The Why panel says "Only 48 % of the change the picture
      seemed to need: the faces in it look natural in the camera's colour,
      and more would pull them grey." Not shown for a RAW the app develops
      itself (no camera picture to judge by).
      Run with the real code on the six scanned copies (`dev/skin_check.py`):
      held back / kept: krc 44 / 82 (to 47-90 %, middle 55 %; 10 without
      faces of their own), Dallas 4 / 16 (80-93 %), Takeout 24 / 822 (72-97 %),
      Thanksgiving 1 / 111 (93 %), jla 0 / 13, riverside 0 / 215; no photo's
      colour changed without a hold. Sheets of the held-back photos in every
      folder looked at: in krc the held-back version is the best of the three
      (camera's, full, held back), elsewhere it sits between the two and
      nothing looked worse. Time to work out the white balance of a whole
      folder: Takeout 41.2 s to 62.5 s (822 photos); one earlier run took
      1026 s and did not happen again, run alone, nor in batches of 200 or
      of one photo (cause not found; a busy machine is the guess). In the app
      from no index: the 16 representative photos, the whole flow, copies in
      33.6 s, 4 by RawTherapee, nothing left to write, unchanged (none of the
      16 is held back); krc, scan 27.9 s, auto adjust 10 s, 82 copies 21.7 s,
      nothing left to write, the copies recorded with the held-back values
      (179A0950: red -0.32 / blue +0.23 to -0.15 / +0.11) and the
      Fluorescent ones untouched, the Why panel showing the sentence above,
      index sound.
      Copies written before this keep their colour: a folder's copies are
      redone when their adjustments change, not when the automatic white
      balance does. Not done: the krc photos shot on Fluorescent (magenta
      faces made grey); shortening cannot help them, they would need warmth
      added, which skin was agreed not to do. Not tried: very light or very
      dark skin beyond these shoots (the reading's range was set on them), a
      shoot with mixed light from two sides, other face detectors' misses.

- [x] **Review of items 3 and 6, 2026-12-01** (asked by the user: "check the
      photo quality changes once and see if there are any other improvements").
      Nothing changed in the code. Copies (hard links) of jla, krc,
      Thanksgiving and riverside scanned and auto adjusted by script with the
      automatic RAW source, then every kept photo (420) rendered as shot and
      as adjusted at 1024 px, measured (brightness, pure white, faces'
      brightness and skin colour, colour corrections), and sheets of what
      stood out looked at. RawTherapee photos were judged on the quick
      picture, not a conversion. Found, worst first:
      (1) *Colour on a preset is judged by the picture alone, and the camera
      knows better.* The EOS R stores what its own automatic white balance
      measured in every file, also when a preset was used
      (`WB_RGGBLevelsAuto` against `WB_RGGBLevelsAsShot`). krc's 34 photos on
      Fluorescent: the camera's measurement asks for red +0.26, blue -0.38
      (log gains: warmer), the app applied red -0.31, blue -0.27 (greener),
      further from the camera's than doing nothing on all 34; this is the
      "magenta faces made grey" left open under item 6. jla's 2 on
      Fluorescent: asked +0.02 / -0.09, applied -0.20 / -0.16, skin hue 51 to
      65 degrees (yellowish), worse than as shot by eye. The EOS R6 Mark III's
      files give no such measurement with exiftool 13.64, only the preset
      tables (Daylight, Shade, ...). For riverside's 84 on Shade in sunshine
      the table says Shade to Daylight is red -0.15, blue +0.16; the app's
      middle value is -0.21 / +0.18 and 34 are within 0.08, but 12 are more
      than 0.2 out, ten of them one scene of dry grass (7C2A1690-1699: up to
      -0.33 / +0.57, the picture's colourfulness 0.31 to 0.13, grass grey,
      skin chroma 44 to 21). The earlier note that 7C2A1697's full correction
      "is right" does not hold against the table. 7C2A1634 (the user asked
      whether the brown jacket looked right corrected): applied -0.164 /
      +0.138, the table's -0.147 / +0.163; the RAW developed plainly at the
      Daylight figures gives the jacket chroma 14.6, the app's gains 17.0, as
      shot 19.0: the corrected jacket is what Daylight would have given, a
      little warmer. To do: use the camera's measurement where the file has
      it; where it has not, hold a preset's correction to what the tables
      allow (or to the folder's middle value for that preset and camera).
      (2) *Darkening turns white grey.* Exposure below 0 is a plain gain
      (`adjust._tone_curve`), so on the camera's picture white comes down
      with everything else. jla 179A1045, a light portrait against white:
      -0.5 stop, pure white 4.4 % of the picture to none, face 0.60 to 0.51,
      duller than as shot. The only photo of 420 that auto adjust darkened.
      To do: keep white where it is when darkening (the bend brightening
      uses works both ways), or do not darken a light picture whose face is
      under about 0.65.
      (3) *Shadows hardly reach the faces they are set for.* 117 photos got
      Shadows; at the full +0.5 faces move 0.03 to 0.04 (0.22 to 0.26, 0.26
      to 0.29). After auto adjust faces are still under 0.30 in 28 riverside
      photos, 5 at Thanksgiving, 4 in krc, most of them small in the frame
      (under 0.07 of the long side, so no lift for faces in shade either):
      the open "people small in a scene stay dim". Not tried: a stronger or
      face-centred lift.
      (4) Seen and fine: no photo's faces made brighter than 0.72 by the app,
      skin clipped more in one photo only, frames within 5 seconds treated
      differently in 5 pairs of riverside (4 or 5 seconds apart, outside the
      3-second burst), Thanksgiving's and krc's Auto photos as recorded
      before.
      Findings 2 and 3 are dealt with below (2026-12-03), finding 1 in the
      entry after that.
- [x] **Faces brightened by themselves, and darkening keeps white** (findings
      2 and 3 above; 2026-12-03, asked by the user: "work on 1"; version
      0.4.20).
      *A new slider, Faces* (`adjust.face_map`, 0 to +100, 1.5 stops at
      full): the main faces of the picture are brightened and nothing else.
      They are found each time the picture is made (YuNet alone,
      `faces.main_boxes`, on a 1024-pixel copy whatever the picture's size,
      0.02 s); each gets an oval a little larger than its box, fading out,
      fitted to the picture's edges by the guided filter highlights and
      shadows use, and the lift joins theirs in one pass (`apply_regions`),
      at 8 and at 16 bits. Every face gets the same lift, so they keep
      their tones against each other. No new model: a people-and-skin
      segmentation model was the other way in and was not tried.
      *Auto adjust sets it* (`auto._faces_for`) for what is left once
      exposure, contrast and shadows are set: when the lightest main face is
      then still under 0.36, the faces go 0.6 of the way to 0.42, by one stop
      at most (+65), in full from 0.30 down and less just under 0.36 so two
      like frames do not jump apart. Judged on the lightest face, as a
      backlit picture is: one well lit face means the light is fine and
      darker faces are darker skin. Each photo's own, shared within a burst
      of 3 seconds like shadows, except that a frame whose lightest face is
      clearly lit (0.45) neither takes nor gives (first built without that:
      7C2A1646, a face at 0.86, got its neighbour's +15).
      *Darkening* (`adjust._tone_curve`): exposure below 0 now follows the
      bend brightening uses, so the middle comes down and white stays. And
      auto adjust darkens only when the faces are above 0.65 (was 0.55).
      jla 179A1045 at -0.5 stop, released code against this: pure white 5.8 %
      of the picture as shot, to none against 2.4 %; the brightest hundredth
      0.99 to 0.85 against 0.98; the face 0.59 to 0.50 against 0.52. Auto
      adjust now leaves its exposure and sets Highlights -50 (white 1.8 %,
      face 0.56), which looks better than either on the sheet.
      *Measured* on hard-linked copies of four shoots, scanned and auto
      adjusted by script with the released code and with this, every kept
      photo then rendered at 1024 px as adjusted and its main faces read
      (RAW from the camera's JPEG). Photos whose lightest face is under 0.30
      after auto adjust, before and now: riverside 18 and 5 (of 131 with
      faces), Thanksgiving 3 and 2 (of 97), krc 2 and 0 (of 79), jla 1 and 0
      (of 11); by the middle face 27 and 14, 6 and 4, 2 and 1, 1 and 0.
      Given Faces: riverside 33 of 215, Thanksgiving 7 of 111, krc 3 of 82,
      jla 1 of 13. A typical one: lightest face 0.26 to 0.32 at +55, 0.22 to
      0.30 at +65. Nothing else in any photo's adjustment changed, 179A1045
      apart. Still under 0.30: faces that start very dark (7C2A1788 0.09 to
      0.13, 7C2A1283 0.14 to 0.19) and photos where no face was found when
      auto adjust read them (7C2A1671). Before and after sheets of all 44,
      with the faces enlarged, looked at: brighter faces, no halo or glow
      seen at that size; the lift is mild on purpose.
      Cost on a 24 MP JPEG: 0.8 s for Faces alone (as for Shadows alone), 1.0 s
      for both; 1.8 s at 16 bits. Auto adjust takes as long as before:
      riverside 54 and 54 s with the released code, 54 and 44 s with this,
      run one after the other while an app run went on beside them (alone,
      40 to 44 s with this on three runs).
      The looks flow (`dev/looks_steps.py`) run again through the app on
      the 16: the same figures as for 0.4.19 at every step, with Faces
      listed in both dialogs.
      *Through the app* (`dev/faces_steps.py`) on the 16 and two photos that
      get the lift (7C2A1283, 179A1265), from no index: scan 5.2 s, automatic
      RAW source, "Auto adjust all" 3.8 s (12 of 18 adjusted; the summary
      says "2 had the faces themselves brightened"), the editor on 7C2A1283
      (Faces +65 on its slider, the Why line "Faces +65: the faces were still
      in shade (14 of 100 with the other changes; about 40 looks well lit).
      Only the faces are brightened, so the rest of the picture stays as it
      is."), Faces set to +60 by hand on 179A1245 ("You set Faces to +60"),
      copies in 33.9 s (5 by RawTherapee), nothing left to write, index
      sound. In the written copies, full size: 7C2A1283 (RawTherapee, 16
      bits) face 0.07 as shot to 0.24; 179A1265 faces 0.12, 0.21, 0.24 to
      0.20, 0.30, 0.33; 179A1245 0.51 to 0.62. Screenshots and two full-size
      crops looked at.
      Limits and not tried: only the head is lifted, not arms or the rest of
      a person; the slider does nothing, and says nothing, on a photo where
      no face is found; a face found in the preview and missed in the copy
      (or the other way) would make them differ, not looked for; a
      dark-skinned person well lit and alone in a photo would be read as in
      shade, as the exposure and shadows rules already do (none in these
      shoots to try); the Undo beside the Faces line and a look carrying
      Faces were not clicked; copies written by an earlier version with
      exposure below 0 are not redone, though they would now come out
      lighter in the whites; the figures (0.36, 0.30, one stop, 0.45) are
      set on these four shoots.
- [x] **The lift follows the person's skin, not an oval on the head**
      (2026-12-03, the first limit above; not released yet). With the face
      goes the rest of that person's bare skin: neck, arms, hands, feet. A
      fourth model marks it (`faces.skin`: MediaPipe's "selfie multiclass",
      16 MB, fetched by setup like the others and bundled by the build). For
      each main face the part of the picture where the rest of the person can
      be (3.5 face widths to each side, 1.5 face heights above, 8 below) is
      given to it; of what it marks as a person only the part joined to the
      face is taken, and of that the skin. Clothes and hair are left: dark
      clothes are meant to stay dark. The middle of the face is lifted in any
      case (eyes, glasses, lips are not "skin"). Where the model cannot be
      used, or sees no skin at a face, that face gets its oval as before.
      Tried first, on three photos side by side: skin alone, and skin with
      four tenths of the lift on the rest of the person. Skin alone was kept.
      *The model is wrong sometimes*, so what it marks is checked against the
      face it belongs to (`adjust._skin_of`): near the face's own colour
      (within 14 in CIELAB a, b; nothing beyond 28), not in better light than
      the face (an arm in the sun beside a face in shade needs no lift:
      nothing when 0.25 lighter), and no patch longer than 6 face heights.
      Each was added for something seen: riverside 7C2A1577, a child on
      monkey bars, had a post beside him lifted as "skin" (3.7 % of the
      picture lifted, 1.7 % with the oval); the colour check did not help,
      the post is brown and so is he; the length check did (1.3 %). Nothing
      here asks what colour skin should be: the face says what this person's
      is.
      *Measured* on hard-linked copies of Thanksgiving and riverside, scanned
      and auto adjusted from a script, every photo given Faces (7 and 33, as
      for 0.4.20) rendered at 1600 px without the lift, with the released
      code and with this. The faces themselves come out as before: of 56
      faces read (up to four a photo), every one within 0.01 of the released lift (the first build lost
      0.02 to 0.03, the edge fit being too wide for a mask this close; the
      fit is now a quarter of a face wide where skin is marked). Area lifted
      by more than 0.02: smaller in 23 photos (less background beside a
      head: 7C2A1712 5.0 % to 2.3 %, 7C2A1283 12.6 % to 9.2 %), larger in 3
      (arms and hands in view), the same in 14 (7 of them with no face found
      at this size, so nothing lifted either way). Sheets of all 40 with the two lifts marked,
      and close-ups of four, looked at: arms, hands and ankles come up with
      the face, the glow the oval left on a path beside a cheek is gone, no
      edge or halo seen at that size.
      Auto adjust's own figures are untouched (it still judges by the face):
      the 18-photo run gives the same values as for 0.4.20 (7C2A1283 +65,
      179A1265 +50).
      Cost on a 32 MP picture: about 0.1 s a face on top of the oval's (one
      face 0.53 s for Faces alone against 0.41 s for Shadows alone; five
      faces 0.96 s); the six largest faces of a picture are looked at, the
      rest get ovals.
      *Through the app* (`dev/faces_steps.py`) on the 16 and the two that get
      the lift, from no index: scan 4.7 s, automatic RAW source, "Auto adjust
      all" 2.2 s (12 of 18; the summary says "2 had the people themselves
      brightened (faces and bare skin)"), the editor on 7C2A1283 (the slider
      "Faces (brighten people only)" at +65, the Why line ending "Only the
      people's faces and bare skin are brightened, so the rest of the picture
      stays as it is."), 18 copies written (5 by RawTherapee), nothing left
      to write, index sound. (The script's own step that moves the slider by
      hand looked for the old label and did nothing in that run; it is
      corrected, not run again.)
      Limits and not tried: clothes and hair stay as dark as they were; a
      person whose face is not found gets nothing; skin joined to the face
      but belonging to someone else (two people cheek to cheek) is lifted
      with it; a second person's skin in shade is lifted only if their own
      face is a main face; the three checks' figures are set on these 40
      photos; with no model (never the case once set up) the ovals come back
      silently; the preview and the copy each look for skin again, so they
      could differ at an edge, not looked for; full-size copies with the new
      lift were written but not looked at one by one; very light skin in
      shade beyond the one family.
- [x] **The index could be written into by OpenCV** (found and fixed
      2026-12-03, version 0.4.20). After the second run above a scratch
      index failed SQLite's check; page 9 of the file began with OpenCV's
      text "[ WARN:74@11.506] global net_impl_backend.cpp:388
      setPreferableTarget Targets are not supported...". `faces._QuietStderr`
      silenced the model libraries by swapping file descriptor 2 for the
      null device and back. OpenCV's Windows build carries a C runtime of
      its own (cv2.pyd imports no ucrt) and keeps the handle stderr had when
      it first wrote, which was the temporary one, closed on the way back.
      Windows gives a closed handle's number to the next file opened, often
      the index, and OpenCV prints that warning whenever a face detector is
      made (a new one is made whenever all are busy), into that file.
      Reproduced without threads (the scratch script: OpenCV imported while
      silenced, six SQLite files opened, detectors made): 2 of 40 databases
      written into with the released code, 0 of 40 now. This is the cause of
      the two malformed indexes noted under item 3 ("cause not found"), and
      it could happen in the installed app, to a real folder's index, during
      a scan or auto adjust; no report of it. Now: descriptor 2 is left
      alone on Windows, and the chatter is turned down by the libraries' own
      settings before they load (`photofocus/__init__.py`: OpenCV's warning
      is gone; MediaPipe's "INFO: [file.cc:36]" lines still reach the
      engine's stderr, 373 lines for a 13-photo auto adjust, and `app/main.js`
      keeps them out of the text shown when the engine stops). 13 auto
      adjust runs over the four shoots and the app runs since: every index
      sound. Not done: a way for the app to notice and rebuild a damaged
      index (a scan from nothing does it by hand: Clean up, then scan); the
      same swap is still used on macOS and Linux, where every library
      shares one descriptor table and it is safe, but two threads leaving
      it at once can leave stderr silenced.
- [x] **Colour on a preset goes by what the camera recorded** (finding 1
      above; 2026-12-02, version 0.4.18). `fix._by_camera`:
      for a photo not on automatic white balance (camera's JPEG and JPEG
      routes; the built-in converter is as it was), the file's
      `WB_RGGBLevelsAuto` against `...AsShot` is the correction when the
      camera stored it (EOS R); otherwise the picture's estimate is moved to
      the nearest point of the line through the camera's presets (Tungsten,
      Daylight, Cloudy, Shade, relative to as shot), and from light value 9
      up (exiftool's LightValue: riverside outdoors 9.2 to 15.3, everything
      indoors here up to 7.2 but one) only its Daylight to Shade part. Read
      in `_mark_sources`, a hundred files to an exiftool call, preset photos
      only. Photos on Auto are untouched (104 checked, identical).
      Measured on scratch copies, kept photos, before and now (log gains,
      red / blue, middle value): krc 34 on Fluorescent -0.31 / -0.27 to
      +0.26 / -0.38 (the camera's measurement: flash, about 6000 K; three
      by tungsten light -0.93 / +0.25 to -0.17 / +0.04); jla 2 on
      Fluorescent -0.20 / -0.16 to +0.02 / -0.09; riverside 84 on Shade
      -0.21 / +0.18 (blue up to +0.57) to -0.15 / +0.16, nothing beyond the
      Daylight setting, the dry grass of 7C2A1690-1699 green-yellow again;
      riverside 85 on Daylight: 3 left as shot before, 76 now (before nearly
      all were cooled by about -0.06 / +0.05; 7C2A1579 by -0.16 / +0.38).
      Looked at as shot, before, now for the largest changes: the green cast
      on krc and jla is gone, skin is warm, not grey. Through the app on 16
      (7 riverside CR3 of all three settings, 4 krc and 2 jla JPEGs, 3 of
      the usual set): open, scan, automatic RAW source, Auto adjust all,
      Write corrected copies, the editor and its explanation on six; 16
      written, none failed, screenshots looked at.
      *The scale is an approximation.* The camera's figures are for the
      sensor and are applied to the finished picture unchanged. The colour
      matrix (from rawpy's `rgb_xyz_matrix`) says a grey needs more there:
      Shade to Daylight -0.17 / +0.31 against the figures' -0.15 / +0.16. On
      places neutral in a plain development, the camera's JPEG needed about
      the sensor figures in its lighter half (three photos of four; the
      method is noisy, its check at no change was off by up to 0.3 on a
      photo with little grey in it). The smaller figure was chosen: it
      under-corrects dark tones rather than over-correcting light ones.
      Not done, not tried: no refinement on top of the camera's measurement
      (Auto photos get 60 % of the picture's estimate with the skin hold;
      these get the measurement alone); cameras other than these two (a
      file without Canon's figures is judged from the picture as before);
      copies already written keep their old colour until written again
      (`pending` does not count them); a preset photo by daylight under
      light value 9 (dusk, deep shade) gets the whole line; late warm sun on
      Daylight is left as shot, on Shade it is taken to Daylight at most.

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
- [x] **Same-scene groups** (2026-11-29, from the user's screenshots; the
      user's rules: a photo is never in a duplicates group and a same-scene
      group at once, and photos with different numbers of people are not the
      same scene). The same-scene step matched camera, time and colours only,
      so in front of one backdrop a couple and the same couple joined by a
      third person were one "scene", with the shot with more faces always
      named best; and it grouped the kept shot of a duplicates pair again with
      its neighbours. Now (`scenes.py`): a photo in a group of duplicates or
      exact copies takes no part, and a run is split wherever the number of
      faces changes. Cost, accepted: a face the detector misses in one frame
      splits a real run, and a pose shot three times, two of them a
      duplicates pair, leaves the third on its own with no suggestion. On the
      test shoot: 10 groups became 8 (two pans across a room dropped, the
      group a ninth person joined split in two, the pair with a missed face
      dropped). Checked on a copy of the test shoot's
      index (with made-up duplicate pairs, since that shoot has none) and by
      a scan in the app; not on the user's own folder.
      Retakes join their duplicates group (same day, user: "866, 867 and 868
      should be the same set of duplicates"; checked on the user's shoot of
      193 JPGs, copied to a scratch folder). Three causes, three changes:
      - The looser likeness test applied only within 4 s (`BURST_WINDOW`), so
        a pose taken again 6 s later stayed out. It now applies up to 12 s
        (`neardup.RETAKE_WINDOW`), and beyond the burst window only when the
        same number of people is in both shots (`pick.same_people`: equal up
        to seven faces, one in eight allowed in a crowd, where the count
        wavers between 46 and 52 for one hall of people).
      - A group was split by comparing every shot with its first shot only,
        so with 866 in the group 868 fell out. A shot now also belongs with
        the group's latest shot when it resembles it and follows within 12 s
        (`pick._split`).
      - Merged groups showed that the best shot could be a frame where the
        flash did not fire (most faces found). A frame under 0.7 of the
        brightest frame's average brightness is now passed over
        (`pick._DARK_SHARE`), and the reason says so.
      On that shoot: 65 duplicates groups and 11 same-scene groups, with 16
      photos in two groups, became 60 duplicates groups and none in two;
      104 set aside before, 111 now. 866/867/868 are one group; the 2-people
      and 3-people photos stay separate; the two crowd groups that kept a
      dark frame now keep a bright one. One group is large: 24 frames of one
      crowd pose (three groups before) keep a single shot. Seen in the app's
      Review tab after a fresh scan (138 s). The dark look of set-aside
      photos in the Review tab is the app dimming them, not their exposure.
      Released in 0.4.6: `app/renderer/app.js`, the Clean up page wrote the
      word "null" where the "Kept by the app" card (RawTherapee) is absent;
      the list of cards is now filtered. Seen fixed in the development app. Not
      looked into: why that card is absent in the user's installed app
      although RawTherapee is in the app's tools folder.
      Also fixed: the Colour page said every RAW copy was "adjusted since it
      was written" (it compared the whole mark, not the hand adjustment).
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
      - [x] *A RAW engine for photos that need more* (large exposure or white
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
        darktable tried 2026-11-30 (asked by the user), on the 16
        representative photos against the camera's JPEG and RawTherapee as
        photofocus drives it. Not adopted:
        - The released version (5.6.2) does not list the EOS R6 Mark III; its
          source says the camera needs LibRaw 0.23. The development build
          (5.7.0+2463) opened all 16 files of both cameras with no haze or
          cast, and has a noise profile for both.
        - It has nothing like RawTherapee's matching of tone to the camera's
          JPEG. With its defaults the pictures are flatter and paler than the
          camera's, and brightness is off by 17 levels of 255 on 2 of the 16
          (one brighter, one darker) and by 5 to 9 on eight more
          (RawTherapee: within 6 on all). Its bundled
          Canon looks have none for the R6 Mark III, and the "EOS R series"
          one put on top of the defaults came out 16 to 56 levels too bright.
        - With no noise reduction (its default) flat areas at ISO 6400 to
          12800 carry 1.7 to 5.4 times the camera's noise. Its profiled noise
          reduction on automatic removes the colour noise and leaves fine
          grain: still 1.5 to 4.8 times the camera's (RawTherapee as tuned:
          1.2 to 2.3). Faces at ISO 8000 show more detail than either. It
          would need the same tuning per ISO that RawTherapee got.
        - 3 to 4 s a photo against 5 to 6 s, after 92 s on the first photo
          ever (it prepares the graphics card once). Lens correction was not
          switched on in darktable, so its times are a little flattering.
        Worth another look once a release supports the camera, and only if
        tone matching can be done on our side.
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
        Found and fixed 2026-11-29 (after 0.4.4): the cause was the lens
        vignetting correction. Ten photos compared (five per camera, ISO 100
        to 12800), each converted with one setting switched off at a time.
        The tone matching works (without it the picture is 20 to 45 levels of
        255 darker). Baseline exposure, the look table, highlight
        reconstruction, noise reduction and the camera profile made no
        difference. Vignetting correction did: RawTherapee's lens database
        removes vignetting in full, the camera only in part, and the tone
        matching looks at the picture before any lens correction. With it on,
        the centre was 1 to 11 levels brighter than the camera's JPEG and the
        corners 15 to 40; the whole frame 4 to 14. It is now off
        (`UseVignette=false`; distortion correction stays): whole frame 0 to 6
        brighter, corners 2 to 12 darker than the camera's, centre unchanged.
        Not done: matching the camera's partial correction (that would need a
        measuring pass per photo, about 3 s more).
        `rawengine.PROFILE` now numbers the profile; copies in `_fixed` and
        cached previews made with an earlier one count as out of date.
        Noise settings judged 2026-11-29 (after 0.4.4). All 96 photos of the
        test shoot went through the app with the engine: 96 converted, none
        failed, 601 s (6.3 s each). Measured against the camera's JPEG (noise
        in flat areas of the middle of the frame, full size), the copies
        carried 2.5 to 5 times its luminance noise from ISO 1600 up. Cause:
        "detail recovery" was 82, which protects fine texture, noise included;
        with it the luminance strength made almost no difference (crops at 0,
        the table's value, twice and four times it looked alike). Now detail
        recovery 50 and `_LUMA` 12 / 30 / 45 / 65 at ISO 1600 / 3200 / 6400 /
        12800 (was 6 / 12 / 20 / 28). On the 16 representative photos: noise
        1.1 to 1.9 times the camera's at ISO 6400 to 12800 (was 2.5 to 6),
        faces at ISO 8000 and 12800 still show more detail than the camera's
        JPEG; at ISO 3200 and 6400 on the EOS R6 Mark III they are a little
        softer than the camera's (its JPEG is sharpened more). Judged by eye
        on six faces and six flat areas only. Colour noise is under one level
        of 255 and was left alone.
        Open then: per photo or automatic choice of the engine; matching the
        camera's partial vignetting correction; sharpening to match the camera.
        All done 2026-11-30 (asked by the user: "finish the rawtherapee
        work"), with 16-bit editing and TIFF export. Measured on the 16
        representative photos (two cameras, ISO 100 to 12800, all with one
        lens, the EF 24-105 f/4L), each against the camera's own JPEG:
        - *Corners* (`rawengine.corner_fit`, `match_corners`). RawTherapee's
          vignetting correction stays off. The conversion is compared with a
          small copy of the camera's JPEG ring by ring from the middle, and a
          gain is fitted that is flat in the middle and only rises towards the
          corners (1 + b x^2 + c x^3, x the squared distance from the middle),
          then the midtones are brought down along a power curve so the whole
          picture keeps its brightness and white stays white. Corner against
          centre was 3 to 17 levels of 255 darker than in the camera's JPEG;
          on 14 of the 16 it is now within 3.4, with the whole frame within
          4.4 of the camera's. Fitted gains at the corner: 1.04 to 1.42. Two
          photos are left as they were (11 and 12 levels): there the two
          pictures differ in the middle of the frame (a face rendered darker
          by the camera), which is not a lens's shape, and the fit is
          refused. No extra conversion: about 1 s a photo.
        - *Sharpening* (`[Sharpening]` in the profile, `rawengine.sharp_for`).
          An unsharp mask, radius 0.6, amount 250, with RawTherapee's
          contrast threshold so that flat areas are left alone: 40 up to ISO
          3200, rising to 70 from ISO 8000. Steepness of the strongest edges
          in the middle of the frame against the camera's: 0.76 to 1.07
          before, 0.90 to 1.09 now on 15 of the 16 (one portrait with little
          in focus reads 1.37, and read 1.07 before); noise in flat areas
          unchanged (within 0.2 of the earlier ratio on every photo). Tried
          and dropped: the threshold at 40 everywhere (a fifth more noise at
          ISO 12800) and RawTherapee's capture sharpening (as good at low
          ISO, little at ISO 6400, noise nearly doubled on one photo at ISO
          8000). Judged by the figures and by two crops.
        - *16 bits* (`rawengine.develop16`, `adjust.apply_tone16`,
          `level.straighten16`). RawTherapee writes a 16-bit TIFF; turning,
          leveling, contrast and saturation are done on those 65,536 levels,
          and the picture is cut to 8 bits once, when the JPEG is written.
          With contrast +80 the old order left 76 of the 256 levels of each
          colour unused (the steps that show as bands); now none. Previews
          in the editor are still 8-bit pictures.
        - *TIFF export* (`fix.export_tiff`, job `tiff`). "Export 16-bit
          TIFF…" in the editor, and for the ticked photos on All photos:
          kept RAW photos, converted by RawTherapee with their adjustments
          whatever the photo's source, into a folder chosen there. 16 bits,
          deflate (lossless), the camera's details and RawTherapee's sRGB
          colour profile copied in; 126 to 155 MB a photo. A folder inside
          the photo folder is refused (the next scan would take the TIFFs
          for photos). Nothing is recorded in the folder.
        - *Automatic and per-photo source* (`fix.uses_engine`,
          `fix.worth_engine`, table `sources`). A third choice for the
          folder, "camera's picture, sensor data where needed" (`auto`):
          the camera's JPEG, and RawTherapee for a photo whose exposure is
          changed by half a stop or more, whose red or blue is changed by a
          fifth or more, or that is darkened by a quarter stop with blown
          highlights (1 in 100 of the picture). In the editor each RAW has
          a source of its own: as the folder, camera's picture, or sensor
          data. With `auto` the editor asks the engine, once the sliders
          rest, whether this photo is now one that gets converted, and says
          why ("exposure changed by +0.8 stops"). A copy written one way is
          redone when the photo crosses a threshold; that is judged from the
          white balance the copy was written with, so the count of copies
          to write needs no pictures read. The thresholds are reasoned, not
          measured. Not done: one decision for a whole scene (two frames of
          a burst can fall either side of a threshold and be converted
          differently; they then differ by the few levels RawTherapee
          differs from the camera).
        A conversion now takes 7 to 8 s (was 5 to 6.5). `rawengine.PROFILE`
        is 3: copies and previews made by RawTherapee before are redone.
        Run in the app on the 16: folder set to `auto`, one photo raised by
        0.8 stop (note: developed from sensor data, with the reason; back to
        +0.2, the camera's picture again), one given the engine by hand,
        copies written (14 from the camera's JPEG, 2 by RawTherapee, 32 s),
        a TIFF exported from the editor, which stays open. Not exercised:
        the folder dialog of the TIFF export (the job was started directly),
        "Auto adjust all" under `auto` (it can raise photos by up to 0.7
        stop, so more of them would be converted), any other lens, a RAW
        with no JPEG inside.
        "Auto adjust all" under `auto` run 2026-11-30 in the app from source
        on the 16, from no index: scan 4.7 s; auto adjust changed 5 (4 of
        them leveled); one of them, 7C2A1280, raised +0.7 stop, is the only
        photo the editor and the copies send to RawTherapee ("exposure
        changed by +0.7 stops"); copies written in 38 s (15 from the
        camera's JPEG, 1 by RawTherapee) and nothing left to write after.
        Noticed: the finished-job line lists "0 corrected, 0 copied
        unchanged" for an all-RAW folder (those count JPEGs only) while the
        Overview says "8 colour-corrected, 8 left as shot"; not changed.
      - [x] *Choose the source in the app* (done 2026-11-28). A dropdown on the
        "Write corrected copies" step, per folder, stored in the folder's index
        (`options` table). Per photo, and automatic for large corrections:
        done 2026-11-30, see above.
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
      - [x] *Speed.* Two exiftool calls per photo make the camera route slower
        than it needs to be (about 1.2 s a photo).
        Done 2026-12-03 (not released yet). Measured first, on 32 MP CR3
        files, one at a time: taking the camera's JPEG out 0.34 to 0.57 s,
        copying the tags 0.62 to 0.75 s, exiftool starting 0.15 s. *Kept
        running* (`runtime.exiftool_kept`, exiftool's -stay_open, one lent to
        each call, ended with the job): tags 0.24 s, the JPEG 0.24 to 0.36 s,
        the files written the same to the byte. (-q must not be passed to
        it: it silences the line the reader waits for, which hung the first
        try. A kept one ends by itself when its input closes, also when the
        app is killed: tried.)
        That alone left the whole job hardly quicker on 16 photos, so where
        the time goes was measured (111 photos of Thanksgiving, camera
        route): 66 s with 21 workers and 66 s with 6. Three more things
        found and changed:
        (1) Pillow holds Python's lock while it compresses a JPEG, so copies
        were saved one at a time whatever the number of cores: 8 saves at
        once took 0.80 s, 0.23 s with OpenCV doing it (`fix._save_jpeg`:
        same quality and colour detail, same size to the kilobyte, same
        error against the picture; EXIF block and colour profile put in by
        hand for ordinary JPEGs). Its colour control and its lookups did the
        same: now OpenCV's (`adjust.apply_tone_a`, one path for 8 and 16
        bits; highlights and shadows give the same bytes as before and take
        0.41 s alone against 0.82 s).
        (2) Leveling a 30 MP picture took 2.07 s in Pillow: 0.1 s in OpenCV,
        which the 16-bit route used already.
        (3) Not Python's lock in the end: the same work in 10 separate
        processes reaches 2.5 photos a second, threads 1.9. Highlights and
        shadows on 30 megapixels use several cores for one photo already, so
        the processor is what is left.
        *After*, the released code and this run in turn on the same scanned
        folder (`dev/copies_bench.py`), 111 photos: 90 s against 66 s; five
        more runs of this 60 to 65 s; an earlier pair 88 and 98 s against 60
        and 73 s. Peak memory 12 GB against 10 GB. On the 18 with 5
        conversions by RawTherapee: 64 and 68 s against 62 and 63 s, the
        conversions being most of it. This machine's speed varies by a
        third from run to run (other programs were running), so only runs
        taken in turn are compared. The copies are not the same bytes as the
        released code's (another compressor); two runs of this give the same
        bytes.
        *One run of 314 s*, unexplained: the third of a series, nothing else
        of mine running, Python at 8.9 GB, all 21 exiftools alive, 79 of 111
        written when looked at; it ended by itself. 314 is 70 plus two waits
        of 120 s, the time a kept exiftool was given before being ended and
        the work redone by a fresh one. Ten runs since were clean, five of
        them with a stack dump armed. The wait is now 40 s. If the app is
        ever seen to stall while writing copies, look here first.
        Not tried: a hard disk; a machine with few cores (the gain from
        saving outside the lock should be smaller there); macOS and Linux;
        a JPEG with an EXIF block over 64 KB (it is then left out, where
        Pillow refused to save).
- [x] **F. iPhone HDR.** Done 2026-12-05, released in 0.4.22.
      Found first: the suspicion was true. Every one of the 37 Dallas photos
      (iPhone 17 Pro Max) carries an HDR gain map (headroom 3.1 to 3.4 times
      white), as do the iPhone 13 Pro and 14 Pro Max photos in nanna-photos;
      iPhone XS Max, 11 Pro and 7 Plus photos there have none. A photo with
      nothing to correct was already copied as it is and kept it, but hardly
      any is: of the 31 kept photos of the test set all 31 were corrected
      (auto adjust said 9 "needed nothing"; white balance still nudged them),
      and each lost its HDR.
      What was done (`hdr.py`): a corrected copy is still a JPEG, now with the
      phone's gain map behind it, turned, mirrored, leveled and cropped as the
      picture was, in the "Ultra HDR" form (a second JPEG listed by MPF,
      described by Adobe's hdrgm XMP and by ISO 21496-1, laid out as Google's
      libultrahdr does). Apple's map is recalculated into that form exactly
      (its headroom from the figure newer phones write, or from the two
      maker's notes on older ones, by Apple's published rule). Tone and
      colour corrections are made on the ordinary picture only. The Why panel
      has an "HDR" line for such a photo and the help page a section; the
      copy's note ends "HDR kept". Copies of HEIC photos written before are
      counted as waiting on the Overview and written again.
      Measured, through the app (`dev/hdr_steps.py`) on 53 photos (37 Dallas,
      11 from older iPhones with HDR, 3 without, 2 JPEGs that Google Takeout
      named .HEIC), 31 kept: 26 copies with HDR (15 of them turned, leveled
      or cropped), 5 plain; a second "Write" does nothing. `dev/hdr_check.py`
      reads each map back the way a viewer does: within 0.004 stops of the
      phone's own on average (worst photo 0.006; the worst 1 % of a photo's
      area within 0.04). A copy grows by 0.2 to 0.3 MB. Copies written by
      0.4.21: 26 reported "HDR lost", 31 counted as waiting, right after
      writing again. The 16 CR3: copies the same to the byte as before, none
      waiting. Maps looked at beside their pictures for a turned, a mirrored
      and a cropped photo: they match.
      Not verified: **no copy has been looked at on an HDR screen**, in Google
      Photos or on an iPhone; the file was checked against the published
      layouts and read back by exiftool and by this project's own check, not
      by Google's or Apple's software. Not done: HDR JPEGs from Android
      phones (their corrected copies still lose it); HEIC written back out;
      10-bit HDR HEIF from other cameras; a strong exposure or highlights
      change moves the HDR picture as much as the ordinary one, with no
      limit of its own; the 16-bit TIFF export has no HDR. Seen on the way,
      not looked into: "Auto adjust all" run again on the 16 gives slightly
      different copies the second time, the same from the third.
- [x] **G. Faster scans.** Done 2026-11-29. Every stage that works file by
      file now works on several files at once (`parallel.py`): reading dates
      and settings (exiftool batches side by side), exact-copy hashing (4 files
      at once, since the disk is the limit there), RAW previews and picture
      hashes, thumbnails and brightness figures, and reading faces (8 photos
      at once, each thread with its own copy of the models; in `pick.py` and
      `scenes.py` the faces of all groups are now read first, then the groups
      are decided). Threads, not processes: the work is in exiftool, ffmpeg,
      Pillow, OpenCV, hashlib and the face models, none of which hold
      Python's lock. The index is still written by one thread only.
      Cores: all the logical cores the process may use but one, counted the
      same way on x64 and ARM, Windows, macOS and Linux. Files are handed out
      one at a time, so fast and slow cores (Intel P and E, Apple and other
      ARM) each take what they can. Cached pictures are now written under
      another name and renamed, so a half-written one is never taken as made.
      Measured on a 12-core, 20-thread Intel i7-12700K, files already in the
      system's file cache, first scan:
      - 96 CR3 + 2 videos: 64 s before, 11 s now (previews and hashes 48 s
        to 6 s).
      - 193 JPEGs with faces in most: 142 s before, 28 to 32 s now (hashes 52
        s to 10 s, faces 65 s to 14 to 17 s, thumbnails 16 s to 2 s).
      Both indexes compared table by table with the ones from before: the
      same hashes, faces, figures and groups. Stopping a scan takes effect
      within about a second in each stage, and the next scan carries on.
      Run in the app on the 16 representative CR3 (4 s) and the 193 JPEGs
      (35 s). Not tried: a processor with fewer cores, ARM, macOS or Linux
      (the count of cores is read the standard way there, but nothing was
      run), a hard disk or a memory card, files not yet in the file cache.
      Not part of this then: writing corrected copies. Done 2026-11-30, below.
      Writing copies, auto adjust and TIFF export on several cores (asked by
      the user: "go parallel wherever possible"), 2026-11-30. `fix.run`
      estimates every photo's colour on all cores, writes the copies from
      the camera's picture or a JPEG on all cores, then the full-size
      conversions (RawTherapee, the built-in converter) as many at once as
      half the computer's memory holds at 4 GB each (`fix.ENGINE_GB`;
      RawTherapee measured at 3.6 GB at its peak on a 32 MP CR3; three at
      once peaked at 7.8 GB). The index is written by the job's thread only;
      an old copy left by a rename is removed after all are written, so a
      name another photo has just taken is never removed. Videos are copied
      4 at once. A scene's colour estimates (editor, auto adjust, TIFF) are
      made in parallel too. "Auto adjust all" reads 8 photos at once, each
      worker with its own read-only connection to the index; the face and
      pose readers (`stance.py`) were one shared reader behind a lock and are
      now a pool lent out per call. TIFF export uses the memory-limited pool.
      The editor's previews render up to 6 at once (was 3), fewer on a
      smaller machine. All of it follows the computer it runs on
      (`parallel.workers`: cores, and memory for the heavy work, now read on
      Windows, macOS and Linux); `PHOTOFOCUS_WORKERS=1` puts it back to one
      at a time. Measured on this second machine (22 logical cores, 32 GB),
      the same code with `PHOTOFOCUS_WORKERS=1` as "before", by script:
      the 16 CR3 (source `auto`; 12 camera, 4 RawTherapee): auto adjust 5.6
      to 3.4 s, copies 67.5 to 32.2 s, 4 TIFFs 52.9 to 31.4 s; krc (82 kept
      JPEGs): auto adjust 49.3 to 7.9 s, copies 127.4 to 18.4 s. Every copy
      identical to the byte, the adjustments and notes identical, in both.
      In the app on the 16 from no index: auto adjust 1.4 s, copies 19 s
      (52 to 60 s earlier the same day), 4 TIFFs 31 s, nothing left to
      write. Not parallel, on purpose: uploads (servers and their limits),
      import from a card (one card reads fastest in order), moving and
      organising files (quick already). Not tried: a machine with little
      memory or few cores, macOS and Linux (the memory is read there but
      nothing was run), a hard disk.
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
      folder when the Duplicates tab is opened (replaced 2026-12-05 by a
      count of groups reviewed, item T); the copies step counts copies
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
- [x] **P. Rename with a name and a number** (asked and done 2026-11-29).
      In the Organise step, now "Organise and rename": a naming list (keep
      names, date in front, a name and a number) and a "Leave folders as they
      are" layout, so renaming works without moving. `Diwali_001.CR3` ...:
      kept shots in the order taken, undated last, the number as wide as the
      count of shots, a shot's files sharing it (`organise.plan(prefix=)`).
      Numbering again after photos have gone shifts each file onto a
      neighbour's old name; `apply` makes those moves in an order in which
      every target is free, so undo still works. A photo set aside after it
      was numbered keeps its number: the kept ones are numbered around it,
      and the gap closes only when it is deleted for good. (Giving its name
      to a neighbour broke the index, where the name is still listed, and
      would have left "Put back" with nowhere to put it.) "Reset this
      folder" undoes renames with everything else, back to the camera's
      names; checked by script on four CR3 (renamed, moved into dated
      folders, one set aside, numbered again, reset). Run in the app on 12 CR3
      (renamed, copies written under the new names, then moved into dated
      folders); numbering again and undo checked by script on that folder.
      The same day: the layout list showed made-up dates ("2026 / 05"); it
      now shows the folder's earliest photo's date (`first_date`).
- [x] **Q. Say why** (asked and done 2026-11-30: "the app should tell the
      owner, in plain words, what it decided about each photo and why").
      Each stage now records its decision as a code and the figures behind it
      in a new table `reasons` (one row per photo and topic: `exact`, `near`,
      `scene`, `cross`, `flag`, `exposure`, `contrast`, `highlights`,
      `shadows`, `angle`, `wb`, `source`), written by `grouping`, `neardup`,
      `pick`, `scenes`, `library`, `cull`, `auto` and `fix`. One module,
      `explain.py`, turns them into sentences, so everything below says the
      same thing:
      - A **Why** panel per photo: in Edit (with the Details panel, which was
        missing there), in the Review viewer (`W`) and under a photo opened
        from All photos. Each line has its control: Keep this / Set aside /
        Back to automatic for picks; Undo for a tone value (it moves the
        slider); Turn off for colour; "Use the camera's picture" for a RAW
        sent to RawTherapee. Outside Edit those open the editor. What was
        looked at and left alone is folded under the decisions. A tone line
        is shown only while the slider still holds the value auto adjust set;
        a value changed by hand is "You set ...". When a photo got its
        scene's middle value rather than its own, the sentence says both.
        Colour and RAW source are worked out live, the way the editor does
        (`fix.wb_reason`, `fix.source_reason`; `worth_engine` is now
        `engine_reason`, a code and figures).
      - "What the scan did" on the Overview and "What auto adjust did" on
        Edit, replacing the bare counts in the job line; each line's Show
        narrows All photos or the Edit grid to its photos.
      - Hover text on every photo of a group on Review, and the group lines
        rewritten ("Best of 3 shots taken within a second: 179A0989 is kept,
        because everyone's eyes are open (5 faces), and its faces are the
        sharpest. The others: 1 much darker, 1 less sharp.").
      - `WHY.txt` in `_dupes` and `_rejected`: every file there and why, from
        a new `moves.why` written at the move (the index forgets a moved file
        at the next scan). Rewritten on move, undo, Put back and reset;
        removed with an emptied folder; left out of the file counts and of
        reset's sweep for unrecorded files.
      - "How Photo Focus decides" (sidebar, and "How is this decided?" on
        every line): the rules and thresholds from the code, in plain words.
      Words: brightness on a 0-100 scale, shares as "a fifth", stops as "a
      third of a stop"; no EV, luma or percentile. Also `level.suggest_why`
      (what an angle was judged by) and `auto.tone(..., why)`.
      Run in the app twice on the 16, from no index (`why_steps.py`, in the
      scratch folder like `dev/app_steps.py`): scan 4.4 / 5.5 s, auto adjust
      3.6 / 5.4 s (3.6 s before), copies 52 / 60 s (14 photos, 3 by
      RawTherapee). Screenshots looked at for the Overview card, the viewer
      panel (best, set aside, kept by hand), the Edit card and its narrowed
      grid, the editor panel for 7C2A1305, 179A1253, 7C2A1280 and 7C2A1295
      (after Reset and the editor's own Auto adjust), the help page, All
      photos, `_dupes`. Undo from the panel on 7C2A1305's Highlights moved the
      slider to 0 and the panel then said the camera's picture would be used.
      The summary's "4 RAW photos will be developed from the sensor data"
      agreed with the copies written (179A1253, 7C2A1280, 7C2A1305, 7C2A1343)
      until that undo. Sentences read for every photo of the 16 (scripted
      print), and on krc (193 JPEGs, by script): 60 groups, 111 set aside as
      before, the reasons 65 less sharp, 31 blinked, 6 a face missing, 5 much
      darker (flash), 4 eyes unreadable. Hand picks, both ways, a move, Put
      back and undo checked there too, and an index from before (table
      dropped, old group lines): the panel falls back to the group line with
      "Scan again for the full reason", and the summary says to scan again.
      Fixed on the way: a photo that only got its scene's value was told
      "the picture was dark overall"; "faces already well lit (39)" against a
      mark of 40.
      Not tried: flags on real photos (the 16 and krc have none; only a
      made-up screenshot, and a made-up black frame, which was grouped with it
      as a duplicate, item I); exact copies, resized copies, videos, Live
      Photos and copies in another folder with real files (the sentences
      exist, unseen); "Back to automatic" and "Turn off" from the panel;
      the live colour and source in the panel on a folder of thousands (it
      reads a scene's estimates first, as the editor does). The auto summary
      counts RAW photos for RawTherapee by exposure and bright areas only, not
      by the automatic white balance. The editor's own Auto adjust records its
      reasons when pressed; undone, its lines no longer match the sliders and
      are not shown, but auto adjust's earlier reasons for that photo are
      gone.
- [ ] **R. Files whose name lies about what they are.** Found 2026-11-30 in
      the Google Takeout: five `.CR2` that are JPEGs (Picasa wrote them) and
      two `.JPG` that are MP4 videos. They are kept, cannot be read, show as
      "7 could not be read" and "7 failed", and the Overview says "7 to
      write" for good. The kind should come from the file's contents when
      its name does not fit.
- [x] **S. Browse like a photo viewer** (asked 2026-12-01: "how do I use
      this like a photo browser? ... if there is an arrow button, it should
      also work with keyboard arrows"). All photos opened a photo in a
      dialog with no way to the next one. Now a click opens it full screen
      (the Review viewer, given a second mode, `openBrowser`): arrow buttons
      at the sides and the left / right keys step through the photos in the
      grid's own filter and sort, Home / End go to the first and last, a strip
      shows the 50 around it, K / X keep or set aside, E opens it in Edit,
      I and W the details and Why panels, Esc goes back to the grid with that
      photo scrolled into view. The Review viewer got the same arrow buttons.
      The two photos either side are fetched while one is looked at, and the
      picture shown is swapped only once the next has arrived, so nothing
      flashes empty. The editor's Previous / Next answer the arrow keys too,
      and its next photos are fetched ahead; a slider let go of with the
      mouse gives the arrows back (one reached with Tab keeps them).
      Run in the app on the 16: a key to a new picture 8 to 11 ms (fetched
      ahead); ends stop, Home / End, the arrow buttons, X then K, back to
      the grid at the photo, name sort followed, E into Edit, arrows in Edit
      (also after a slider), Review viewer by key and button. Not tried: a
      folder of thousands (the strip is capped at 51; the grid's lazy loading
      is filled up to the photo on return), videos in the browser, a real
      key press rather than a key event sent to the page.
      Same day, asked next: each tab keeps its place when another is opened
      and it is come back to. How far down each screen was (Review, All
      photos, the Edit grid, Overview ...) is noted on leaving and scrolled
      back to once its photos are in, adding to the lazy grids frame by frame
      until the place exists (a wheel turn stops that); the Edit tab reopens
      the photo that was open in the editor, and Esc from it returns to the
      grid where it was; "Showing only" on All photos and Edit stays. Kept in
      the page only, for the open folder; a new folder starts at the top.
      Run in the app on all 159 CR3 of Thanksgiving (linked, not copied):
      Review left at 2500 px, Edit at photo 41 of 111 over its grid at
      1800, All photos at 3000; back to each: 2500, photo 41, grid 1800
      after Esc, 3000; screenshots match. Not tried: coming back after a
      job (a scan or writing copies reloads, and the editor closes, as before).
      Edit tab, "Show as shot" (asked 2026-12-01: after clicking it the
      button read "Showing as shot" and it was not clear how to go back):
      the button now says what a click does, "Show adjusted" while the grid
      shows photos as shot, as "Side by side" / "Single view" does in the
      editor, and the line beside it says "shown as they came from the
      camera". Clicked through in the app on three CR3 (as shot and back;
      labels, line and "as shot" tags checked, screenshot looked at).
- [x] **T. Put the work down and pick it up again** (asked and done
      2026-12-05: "they reviewed 200 out of 500 photos or 10 out of 32
      groups. They should be able to close the app and reopen the app, folder
      and resume with the rest"). Released in 0.4.23. Until now "reviewed" was one
      mark for the folder, set when the Review tab was opened (item K), and
      the app always reopened on the Overview with nothing said of where the
      user had been. Decided with the owner: counted in groups on Review and
      in photos on Edit, and a thing counts as reviewed by a deliberate act,
      not by scrolling past it.
      *Kept*: one mark per photo (table `reviewed`, `review.py`), never per
      group, as every scan rebuilds the groups. `pick:<category>` for a pick
      checked on Review, `edit` for a photo looked at in the editor; the two
      are separate. A group is reviewed when every photo of it still in the
      folder has the mark of its category, so a group a later scan adds a
      shot to comes back as not reviewed. The user's own "Set aside by you"
      group is not counted. The place (tab, filters, the group and photo last
      worked on, editor open or not) is the folder's option `place`, written
      a moment after each move and only when it changed.
      *Review*: "Looks right" on each group (Enter in the large view) ticks
      it and goes to the next one still to do; changing a pick ticks it too;
      "Not reviewed" takes the tick off. A row "Reviewed by you" counts
      ("10 of 32 groups reviewed"), filters to the rest or the done, and has
      "Next not reviewed" and "Mark all as reviewed" (asks first).
      *Edit*: a photo is ticked when the editor saves it, which it does on a
      change and on Next, Previous, "All photos" and Escape; leaving by a tab
      ticks it as well. "Auto adjust all", looks and the ticked photos'
      Rotate/Flip/Level do not tick. The grid shows a tick by the name and
      "5 of 83 photos reviewed", "Show not reviewed" narrows it, and ticked
      photos can be marked reviewed or not with two buttons. All photos
      shows "reviewed" in a photo's line and has no count of its own.
      *Overview*: step 2 reads "3 of 60 reviewed, 57 left" and is Done only
      when none is left (its button becomes "Continue review" and goes to the
      first still to do); step 5 says how many photos are reviewed; "Move
      aside" says how many groups were not reviewed and is not held back. On
      opening, a line "Where you left off: Review, 3 of 60 groups reviewed"
      (or "Edit, with 179A0865.JPG open") with "Continue", which goes to the
      tab, filters and the first group still to do from the one last worked
      on, or opens the photo in the editor. The folder still opens on the
      Overview; looking at it does not overwrite the place.
      A folder with the old single mark has every group it then has ticked,
      once (`review.adopt`).
      Run through the app by `dev/review_steps.py`, the app closed and
      started again between sittings, screenshots looked at. The 16 CR3 from
      no index (2 same-scene groups, 15 kept after a pick was changed): both
      groups ticked (button, changed pick), tick off and on, the two filters;
      3 photos ticked by going through the editor and 2 by the button;
      reopened to "Edit, with 7C2A1293.CR3 open, 5 of 15", Continue opened
      it; reopened to "Review, 2 of 2"; a second scan left the counts as
      they were; automatic RAW source and 15 copies written. krc (193 JPEGs,
      60 groups, 83 kept): the same, plus Enter in the large view (group 3
      ticked, on to group 4), "Mark 57 groups as reviewed?", and, left with
      the 10th group last worked on and four not reviewed (8, 9, 11, 12),
      Continue came to the 11th. By script on that index: one photo's mark
      removed makes its group not reviewed (57 to 56), the
      old mark ticks all 60 and does so only once.
      Not tried: a scan that really adds a shot to a reviewed group (only the
      mark's removal, which is the same test of the rule); a same-scene
      setting changed part-way; photos moved aside or organised part-way
      (ids are kept, so the marks should follow); videos; a folder left on
      All photos, Upload or Clean up (only the tab is kept); two windows
      (item J); a real keyboard and mouse. Open: the list on Edit is every
      kept photo, so Next from the last not-reviewed photo goes on to a
      reviewed one; nothing marks a group "reviewed" from All photos.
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
      2026-11-30 (asked by the owner: leveling sometimes cut faces off): the
      suggestion, and so auto adjust, now leaves a photo unturned when the turn
      and its trim would cut into any face the detector finds, background faces
      included (`level.cuts_face`, `stance.face_boxes`). The face box is
      widened for hair, chin and ears; what of a head was already outside the
      frame is not counted. The Why panel says "turning it would trim into a
      face near the edge" and Suggest says so too; the slider still turns it
      by hand. The point mapping was checked against `straighten` to within a
      pixel. Measured from a script on the preview each RAW carries (not the
      app's view picture): krc 114 of 193 would be turned, 2 now held;
      Thanksgiving 31 of 159, 4 held; riverside 21 of 335, 1 held. Looked at
      all 7 with the trim drawn on: 6 would have cut a face or a head; the
      seventh (krc 179A0928) is held for a face reflected in a mirror at the
      edge, the group itself was safe. Run in the app on the 16 plus 7C2A1350
      and 179A1265: 7C2A1350 left unturned with the new Why sentence and
      Suggest message; 179A1265 got no suggestion at all from the app's own
      picture, so faces never came into it; 4 others were turned and their
      written copies keep every head. Not done: a smaller turn that would fit
      (it is all or nothing); a face the detector misses (in profile, turned
      away, mostly out of frame) is not protected.
- [x] **Upload.** Done 2026-11-28 as a feature of its own (Upload tab):
      destinations belong to the app (`destinations.py`, secrets through
      `vault.py`), what was sent is recorded per folder (`uploads` table).
      Kinds: a folder or drive, S3 and compatible (`s3.py`, own SigV4 client,
      checked against Amazon's published signing examples and a stand-in
      server, including multipart), Google Photos (`gphotos.py`, the user's
      own OAuth client, append-only scope). Google Photos was exercised only
      against a stand-in for Google's services, never the real ones; real S3
      was not tried either.
      2026-11-29: a folder destination can be sent flat (Upload tab, a tick
      box kept per folder as `upload_flat`): every file directly in
      `<destination>/<folder name>`. A file in a subfolder whose name another
      file has too becomes `name (subfolder).ext` (`upload._flatten`). Flat
      and nested uploads are recorded apart (`what` is `fixed|flat`), so
      switching sends the set again in the other layout and leaves the first
      one there. Folder destinations only; S3 keeps its paths. Run in the app
      on four CR3, two with the same name in different subfolders.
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
      In the editor too since 2026-11-30 (Q).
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
- [x] **Local vision models tried, not adopted** (2026-12-03, asked by the
      user: "try out gemma4 and florence-2"). Nothing changed in the code.
      Machine: Core Ultra 9 185H (16 cores), 32 GB, RTX 4050 6 GB. Gemma 4
      E2B and E4B (Apache 2.0; 4-bit files 2.7 and 4.4 GB, plus 0.5 GB for the
      part that reads pictures) through llama.cpp b12948; Florence-2 base and
      large (MIT; 0.46 and 1.55 GB) through PyTorch on the processor. Pictures
      at 1024 px from hard-linked copies of Thanksgiving and krc, scanned by
      script.
      *Describing a photo* (the 16 representative): Gemma's caption and tags
      were right in substance on all 16 for both sizes (E2B counted a
      group of ten as seven), E4B a little more specific
      ("kurta", "pointing", "cooking") but calling the staircase groups
      "students" in a "school" twice. Seconds a photo: E2B 9.3 on the
      processor, 1.3 on the graphics card; E4B 13.5 and 2.3. Florence-2's
      short caption is right but generic ("A group of people sitting on the
      stairs of a house") with small slips (a table that is not there, a
      "thumbs up"), 3.8 s (base) and 10.1 s (large) on the processor; its
      long caption invents ("nine boys and nine girls").
      *Picking the better of two burst frames* (the 40 closest groups, each
      asked in both orders): E2B chose whichever frame was shown second 79
      times of 80, E4B 75 of 80. On 15 pairs where the app's own measurement
      finds closed eyes in one frame, at the model's finest view of the
      picture (1120 tokens), E4B chose the second 30 of 30. No use for
      picking.
      *Closed eyes in one photo* (E4B, the 16): none found at the default
      view; at the finest, 7C2A1348 found (2 closed, 1 looking away) and
      179A1266's half-closed eyes missed; people counted as 11 in groups of
      9 or 10.
      Not tried: Gemma with its reasoning left on (without a forced answer
      form it reasoned aloud past the answer limit), both frames in one
      picture side by side, face crops, Florence-2 on the graphics card or
      as ONNX, Qwen3-VL, a machine without a graphics card.

## Build phases

1. Scaffold repo (originally as a container image; since replaced by native setup, `app/setup.js`).
2. Stages 0–2 (ingest, metadata, exact dupes) + manifest + `report`. Useful on its own.
3. Stage 3–4 (perceptual near-dup grouping + deterministic ranking), incl. RAW preview path.
4. Stage 5 AI adjudication via `claude -p` with structured-output schema.
5. `apply` / `undo` + HTML report polish.
