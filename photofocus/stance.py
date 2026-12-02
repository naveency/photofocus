"""How far the people standing in a photo lean, for leveling (level.py).

Each face found by the face detector marks a person. The body below the face
is handed to the MediaPipe pose model, and the line from the feet (or, when the
feet are hidden or out of frame, the hips) up to the shoulders is that person's
lean. Runs fully locally.

People are a rough guide: they shift their weight and lean towards one another,
so one person says little and a group is right to within a few degrees. That is
enough to tell which way a photo with no straight lines needs turning."""

from __future__ import annotations

import math
import threading

import numpy as np
from PIL import Image

from photofocus import faces

_MAX_LEAN = 20.0      # leaning further than this is not standing
_SEEN = 0.5           # the model's confidence that a joint is really in view

# Readers are lent out one per call and handed back, so several photos can be
# read at once (auto adjust of a whole folder works on several cores). One
# reader cannot be shared: the models keep state between calls. A reader is
# made only when every existing one is busy, so there are never more than the
# calls running at once, and loading is one at a time (it silences stderr).
_pool: list = []
_pool_lock = threading.Lock()
_load_lock = threading.Lock()


class _Lent:
    def __enter__(self):
        with _pool_lock:
            self.reader = _pool.pop() if _pool else None
        if self.reader is None:
            with _load_lock:
                self.reader = _Reader()
        return self.reader

    def __exit__(self, *exc):
        with _pool_lock:
            _pool.append(self.reader)


class _Reader(faces.FaceScorer):
    """The face detector of the best-shot picking, with a pose model behind it."""

    def _load(self):
        import cv2
        import mediapipe as mp
        from mediapipe.tasks import python as mpp
        from mediapipe.tasks.python import vision

        self._cv2 = cv2
        self._mp = mp
        self._det = cv2.FaceDetectorYN.create(
            faces._model_path("face_detection_yunet_2023mar.onnx"), "", (320, 320),
            faces._MIN_SCORE, 0.3, 5000,
        )
        self._lm = vision.PoseLandmarker.create_from_options(
            vision.PoseLandmarkerOptions(
                base_options=mpp.BaseOptions(model_asset_path=faces._model_path("pose_landmarker_full.task")),
                num_poses=1, min_pose_detection_confidence=0.3,
            )
        )

    def lean(self, rgb: np.ndarray, box) -> tuple[float, float, float, bool] | None:
        """(lean in degrees, body length in pixels, place across the frame from
        -1 to 1, whether the feet were seen) of the person whose face is in
        `box`; None when no standing body is found below it."""
        h, w = rgb.shape[:2]
        x, y, fw, fh = box
        cx = x + fw / 2.0
        x0, x1 = int(max(0, cx - 3 * fw)), int(min(w, cx + 3 * fw))
        y0, y1 = int(max(0, y - fh)), int(min(h, y + 9 * fh))
        crop = np.ascontiguousarray(rgb[y0:y1, x0:x1])
        if crop.size == 0:
            return None
        with faces._QuietStderr():
            res = self._lm.detect(self._mp.Image(image_format=self._mp.ImageFormat.SRGB, data=crop))
        if not res.pose_landmarks:
            return None
        marks = res.pose_landmarks[0]
        ch, cw = crop.shape[:2]

        def between(a: int, b: int):
            return ((marks[a].x + marks[b].x) / 2.0 * cw, (marks[a].y + marks[b].y) / 2.0 * ch,
                    min(marks[a].visibility, marks[b].visibility))

        shoulders, hips, ankles = between(11, 12), between(23, 24), between(27, 28)
        if shoulders[2] < _SEEN or hips[2] < _SEEN:
            return None
        foot = ankles if ankles[2] >= _SEEN else hips
        up, across = foot[1] - shoulders[1], shoulders[0] - foot[0]
        if up <= fh:                       # sitting, lying or cut off at the chest
            return None
        lean = math.degrees(math.atan2(across, up))   # positive: the head is to the right of the feet
        if abs(lean) > _MAX_LEAN:
            return None
        place = (x0 + (foot[0] + shoulders[0]) / 2.0) / w * 2.0 - 1.0
        return lean, math.hypot(up, across), place, foot is ankles


def face_light(im: Image.Image) -> float | None:
    """How bright the faces in the picture are, 0 black .. 1 white (the middle
    face when there are several), or None when there are none. Background
    faces are left out, as everywhere else."""
    found = face_levels(im)
    return float(np.median([f[0] for f in found])) if found else None


def face_levels(im: Image.Image) -> list[tuple[float, float]]:
    """(brightness 0 black .. 1 white, width as a share of the picture's long
    side) of each main face in the picture, in no particular order; empty when
    there are none."""
    rgb = np.asarray(im.convert("RGB"))
    with _Lent() as reader:
        boxes = [b for b in reader._detect(rgb) if b[2] >= faces._MIN_FACE_PX]
    if not boxes:
        return []
    biggest = max(b[2] for b in boxes)
    found = []
    for x, y, w, h, _score in boxes:
        if w < faces._BACKGROUND_RATIO * biggest:
            continue
        # The middle of the box: skin, without hair and background.
        part = rgb[int(max(0, y + 0.25 * h)):int(y + 0.75 * h), int(max(0, x + 0.25 * w)):int(x + 0.75 * w)]
        if part.size:
            found.append((float(np.median(part @ np.array([0.2126, 0.7152, 0.0722]))) / 255.0,
                          float(w) / max(rgb.shape[:2])))
    return found


def face_boxes(im: Image.Image) -> list[tuple[float, float, float, float]]:
    """(x, y, w, h) of every face in the picture, in its pixels. Background
    faces are kept: leveling must not cut into anyone's face (level.py)."""
    rgb = np.asarray(im.convert("RGB"))
    with _Lent() as reader:
        return [tuple(b[:4]) for b in reader._detect(rgb) if b[2] >= faces._MIN_FACE_PX]


def leans(im: Image.Image) -> list[tuple[float, float, float, bool]]:
    """(lean, weight, place, feet seen) for every person standing in the
    picture. Lean is in degrees, positive when the person leans to the right
    of the frame; weight is how much of the frame they take up; place runs
    from -1 at the left edge to 1 at the right."""
    rgb = np.asarray(im.convert("RGB"))
    with _Lent() as reader:
        boxes = [b for b in reader._detect(rgb) if b[2] >= faces._MIN_FACE_PX]
        if boxes:
            biggest = max(b[2] for b in boxes)
            boxes = [b for b in boxes if b[2] >= faces._BACKGROUND_RATIO * biggest]
        found = [reader.lean(rgb, b[:4]) for b in boxes]
    return [f for f in found if f is not None]
