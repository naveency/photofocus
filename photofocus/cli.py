"""photofocus command-line entrypoint.

Subcommands mirror the pipeline in PLAN.md:

    scan    stages 0-4: ingest, metadata, exact + near-dup grouping, ranking (no AI)
    decide  stage 5: AI adjudication of unresolved groups via `claude -p`
    report  render report.html / manifest.json
    apply   move non-keepers into <root>/_dupes/
    undo    reverse the last apply
    settings  report camera settings, flag unusual ones
    pick    choose the best shot per group locally (eyes open, sharpness)
    fix     write colour-corrected copies into <root>/_fixed/
    clean   show / remove what the tool left in the folder
    auto    scan + settings + pick + report
    doctor  verify the runtime environment (Phase 1 deliverable)

Only `decide` requires Claude credentials. Everything else is deterministic and
runs with no network access.
"""

from __future__ import annotations

import argparse
import importlib
import shutil
import subprocess
import sys
from pathlib import Path

from photofocus import __version__, about


def _check(label: str, ok: bool, detail: str = "") -> bool:
    mark = "OK " if ok else "MISSING"
    line = f"  [{mark}] {label}"
    if detail:
        line += f" — {detail}"
    print(line)
    return ok


def cmd_doctor(args: argparse.Namespace) -> int:
    """Verify external binaries, Python libs, and the Claude CLI are present.

    Run by app/setup.js as its last step: a healthy setup prints all-OK.
    """
    print(f"photofocus {__version__} — environment check\n")
    ok = True

    print("External tools:")
    for tool, ver_args in (("exiftool", ["-ver"]), ("ffmpeg", ["-version"])):
        path = shutil.which(tool)
        detail = ""
        runs = False
        if path:
            try:
                out = subprocess.run(
                    [path, *ver_args], capture_output=True, text=True, timeout=30
                )
                # Present is not enough: a tool missing one of its own files
                # is found on PATH and still cannot start.
                runs = out.returncode == 0
                detail = (out.stdout.splitlines()[0].strip() if out.stdout else path) if runs \
                    else f"found at {path} but it does not start (exit code {out.returncode})"
            except Exception as e:  # noqa: BLE001
                detail = f"present but errored: {e}"
        ok &= _check(tool, runs, detail or "not found")

    print("\nPython libraries:")
    for mod in ("PIL", "pillow_heif", "imagehash", "numpy", "rawpy", "cv2", "mediapipe"):
        try:
            importlib.import_module(mod)
            ok &= _check(mod, True)
        except Exception as e:  # noqa: BLE001
            ok &= _check(mod, False, str(e))

    print("\nClaude Code CLI (only for the planned `decide` stage; not needed today):")
    from photofocus import claude_client

    try:
        ver = claude_client.claude_version()
        _check("claude", True, ver)
    except Exception as e:  # noqa: BLE001
        # Not fatal for `doctor` — deterministic stages don't need it — but warn.
        _check("claude", False, str(e))

    print()
    if ok:
        print("Core deterministic pipeline dependencies are ready.")
        return 0
    print("Some dependencies are missing — see above.")
    return 1


def _not_yet(stage: str, phase: int):
    def _run(args: argparse.Namespace) -> int:
        root = Path(args.root).resolve()
        print(f"`{stage}` is not implemented yet (lands in Phase {phase}).")
        print(f"  target media root: {root}")
        return 0

    return _run


def _resolve_root(raw: str) -> Path:
    root = Path(raw).resolve()
    if not root.is_dir():
        print(f"error: not a directory: {root}", file=sys.stderr)
        raise SystemExit(2)
    return root


def _bar(label: str):
    """Return a progress callback that prints a single rewriting line."""
    live = sys.stdout.isatty()

    def cb(done: int, total: int):
        pct = (done / total * 100) if total else 100
        if live:
            print(f"\r  {label}: {done}/{total} ({pct:.0f}%)", end="", flush=True)
            if done >= total:
                print()
        elif done >= total:  # piped / logged output: one line, not one per file
            print(f"  {label}: {done}/{total}")
    return cb


