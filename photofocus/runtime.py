"""Where things are on this machine: the external tools (exiftool, ffmpeg) and
the per-user data folder.

On macOS and Linux the tools are system packages, already on PATH. On Windows
exiftool lives in the app's own tools folder (put there by app/setup.js), which
is added to PATH here so the rest of the code can call the tools by name."""

from __future__ import annotations

import os
import subprocess
import sys
import threading
from pathlib import Path

_TOOL_NAMES = ("exiftool.exe", "ffmpeg.exe", "exiftool", "ffmpeg")


def home() -> Path:
    """Per-user folder for the app's own state (the list of photo folders, the
    bundled tools). Photo indexes are not here: each lives in its photo folder."""
    env = os.environ.get("PHOTOFOCUS_HOME")
    if env:
        return Path(env)
    base = os.environ.get("LOCALAPPDATA") if sys.platform == "win32" else None
    new = Path(base) / "photofocus" if base else Path.home() / ".photofocus"
    # Carry over the folder list and tools from when the tool was called photo-dedup.
    old = new.with_name(new.name.replace("photofocus", "photo-dedup"))
    if old.is_dir() and not new.exists():
        try:
            old.rename(new)
        except OSError:
            return old   # in use right now: keep working from it, move it next time
    return new


def _tool_dirs() -> list[Path]:
    roots = [Path(p) for p in os.environ.get("PHOTOFOCUS_TOOLS", "").split(os.pathsep) if p]
    roots.append(home() / "tools")
    found = []
    for r in roots:
        if not r.is_dir():
            continue
        for d in (r, *sorted(p for p in r.iterdir() if p.is_dir())):
            if any((d / n).is_file() for n in _TOOL_NAMES):
                found.append(d)
    return found


def exiftool(args: list[str], text: bool = False, timeout: float = 600):
    """Run exiftool with the given arguments (without the program name).

    The arguments go through a UTF-8 argument file, not the command line: on
    Windows exiftool reads its command line in the system code page, so a path
    with characters outside it (accents, Japanese, ...) would not be found."""
    import tempfile

    fd, name = tempfile.mkstemp(prefix="photofocus-", suffix=".args")
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as f:
            f.write("\n".join(str(a) for a in args) + "\n")
        mode = {"text": True, "encoding": "utf-8", "errors": "replace"} if text else {}
        return subprocess.run(["exiftool", "-charset", "filename=utf8", "-@", name],
                              capture_output=True, timeout=timeout, **mode)
    finally:
        try:
            os.unlink(name)
        except OSError:
            pass


# --- exiftool kept running -----------------------------------------------------
#
# Starting exiftool costs more than the work when it is asked for one file at a
# time, as writing a copy does (the camera's JPEG out of a RAW, then the date
# and camera details onto the copy): measured on 32 MP CR3 files, copying the
# tags took 0.65 s with a start each time and 0.24 s without. So for that work
# a few are started once and kept (exiftool's -stay_open), each lent to one
# call at a time. A kept one ends by itself when its input closes, which also
# happens when this process ends in any way.

_kept: list = []
_kept_lock = threading.Lock()
_kept_n = 0


class _Kept:
    def __init__(self):
        global _kept_n
        self.p = subprocess.Popen(["exiftool", "-stay_open", "True", "-@", "-"], stdin=subprocess.PIPE,
                                  stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
        with _kept_lock:
            _kept_n += 1
            self.mark = b"{ready%d}" % (770000 + _kept_n)   # a number of its own: never taken for a picture's bytes

    def ask(self, args: list[str], timeout: float) -> bytes:
        number = self.mark[6:-1].decode()
        text = "\n".join(["-charset", "filename=utf8", *(str(a) for a in args), f"-execute{number}"]) + "\n"
        timer = threading.Timer(timeout, self.p.kill)   # the read below then ends
        timer.start()
        try:
            self.p.stdin.write(text.encode("utf-8"))
            self.p.stdin.flush()
            parts, tail = [], b""
            while True:
                chunk = self.p.stdout.read1(1 << 20)
                if not chunk:
                    raise RuntimeError("exiftool stopped")
                parts.append(chunk)
                tail = (tail + chunk)[-64:]
                end = tail.rstrip(b"\r\n")
                if end.endswith(self.mark) and len(end) < len(tail):
                    data = b"".join(parts)
                    return data[:data.rfind(self.mark)]
        finally:
            timer.cancel()

    def close(self):
        try:
            self.p.stdin.close()
            self.p.wait(5)
        except Exception:  # noqa: BLE001
            self.p.kill()


def exiftool_kept(args: list[str], timeout: float = 40) -> bytes:
    """Run exiftool with the given arguments on one that is kept running, and
    return what it printed. For work done a file at a time; `exiftool` starts
    a fresh one and is as good for many files in one call. Do not pass -q: it
    also silences the line that says the work is done. One that has not
    answered in `timeout` seconds (a file's work takes under one) is ended and
    the work done once more by a fresh one."""
    with _kept_lock:
        one = _kept.pop() if _kept else None
    try:
        if one is None:
            one = _Kept()
        out = one.ask(args, timeout)
    except Exception:  # noqa: BLE001 - it would not start, stopped or took too long: once more, the plain way
        if one is not None:
            one.close()
        return exiftool(args, timeout=timeout).stdout
    with _kept_lock:
        _kept.append(one)
    return out


def exiftool_release() -> None:
    """End the exiftools kept running (after a batch of work; more are started
    when next needed)."""
    with _kept_lock:
        mine, _kept[:] = list(_kept), []
    for one in mine:
        one.close()


def setup(gui: bool = False) -> None:
    """Put the tools on PATH. With `gui`, also stop every exiftool/ffmpeg call
    from flashing a console window (the app has no console of its own)."""
    dirs = [str(d) for d in _tool_dirs()]
    if dirs:
        os.environ["PATH"] = os.pathsep.join(dirs + [os.environ.get("PATH", "")])
    if gui and sys.platform == "win32":
        original = subprocess.Popen.__init__

        def quiet(self, *args, **kwargs):
            kwargs.setdefault("creationflags", subprocess.CREATE_NO_WINDOW)
            original(self, *args, **kwargs)

        subprocess.Popen.__init__ = quiet
