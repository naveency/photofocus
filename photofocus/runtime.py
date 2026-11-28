"""Where things are on this machine: the external tools (exiftool, ffmpeg) and
the per-user data folder.

On macOS and Linux the tools are system packages, already on PATH. On Windows
exiftool lives in the app's own tools folder (put there by app/setup.js), which
is added to PATH here so the rest of the code can call the tools by name."""

from __future__ import annotations

import os
import subprocess
import sys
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
