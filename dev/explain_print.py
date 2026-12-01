"""Scan a folder, optionally auto adjust it, and print every sentence the app
would show: the job lines, the group lines, both summaries and each photo's
Why panel. Usage: explain_print.py <folder> [--no-scan] [--auto] [--source auto]"""
import sys
import textwrap
from pathlib import Path

from photofocus import db, explain, jobs, runtime
runtime.setup()

root = Path(sys.argv[1])
args = sys.argv[2:]
conn = db.connect(root)
job = jobs.Job(root, "test")
if "--no-scan" not in args:
    jobs._scan(job, conn, root, {})
if "--source" in args:
    db.set_option(conn, "raw_source", args[args.index("--source") + 1])
if "--auto" in args:
    jobs._auto(job, conn, root, {})
print("JOB LOG:")
for line in job.log:
    print("  ", line)

print("\nGROUP LINES:")
for g in conn.execute("SELECT kind, reason FROM groups ORDER BY kind, id"):
    print(f"  [{g['kind']}] {g['reason']}")

print("\nSCAN SUMMARY:")
for line in explain.scan_summary(conn):
    print("   " + ("  " if line.get("sub") else "") + line["text"], len(line["ids"]))
print("\nAUTO SUMMARY:")
for line in explain.auto_summary(conn, root):
    print("   " + ("  " if line.get("sub") else "") + line["text"], len(line["ids"]))

for r in conn.execute("SELECT id, rel_path FROM files ORDER BY rel_path"):
    w = explain.for_file(conn, root, r["id"])
    print(f"\n== {r['rel_path']}  (role {w.get('role')}, hover: {explain.short(conn, r['id'])[:80]!r})")
    for it in w["items"]:
        mark = "*" if it["did"] else " "
        print(textwrap.fill(f"{mark} {it['label']}: {it['text']}  {it['act'] or ''}", 110,
                            subsequent_indent="      "))
conn.close()
