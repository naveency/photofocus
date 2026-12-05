"""photofocus: clean up a folder of photos and videos.

The name spells out what the tool does:

    F  Find duplicates
    O  Organise
    C  Correct colour
    U  Upload
    S  Select the best shot

Everything runs on the machine itself. The engine is this package; the desktop
app in app/ is a window over it, and `photofocus` is its command line.
"""

import os as _os

__version__ = "0.4.23"

# The model libraries (OpenCV, MediaPipe) print start-up chatter from native
# code. It is turned down here, by their own settings and before either is
# loaded, and not by redirecting stderr under them (see faces._QuietStderr).
for _name, _value in (("OPENCV_LOG_LEVEL", "ERROR"), ("GLOG_minloglevel", "2"), ("TF_CPP_MIN_LOG_LEVEL", "2")):
    _os.environ.setdefault(_name, _value)

# (letter, what it stands for, whether the tool does it yet). The app's About
# box and the command line's help are written from this.
ACRONYM = (
    ("F", "Find duplicates", True),
    ("O", "Organise", True),
    ("C", "Correct colour", True),
    ("U", "Upload", True),
    ("S", "Select the best shot", True),
)


def about() -> str:
    lines = [f"  {letter}  {text}{'' if done else '  (planned)'}" for letter, text, done in ACRONYM]
    return "FOCUS stands for:\n" + "\n".join(lines)
