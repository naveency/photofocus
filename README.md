# photo-dedup

Deterministic-first de-duplication for a local photo/video library (e.g. a Google
Photos / Takeout export). It finds exact duplicates, near-duplicates (DSLR bursts,
re-encodes, resizes) and RAW+JPEG pairs, then **moves** the redundant files into a
`_dupes/` subfolder of the library — reversibly, never deleting.

The whole pipeline is deterministic. AI (the **Claude Code CLI**, `claude -p`) is
used only at the end, and only for the small set of groups that objective scoring
can't resolve (e.g. which frame of a burst is sharpest / eyes-open). See
[PLAN.md](PLAN.md) for the full design.

## Pipeline

```
scan   stages 0-4: ingest → exiftool metadata → SHA-256 exact dupes
                    → perceptual-hash near-dup grouping → deterministic ranking
decide stage 5: AI adjudication of unresolved groups (the only stage needing creds)
report render report.html / manifest.json
apply  move non-keepers into <root>/_dupes/   (dry-run by default)
undo   reverse the last apply
doctor verify the runtime environment
```

`scan → report` run with no network and no Claude credentials.

## Quick start (container)

```bash
cp .env.example .env          # set PHOTO_DIR to your media folder
docker compose build

# one-time: log the container's own Claude Code install into your account
docker compose run --rm --entrypoint claude photo-dedup     # then /login

# verify everything is wired up
docker compose run --rm photo-dedup doctor

# (later phases) run the pipeline
docker compose run --rm photo-dedup scan /media
```

Your media folder is bound at `/media` inside the container, read-write (needed so
`apply` can move duplicates and the SQLite index can live at `/media/.photo-dedup/`).

## Status

- **Phase 1 (done):** container scaffold, Claude CLI baked in, `doctor` smoke test.
- **Phase 2 (done):** ingest + exiftool metadata + SHA-256 exact-dupe grouping + HTML/JSON report. Resumable via the SQLite manifest at `<root>/.photo-dedup/index.db`.
- **Phase 3 (done):** perceptual near-dup grouping (pHash+dHash ensemble via BK-tree + burst signal), RAW handled through embedded JPEG previews, deterministic ranking. Auto-resolves only confident same-image cases; bursts/ambiguous groups are marked `undecided` for the AI stage.
- Phase 4: AI adjudication of `undecided` groups via `claude -p`.
- Phase 5: `apply` / `undo` + report polish.
