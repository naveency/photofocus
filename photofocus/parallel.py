"""Per-file work on several cores at once.

A scan spends its time on work done once per file: reading the file, pulling
the preview out of a RAW, decoding pictures, finding faces. Almost all of it
happens outside Python (exiftool and ffmpeg are separate programs; Pillow,
OpenCV, hashlib and the face models release Python's lock while they work), so
threads are enough to keep every core busy, with none of the cost of starting
more Python processes inside the packaged app.

Workers take files one at a time from a shared queue, never a fixed share
each. On processors with fast and slow cores (Intel's performance and
efficiency cores, Apple and other ARM chips) the fast ones simply get through
more files; nothing waits for a slow core to finish its share.

The index is only ever written by the thread that started the work: the
workers compute, `then` records."""

from __future__ import annotations

import os
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait


def cores() -> int:
    """Logical cores this process may use, on any processor and system. Where
    the process has been confined to some of the machine's cores (a container,
    `taskset`, a batch system) that smaller number counts, not the machine's."""
    n = None
    if hasattr(os, "process_cpu_count"):          # Python 3.13 and later
        n = os.process_cpu_count()
    elif hasattr(os, "sched_getaffinity"):        # Linux
        try:
            n = len(os.sched_getaffinity(0))
        except OSError:
            n = None
    return max(1, n or os.cpu_count() or 1)


def workers(limit: int | None = None) -> int:
    """How many files to work on at once. One core is left for the app itself
    (it goes on drawing pictures while a scan runs) once there are four or
    more. PHOTOFOCUS_WORKERS overrides the count; 1 means one file at a time."""
    env = os.environ.get("PHOTOFOCUS_WORKERS", "")
    if env.isdigit() and int(env) > 0:
        n = int(env)
    else:
        n = cores()
        if n >= 4:
            n -= 1
    return max(1, min(n, limit) if limit else n)


def for_each(fn, items, then=None, limit: int | None = None) -> None:
    """Call `fn(item)` for every item on several threads, and `then(item,
    result)` on the calling thread as each one finishes (in the order they
    finish, not the order given).

    An exception from `fn` or from `then` (a job being stopped raises one from
    its progress report) ends the work: files not started are dropped, the few
    in hand are finished, and the exception is passed on."""
    items = list(items)
    n = min(workers(limit), len(items))
    if n <= 1:
        for item in items:
            result = fn(item)
            if then:
                then(item, result)
        return
    pool = ThreadPoolExecutor(max_workers=n, thread_name_prefix="photofocus-work")
    try:
        waiting = iter(items)
        running: dict = {}

        def fill():
            # Only a little ahead of the workers, so stopping takes effect at once.
            while len(running) < 2 * n:
                item = next(waiting, _END)
                if item is _END:
                    return
                running[pool.submit(fn, item)] = item

        fill()
        while running:
            finished, _ = wait(running, return_when=FIRST_COMPLETED)
            for f in finished:
                item = running.pop(f)
                result = f.result()
                if then:
                    then(item, result)
            fill()
    finally:
        pool.shutdown(wait=True, cancel_futures=True)


_END = object()


def batches(items: list, largest: int, limit: int | None = None) -> list[list]:
    """Split work that is handed to a helper program many files at a time
    (exiftool) into enough batches to keep every worker busy, none larger than
    `largest`. Several smaller batches per worker, so a slow core holding one
    does not keep the rest waiting."""
    if not items:
        return []
    n = workers(limit)
    size = max(1, min(largest, -(-len(items) // (n * 2)))) if n > 1 else largest
    size = max(size, min(8, largest))   # starting exiftool costs more than a few files
    return [items[i:i + size] for i in range(0, len(items), size)]