def cmd_scan(args: argparse.Namespace) -> int:
    """Stages 0-2: ingest → metadata → SHA-256 exact-dupe grouping. Fully deterministic."""
    from photofocus import db, ingest, metadata, hashing, grouping

    root = _resolve_root(args.root)
    print(f"Scanning {root}\n")
    conn = db.connect(root)

    print("[0/3] ingest")
    counts = ingest.ingest(conn, root)
    print(f"  {counts['total']} media files "
          f"(+{counts['added']} new, ~{counts['changed']} changed, "
          f"-{counts['removed']} gone, ={counts['unchanged']} unchanged)")

    if not args.skip_metadata:
        print("[1/3] metadata (exiftool)")
        n = metadata.extract(conn, root, progress=_bar("meta"))
        if n == 0:
            print("  up to date")
    else:
        print("[1/3] metadata — skipped (--skip-metadata)")

    print("[2/3] hashing (sha256)")
    n = hashing.hash_all(conn, root, progress=_bar("hash"))
    if n == 0:
        print("  up to date")

    print("[3/5] exact-duplicate grouping")
    g = grouping.rebuild_exact(conn)
    from photofocus.report import _human_bytes
    print(f"  {g['groups']} groups, {g['duplicates']} duplicate files, "
          f"{_human_bytes(g['reclaimable_bytes'])} reclaimable")

    if not args.skip_perceptual:
        from photofocus import perceptual, neardup
        print("[4/5] perceptual hashing")
        n = perceptual.compute(conn, root, progress=_bar("phash"))
        if n == 0:
            print("  up to date")
        print("[5/5] near-duplicate grouping + ranking")
        near = neardup.rebuild_near(conn)
        if not near:
            print("  no near-duplicate groups")
        for kind, st in near.items():
            extra = f", {st['undecided']} undecided (run `pick`)" if st["undecided"] else ""
            print(f"  {kind}: {st['groups']} groups, {st['moves']} to move{extra}")
        from photofocus import overrides
        overrides.reapply(conn)  # picks made by hand in the app outlive a rescan
    else:
        print("[4-5/5] perceptual stages — skipped (--skip-perceptual)")

    conn.close()
    print("\nDone. Run `report` to render the review surface.")
    return 0


def cmd_report(args: argparse.Namespace) -> int:
    from photofocus import db, report
    from photofocus.report import _human_bytes
    from photofocus.db import DB_DIRNAME

    root = _resolve_root(args.root)
    conn = db.connect(root)
    strength = None if getattr(args, "no_wb", False) else getattr(args, "strength", 0.6)
    data = report.write(conn, root, wb_strength=strength, progress=_bar("white balance"))
    conn.close()
    s = data["summary"]
    print(f"{s['total_files']} files, {s['groups']} duplicate groups, "
          f"{_human_bytes(s['reclaimable_bytes'])} reclaimable")
    print(f"  {root / DB_DIRNAME / 'report.html'}")
    print(f"  {root / DB_DIRNAME / 'manifest.json'}")
    return 0


def cmd_settings(args: argparse.Namespace) -> int:
    """Report what the camera was set to, and which photos have unusual settings."""
    from photofocus import db, ingest, metadata, settings

    root = _resolve_root(args.root)
    conn = db.connect(root)
    ingest.ingest(conn, root)
    metadata.extract(conn, root, progress=_bar("meta"))
    settings.extract(conn, root, progress=_bar("settings"))
    settings.print_summary(settings.summarize(conn))
    conn.close()
    return 0


def cmd_pick(args: argparse.Namespace) -> int:
    """Choose the best shot in each undecided group (eyes open, then sharpness)."""
    from photofocus import db, neardup, pick, settings

    root = _resolve_root(args.root)
    conn = db.connect(root)
    if args.redo:
        neardup.rebuild_near(conn)
    settings.extract(conn, root, progress=_bar("settings"))
    st = pick.run(conn, root, progress=_bar("pick"))
    from photofocus import cull, overrides
    found = cull.rebuild(conn, root, progress=_bar("cull"))
    if found:
        print("Worth a second look (nothing is set aside): "
              + ", ".join(f"{n} {k}" for k, n in found.items()))
    from photofocus import scenes
    sc = scenes.rebuild(conn, root)
    if sc["groups"]:
        print(f"Same scene: {sc['groups']} groups, {sc['files']} files, {sc['moves']} set aside")
    overrides.reapply(conn)  # picks made by hand in the app win over the automatic ones
    conn.close()
    if not st["groups_in"]:
        print("No undecided groups. (Run `scan` first, or `pick --redo` to choose again.)")
        return 0
    print(f"{st['groups_in']} undecided groups -> {st['groups_out']} groups resolved: "
          f"{st['kept']} files kept, {st['moves']} marked to move"
          + (f", {st['split_off']} photos judged distinct and left alone" if st["split_off"] else ""))
    if st.get("live_clips"):
        print(f"{st['live_clips']} Live Photo clips will move together with their photos.")
    print("Run `report` to review the picks before `apply`.")
    return 0


