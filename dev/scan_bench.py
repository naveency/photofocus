"""Time each stage of a scan, the way jobs._scan runs them."""
import shutil, sys, time
from pathlib import Path

from photofocus import runtime
runtime.setup()
from photofocus import db, jobs

root = Path(sys.argv[1])
if "--keep" not in sys.argv:
    shutil.rmtree(root / ".photofocus", ignore_errors=True)

class Timed(jobs.Job):
    def __init__(self, *a):
        super().__init__(*a)
        self.marks = []
    def begin(self, stage):
        self.marks.append((stage, time.perf_counter()))
        return super().begin(stage)

job = Timed(root, "scan")
conn = db.connect(root)
t0 = time.perf_counter()
jobs._scan(job, conn, root, {})
end = time.perf_counter()
marks = job.marks + [("end", end)]
for (name, a), (_, b) in zip(marks, marks[1:]):
    print(f"{b - a:8.1f} s  {name}")
print(f"{end - t0:8.1f} s  total")
for line in job.log:
    print("  ", line)
for t in ("files", "meta", "hashes", "settings", "quality", "looks", "groups", "group_members"):
    print(t, conn.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0])
