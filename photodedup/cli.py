"""photo-dedup command-line entrypoint.

Subcommands mirror the pipeline in PLAN.md:

    scan    stages 0-4: ingest, metadata, exact + near-dup grouping, ranking (no AI)
    decide  stage 5: AI adjudication of unresolved groups via `claude -p`
    report  render report.html / manifest.json
    apply   move non-keepers into <root>/_dupes/
    undo    reverse the last apply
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

from photodedup import __version__


def _check(label: str, ok: bool, detail: str = "") -> bool:
    mark = "OK " if ok else "MISSING"
    line = f"  [{mark}] {label}"
    if detail:
        line += f" — {detail}"
    print(line)
    return ok


def cmd_doctor(args: argparse.Namespace) -> int:
    """Verify external binaries, Python libs, and the Claude CLI are present.

    Doubles as the Phase 1 smoke test: a healthy container prints all-OK and a
    working `claude --version`.
    """
    print(f"photo-dedup {__version__} — environment check\n")
    ok = True

    print("External tools:")
    for tool, ver_args in (("exiftool", ["-ver"]), ("ffmpeg", ["-version"])):
        path = shutil.which(tool)
        detail = ""
        if path:
            try:
                out = subprocess.run(
                    [path, *ver_args], capture_output=True, text=True, timeout=30
                )
                detail = out.stdout.splitlines()[0].strip() if out.stdout else path
            except Exception as e:  # noqa: BLE001
                detail = f"present but errored: {e}"
        ok &= _check(tool, path is not None, detail or "not found")

    print("\nPython libraries:")
    for mod in ("PIL", "pillow_heif", "imagehash", "numpy", "rawpy", "cv2"):
        try:
            importlib.import_module(mod)
            ok &= _check(mod, True)
        except Exception as e:  # noqa: BLE001
            ok &= _check(mod, False, str(e))

    print("\nClaude Code CLI (only needed for `decide`):")
    from photodedup import claude_client

    try:
        ver = claude_client.claude_version()
        _check("claude", True, ver)
    except Exception as e:  # noqa: BLE001
        # Not fatal for `doctor` — deterministic stages don't need it — but warn.
        _check("claude", False, str(e))
        print("    (login once with: docker compose run --rm --entrypoint claude photo-dedup)")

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
    def cb(done: int, total: int):
        pct = (done / total * 100) if total else 100
        print(f"\r  {label}: {done}/{total} ({pct:.0f}%)", end="", flush=True)
        if done >= total:
            print()
    return cb


def cmd_scan(args: argparse.Namespace) -> int:
    """Stages 0-2: ingest → metadata → SHA-256 exact-dupe grouping. Fully deterministic."""
    from photodedup import db, ingest, metadata, hashing, grouping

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
    from photodedup.report import _human_bytes
    print(f"  {g['groups']} groups, {g['duplicates']} duplicate files, "
          f"{_human_bytes(g['reclaimable_bytes'])} reclaimable")

    if not args.skip_perceptual:
        from photodedup import perceptual, neardup
        print("[4/5] perceptual hashing")
        n = perceptual.compute(conn, root, progress=_bar("phash"))
        if n == 0:
            print("  up to date")
        print("[5/5] near-duplicate grouping + ranking")
        near = neardup.rebuild_near(conn)
        if not near:
            print("  no near-duplicate groups")
        for kind, st in near.items():
            extra = f", {st['undecided']} undecided→AI" if st["undecided"] else ""
            print(f"  {kind}: {st['groups']} groups, {st['moves']} to move{extra}")
    else:
        print("[4-5/5] perceptual stages — skipped (--skip-perceptual)")

    conn.close()
    print("\nDone. Run `report` to render the review surface.")
    return 0


def cmd_report(args: argparse.Namespace) -> int:
    from photodedup import db, report
    from photodedup.report import _human_bytes
    from photodedup.db import DB_DIRNAME

    root = _resolve_root(args.root)
    conn = db.connect(root)
    data = report.write(conn, root)
    conn.close()
    s = data["summary"]
    print(f"{s['total_files']} files, {s['groups']} duplicate groups, "
          f"{_human_bytes(s['reclaimable_bytes'])} reclaimable")
    print(f"  {root / DB_DIRNAME / 'report.html'}")
    print(f"  {root / DB_DIRNAME / 'manifest.json'}")
    return 0


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="photo-dedup",
        description="Deterministic-first photo/video de-duplication for a local media library.",
    )
    p.add_argument("--version", action="version", version=f"photo-dedup {__version__}")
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
    with_root(sub.add_parser("decide", help="stage 5: AI adjudication of unresolved groups")).set_defaults(
        func=_not_yet("decide", 4)
    )
    with_root(sub.add_parser("report", help="render report.html / manifest.json")).set_defaults(
        func=cmd_report
    )
    with_root(sub.add_parser("apply", help="move non-keepers into <root>/_dupes/")).set_defaults(
        func=_not_yet("apply", 5)
    )
    with_root(sub.add_parser("undo", help="reverse the last apply")).set_defaults(
        func=_not_yet("undo", 5)
    )
    sub.add_parser("doctor", help="verify the runtime environment").set_defaults(func=cmd_doctor)

    return p


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv if argv is not None else sys.argv[1:])
    return args.func(args)