def cmd_fix(args: argparse.Namespace) -> int:
    """Write colour-corrected copies of every kept photo into <root>/_fixed/."""
    from photofocus import db, fix, settings
    from photofocus.media import FIXED_DIRNAME

    root = _resolve_root(args.root)
    conn = db.connect(root)
    if conn.execute("SELECT COUNT(*) FROM files").fetchone()[0] == 0:
        print("Nothing indexed yet. Run `scan` first.")
        return 1
    settings.extract(conn, root, progress=_bar("settings"))
    st = fix.run(conn, root, strength=args.strength, force=args.force, progress=_bar("fix"),
                 raw_source=args.raw)
    conn.close()
    print(f"{st['shots']} shots: {st['camera']} from the camera's JPEG in the RAW, "
          f"{st['engine']} RAW converted by RawTherapee, "
          f"{st['developed']} RAW developed, {st['corrected']} corrected, "
          f"{st['copied']} copied unchanged, {st['skipped']} already done, {st['failed']} failed")
    if st["videos"]:
        print(f"{st['videos']} videos: {st['videos_copied']} copied, "
              f"{st['videos_skipped']} already there")
    if st["live_clips"]:
        print(f"{st['live_clips']} Live Photo clips left out (they stay in the original folder)"
              + (f", {st['live_removed']} removed from an earlier run" if st["live_removed"] else ""))
    if st["stale_removed"]:
        print(f"{st['stale_removed']} copies of photos that have since been set aside "
              "removed from _fixed")
    print(f"  {root / FIXED_DIRNAME}")
    return 1 if st["failed"] else 0


def cmd_apply(args: argparse.Namespace) -> int:
    """Move non-keepers into <root>/_dupes/. Dry run unless --confirm."""
    from photofocus import apply, db
    from photofocus.media import DUPES_DIRNAME
    from photofocus.report import _human_bytes

    root = _resolve_root(args.root)
    conn = db.connect(root)
    todo = apply.plan(conn, root)
    total = sum(m["size"] for m in todo)
    und = apply.undecided_count(conn)
    if und:
        print(f"note: {und} groups are still undecided and will be left alone (run `pick`).")
    if not args.confirm:
        for m in todo[:20]:
            print(f"  would move  {m['rel_path']}  ->  {m['to']}")
        if len(todo) > 20:
            print(f"  ... and {len(todo) - 20} more")
        mine = sum(1 for m in todo if m["by_hand"])
        print(f"\nDry run: {len(todo)} files ({_human_bytes(total)}) would move inside {root}: "
              f"{len(todo) - mine} to {DUPES_DIRNAME}, {mine} set aside by hand to _rejected. "
              "Re-run with --confirm to move them.")
        conn.close()
        return 0
    st = apply.apply(conn, root, progress=_bar("move") if todo else None)
    conn.close()
    print(f"Moved {st['moved']} files: {st['dupes']} to {DUPES_DIRNAME}, {st['rejected']} to _rejected"
          + (f" ({st['skipped']} skipped: already present there)" if st["skipped"] else "")
          + ". `undo` reverses this.")
    return 0


def cmd_undo(args: argparse.Namespace) -> int:
    from photofocus import apply, db

    root = _resolve_root(args.root)
    conn = db.connect(root)
    st = apply.undo(conn, root)
    conn.close()
    if not st["restored"] and not st["skipped"]:
        print("Nothing to undo.")
        return 0
    print(f"Restored {st['restored']} files"
          + (f"; {st['skipped']} could not be restored (missing, or original path occupied)"
             if st["skipped"] else "") + ".")
    return 1 if st["skipped"] else 0


