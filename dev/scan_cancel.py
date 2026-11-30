"""Stop a scan part way through each slow stage, then scan again to the end."""
import shutil, sys, threading, time
from pathlib import Path

from photofocus import runtime
runtime.setup()
from photofocus import jobs

root = Path(sys.argv[1])
shutil.rmtree(root / ".photofocus", ignore_errors=True)


def run(stop_in: str | None):
    job = jobs.start(root, "scan")
    asked = None
    while job.state == "running":
        if stop_in and asked is None and job.stage == stop_in and job.done >= 5:
            asked = time.perf_counter()
            at = (job.done, job.total)
            job.cancel()
        time.sleep(0.01)
    took = f", stopped {time.perf_counter() - asked:.2f} s after asking at {at[0]} of {at[1]}" if asked else ""
    left = [t.name for t in threading.enumerate() if t.name.startswith("photofocus-work")]
    print(f"{job.state:10} in {job.view()['seconds']:6.1f} s{took}; worker threads left: {len(left)}; {job.error or job.log[-1]}")


for stage in ("Comparing how photos look", "Choosing the best shot in each group",
              "Looking for blurry, blank and accidental shots", None):
    run(stage)
