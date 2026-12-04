"""Time "Write corrected copies" on a scanned copy of a folder, the way the app
runs it, and print a checksum of what was written (to show a change leaves the
copies as they were, to the byte). `_fixed` is removed first.

    copies_bench.py <folder> [--source camera|auto|engine] [--scan] [--auto]

--scan starts from no index; --auto runs "Auto adjust all" first."""
import hashlib
import shutil
import sys
import time
from pathlib import Path

from photofocus import runtime

runtime.setup()
from photofocus import db, jobs  # noqa: E402

root = Path(sys.argv[1])
source = sys.argv[sys.argv.index("--source") + 1] if "--source" in sys.argv else "camera"
if "--scan" in sys.argv:
    shutil.rmtree(root / ".photofocus", ignore_errors=True)
shutil.rmtree(root / "_fixed", ignore_errors=True)
conn = db.connect(root)
if "--scan" in sys.argv:
    jobs._scan(jobs.Job(root, "scan"), conn, root, {})
conn.execute("DELETE FROM fixes")
conn.commit()
db.set_option(conn, "raw_source", source)
if "--auto" in sys.argv:
    jobs._auto(jobs.Job(root, "auto"), conn, root, {})
job = jobs.Job(root, "fix")
t = time.perf_counter()
st = jobs._fix(job, conn, root, {})
took = time.perf_counter() - t
runtime.exiftool_release()
for line in job.log:
    print("  ", line)
h = hashlib.sha1()
n = 0
for p in sorted((root / "_fixed").rglob("*")):
    if p.is_file():
        h.update(p.name.encode())
        h.update(p.read_bytes())
        n += 1
print(f"{took:.1f} s for {st['shots']} photos; {n} files in _fixed, checksum {h.hexdigest()[:12]}")