def cmd_organise(args: argparse.Namespace) -> int:
    """Move kept photos into dated folders. Dry run unless --confirm."""
    from photofocus import db, organise

    root = _resolve_root(args.root)
    conn = db.connect(root)
    try:
        if args.undo:
            st = organise.undo(conn, root, progress=_bar("undo"))
            print(f"Put {st['restored']} files back"
                  + (f"; {st['skipped']} could not be put back" if st["skipped"] else "") + ".")
            return 1 if st["skipped"] else 0
        todo = organise.plan(conn, root, args.layout, args.rename)
        if not args.confirm:
            for m in todo["moves"][:20]:
                print(f"  would move  {m['from']}  ->  {m['to']}")
            if len(todo["moves"]) > 20:
                print(f"  ... and {len(todo['moves']) - 20} more")
            print(f"\nDry run: {len(todo['moves'])} files would move, {todo['in_place']} are already "
                  f"in place, {todo['undated']} have no date, {todo['conflicts']} would collide "
                  "and stay. Re-run with --confirm to move them.")
            return 0
        st = organise.apply(conn, root, args.layout, args.rename,
                            progress=_bar("move") if todo["moves"] else None)
        print(f"Moved {st['moved']} files ({st['skipped']} left alone, {st['undated']} undated). "
              "`organise --undo` reverses this.")
        return 0
    finally:
        conn.close()


def cmd_clean(args: argparse.Namespace) -> int:
    """Show what the tool has left in the folder and remove the chosen parts."""
    from photofocus import clean, db
    from photofocus.report import _human_bytes

    root = _resolve_root(args.root)
    use = clean.usage(root)
    labels = {
        "cache": "cache   previews + thumbnails, rebuilt on demand",
        "dupes": "dupes   duplicates moved aside by `apply`",
        "rejected": "rejected  photos set aside by hand, moved by `apply`",
        "index": "index   index, report, undo history (includes cache)",
        "fixed": "fixed   colour-corrected copies (never removed by clean)",
    }
    print(f"Left in {root} by photofocus:\n")
    for key in ("cache", "dupes", "rejected", "index", "fixed"):
        u = use[key]
        print(f"  {_human_bytes(u['bytes']):>10}  {u['files']:>6} files  {labels[key]}")

    parts = [p for p in clean.PARTS if args.all or getattr(args, p)]
    if not parts:
        print("\nNothing selected. Choose --cache, --dupes, --rejected, --index or --all "
              "(add --confirm to actually delete).")
        return 0

    pending = 0
    if (root / db.DB_DIRNAME / db.DB_FILENAME).exists():
        conn = db.connect(root)
        pending = conn.execute("SELECT COUNT(*) FROM moves").fetchone()[0]
        if args.confirm and "dupes" in parts and "index" not in parts:
            conn.execute("DELETE FROM moves")  # nothing left to undo
            conn.commit()
        conn.close()

    if "dupes" in parts:
        print(f"\n--dupes PERMANENTLY DELETES the {use['dupes']['files']} files in "
              f"{use['dupes']['path']}.")
    if "index" in parts and "dupes" not in parts and pending and use["dupes"]["files"]:
        print(f"\nnote: removing the index forgets where {pending} moved files came from, "
              "so `undo` will no longer work. They stay in _dupes, with their original "
              "sub-folders, and can still be moved back by hand.")
    if not args.confirm:
        print(f"\nDry run: would remove {', '.join(parts)}. Re-run with --confirm.")
        return 0
    freed = clean.remove(root, parts)
    print(f"\nRemoved {', '.join(parts)}: {_human_bytes(freed)} freed.")
    return 0


def cmd_auto(args: argparse.Namespace) -> int:
    """scan -> settings -> pick -> report in one go. Moves and fixes nothing."""
    args.skip_metadata = args.skip_perceptual = False
    args.redo = False
    for step in (cmd_scan, cmd_settings, cmd_pick, cmd_report):
        print(f"\n=== {step.__name__[4:]} ===")
        rc = step(args)
        if rc:
            return rc
    print("\nNext: open the report, then `apply --confirm` to move duplicates "
          "and `fix` to write colour-corrected copies.")
    return 0


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="photofocus",
        description="Clean up a folder of photos and videos: remove duplicates, keep the "
                    "best shot of each burst, and write colour-corrected copies.",
        epilog=about(),
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    p.add_argument("--version", action="version", version=f"photofocus {__version__}")
    sub = p.add_subparsers(dest="command", required=True)

    def with_root(sp: argparse.ArgumentParser) -> argparse.ArgumentParser:
        sp.add_argument("root", help="path to the media folder to process")
        return sp

    scan_p = with_root(sub.add_parser("scan", help="stages 0-2: index, metadata, hash, exact-dupe groups (no AI)"))
    scan_p.add_argument("--skip-metadata", action="store_true",
                        help="skip the exiftool pass (faster; exact-dupe detection doesn't need it)")
    scan_p.add_argument("--skip-perceptual", action="store_true",
                        help="skip perceptual hashing + near-dup grouping (exact dupes only)")
    scan_p.set_defaults(func=cmd_scan)
    with_root(sub.add_parser("decide", help="stage 5: AI adjudication of unresolved groups (not implemented; use pick)")).set_defaults(
        func=_not_yet("decide", 4)
    )
    report_p = with_root(sub.add_parser("report", help="render report.html / manifest.json"))
    report_p.add_argument("--strength", type=float, default=0.6,
                          help="strength of the white-balance previews, 0-1 (default 0.6); "
                               "pass the same value to `fix`")
    report_p.add_argument("--no-wb", action="store_true",
                          help="leave out the white-balance previews")
    report_p.set_defaults(func=cmd_report)
    with_root(sub.add_parser("settings", help="report camera settings and flag unusual ones")).set_defaults(
        func=cmd_settings
    )
    pick_p = with_root(sub.add_parser("pick", help="choose the best shot per group locally (eyes open, sharpness)"))
    pick_p.add_argument("--redo", action="store_true",
                        help="discard earlier picks and choose again")
    pick_p.set_defaults(func=cmd_pick)
    fix_p = with_root(sub.add_parser("fix", help="write colour-corrected copies of kept photos into <root>/_fixed/"))
    fix_p.add_argument("--strength", type=float, default=0.6,
                       help="how far to correct photos taken on auto white balance, 0-1 (default 0.6)")
    fix_p.add_argument("--force", action="store_true", help="redo photos already fixed")
    fix_p.add_argument("--raw", choices=("camera", "auto", "engine", "develop"), default=None,
                       help="where a RAW's picture comes from: 'camera' uses the full-size JPEG the "
                            "camera stored inside the RAW (default), 'engine' converts the sensor data "
                            "with RawTherapee if it is installed, 'auto' does that only for photos "
                            "corrected a long way, 'develop' uses the plain built-in converter")
    fix_p.set_defaults(func=cmd_fix)
    apply_p = with_root(sub.add_parser("apply", help="move non-keepers into <root>/_dupes/ (dry run by default)"))
    apply_p.add_argument("--confirm", action="store_true", help="actually move the files")
    apply_p.set_defaults(func=cmd_apply)
    with_root(sub.add_parser("undo", help="reverse the last apply")).set_defaults(func=cmd_undo)
    org_p = with_root(sub.add_parser("organise", help="move kept photos into dated folders (dry run by default)"))
    org_p.add_argument("--layout", default="year/month", choices=["year", "year/month", "year/month/day"],
                       help="folder layout (default year/month)")
    org_p.add_argument("--rename", action="store_true",
                       help="also put the capture date and time in front of each file name")
    org_p.add_argument("--undo", action="store_true", help="put the last organise run back")
    org_p.add_argument("--confirm", action="store_true", help="actually move the files")
    org_p.set_defaults(func=cmd_organise)
    clean_p = with_root(sub.add_parser("clean", help="show / remove what the tool left in the folder (dry run by default)"))
    clean_p.add_argument("--cache", action="store_true", help="remove previews + thumbnails (always safe)")
    clean_p.add_argument("--dupes", action="store_true", help="permanently delete the _dupes folder")
    clean_p.add_argument("--rejected", action="store_true",
                         help="permanently delete the _rejected folder (photos set aside by hand)")
    clean_p.add_argument("--index", action="store_true", help="remove the index, report and undo history")
    clean_p.add_argument("--all", action="store_true", help="cache + dupes + index")
    clean_p.add_argument("--confirm", action="store_true", help="actually delete")
    clean_p.set_defaults(func=cmd_clean)
    with_root(sub.add_parser("auto", help="scan + settings + pick + report (changes nothing)")).set_defaults(
        func=cmd_auto
    )
    sub.add_parser("doctor", help="verify the runtime environment").set_defaults(func=cmd_doctor)

    return p


def main(argv: list[str] | None = None) -> int:
    from photofocus import runtime

    runtime.setup()  # find exiftool / ffmpeg
    parser = build_parser()
    args = parser.parse_args(argv if argv is not None else sys.argv[1:])
    return args.func(args)
