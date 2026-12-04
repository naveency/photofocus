"""Face and eye-state scoring for the `pick` stage. Runs fully locally.

Two models, because neither does the whole job alone:
  * YuNet (OpenCV)            finds faces, including small ones in group shots
  * MediaPipe Face Landmarker reads each face crop and reports how closed each
                              eye is (the eyeBlinkLeft / eyeBlinkRight scores)

Faces much smaller than the largest face in the frame are treated as background
people and ignored, so a stranger blinking at the back doesn't veto a photo."""

from __future__ import annotations

import os
import threading
import urllib.request
from pathlib import Path

import numpy as np
from PIL import Image

ANALYSIS_EDGE = 2048      # long edge of the image handed to score()
_DETECT_EDGES = (1600, 512)  # two passes: small faces, then close-up faces
_MIN_SCORE = 0.7
_MIN_FACE_PX = 24         # at analysis scale; smaller faces can't be read reliably
_BACKGROUND_RATIO = 0.35  # faces narrower than this x the largest are background
BLINK_CLOSED = 0.5        # mean blink score at or above this = eyes closed

_MODELS = {
    "face_detection_yunet_2023mar.onnx":
        "https://github.com/opencv/opencv_zoo/raw/main/models/face_detection_yunet/"
        "face_detection_yunet_2023mar.onnx",
    "face_landmarker.task":
        "https://storage.googleapis.com/mediapipe-models/face_landmarker/face_landmarker/"
        "float16/1/face_landmarker.task",
    # Not a face model: reads how people stand, for leveling (stance.py).
    "pose_landmarker_full.task":
        "https://storage.googleapis.com/mediapipe-models/pose_landmarker/pose_landmarker_full/"
        "float16/1/pose_landmarker_full.task",
    # Marks the skin, hair and clothes of a person: for brightening people in shade (adjust.py).
    "selfie_multiclass_256x256.tflite":
        "https://storage.googleapis.com/mediapipe-models/image_segmenter/selfie_multiclass_256x256/"
        "float32/latest/selfie_multiclass_256x256.tflite",
}


def _model_path(name: str) -> str:
    """Models are downloaded once into a per-user cache (app/setup.js does this
    up front, so picking works offline). PHOTOFOCUS_MODELS names another folder."""
    d = Path(os.environ.get("PHOTOFOCUS_MODELS") or Path.home() / ".cache" / "photofocus-models")
    old = d.with_name("photodedup-models")   # downloaded under the tool's earlier name
    if d.name == "photofocus-models" and old.is_dir() and not d.exists():
        try:
            old.rename(d)
        except OSError:
            pass
    p = d / name
    if not p.exists():
        d.mkdir(parents=True, exist_ok=True)
        tmp = p.with_suffix(p.suffix + ".part")
        urllib.request.urlretrieve(_MODELS[name], tmp)  # noqa: S310 - fixed https URLs
        tmp.replace(p)
    return str(p)


def _iou(a, b) -> float:
    ax, ay, aw, ah = a
    bx, by, bw, bh = b
    ix = max(0.0, min(ax + aw, bx + bw) - max(ax, bx))
    iy = max(0.0, min(ay + ah, by + bh) - max(ay, by))
    inter = ix * iy
    union = aw * ah + bw * bh - inter
    return inter / union if union > 0 else 0.0


class _QuietStderr:
    """Silence stderr at the file-descriptor level. The model libraries print
    start-up chatter from native code, which Python-level logging can't reach.

    Not on Windows, where it once damaged the index. OpenCV there carries a C
    runtime of its own and keeps the handle stderr had when it first wrote.
    Swapping descriptor 2 closes that handle; Windows gives its number to the
    next file opened, which is often the folder's index; and OpenCV's next
    warning (one is printed whenever a face detector is made) is written into
    the middle of that file. The chatter is turned down by the libraries' own
    settings instead (photofocus/__init__.py)."""

    def __enter__(self):
        self._saved = None
        if os.name == "nt":
            return
        self._saved = os.dup(2)
        self._null = os.open(os.devnull, os.O_WRONLY)
        os.dup2(self._null, 2)

    def __exit__(self, *exc):
        if self._saved is None:
            return
        os.dup2(self._saved, 2)
        os.close(self._null)
        os.close(self._saved)


class ScorerPool:
    """Face scoring for several photos at once: a FaceScorer of its own for each
    thread that asks, since one cannot be shared (the models keep state between
    calls). They are made when first needed and closed together."""

    def __init__(self):
        self._local = threading.local()
        self._all: list[FaceScorer] = []
        self._lock = threading.Lock()

    def score(self, img: Image.Image) -> dict:
        scorer = getattr(self._local, "scorer", None)
        if scorer is None:
            # One at a time: loading silences the whole process's stderr meanwhile.
            with self._lock:
                scorer = FaceScorer()
                self._all.append(scorer)
            self._local.scorer = scorer
        return scorer.score(img)

    def close(self):
        with self._lock:
            for scorer in self._all:
                scorer.close()
            self._all.clear()


class FaceScorer:
    def __init__(self):
        with _QuietStderr():
            self._load()

    def _load(self):
        import cv2
        import mediapipe as mp
        from mediapipe.tasks import python as mpp
        from mediapipe.tasks.python import vision

        self._cv2 = cv2
        self._mp = mp
        self._det = cv2.FaceDetectorYN.create(
            _model_path("face_detection_yunet_2023mar.onnx"), "", (320, 320),
            _MIN_SCORE, 0.3, 5000,
        )
        self._lm = vision.FaceLandmarker.create_from_options(
            vision.FaceLandmarkerOptions(
                base_options=mpp.BaseOptions(model_asset_path=_model_path("face_landmarker.task")),
                output_face_blendshapes=True, num_faces=1,
                min_face_detection_confidence=0.3, min_face_presence_confidence=0.3,
            )
        )

    def close(self):
        try:
            self._lm.close()
        except Exception:  # noqa: BLE001
            pass

    def _detect(self, rgb: np.ndarray) -> list[tuple[float, float, float, float, float]]:
        """Face boxes (x, y, w, h, score) in the coordinates of `rgb`."""
        cv2 = self._cv2
        h, w = rgb.shape[:2]
        bgr = cv2.cvtColor(rgb, cv2.COLOR_RGB2BGR)
        found = []
        for edge in _DETECT_EDGES:
            s = min(1.0, edge / max(h, w))
            small = bgr if s == 1.0 else cv2.resize(
                bgr, (max(1, round(w * s)), max(1, round(h * s))), interpolation=cv2.INTER_AREA)
            self._det.setInputSize((small.shape[1], small.shape[0]))
            _, faces = self._det.detect(small)
            if faces is None:
                continue
            for f in faces:
                x, y, fw, fh = (float(v) / s for v in f[:4])
                found.append((x, y, fw, fh, float(f[-1])))
            if s == 1.0:
                break  # image already smaller than this pass; the next adds nothing
        # Merge the passes: keep the higher-scoring box of any overlapping pair.
        found.sort(key=lambda f: -f[4])
        kept: list = []
        for f in found:
            if all(_iou(f[:4], k[:4]) < 0.4 for k in kept):
                kept.append(f)
        return kept

    def _blink(self, rgb: np.ndarray, box) -> float | None:
        """Mean eye-blink score (0 open .. 1 closed) for one face, or None."""
        cv2, mp = self._cv2, self._mp
        h, w = rgb.shape[:2]
        x, y, fw, fh = box
        m = 0.4 * max(fw, fh)  # the landmarker wants context around the face
        x0, y0 = int(max(0, x - m)), int(max(0, y - m))
        x1, y1 = int(min(w, x + fw + m)), int(min(h, y + fh + m))
        crop = rgb[y0:y1, x0:x1]
        if crop.size == 0:
            return None
        long_edge = max(crop.shape[:2])
        if long_edge != 384:
            s = 384 / long_edge
            crop = cv2.resize(crop, (max(1, round(crop.shape[1] * s)), max(1, round(crop.shape[0] * s))),
                              interpolation=cv2.INTER_AREA if s < 1 else cv2.INTER_CUBIC)
        crop = np.ascontiguousarray(crop)
        res = self._lm.detect(mp.Image(image_format=mp.ImageFormat.SRGB, data=crop))
        if not res.face_blendshapes:
            return None
        scores = {c.category_name: c.score for c in res.face_blendshapes[0]}
        left, right = scores.get("eyeBlinkLeft"), scores.get("eyeBlinkRight")
        if left is None or right is None:
            return None
        return float((left + right) / 2)

    def _face_sharpness(self, rgb: np.ndarray, box) -> float:
        cv2 = self._cv2
        h, w = rgb.shape[:2]
        x, y, fw, fh = box
        x0, y0, x1, y1 = int(max(0, x)), int(max(0, y)), int(min(w, x + fw)), int(min(h, y + fh))
        if x1 - x0 < 4 or y1 - y0 < 4:
            return 0.0
        g = cv2.cvtColor(rgb[y0:y1, x0:x1], cv2.COLOR_RGB2GRAY)
        g = cv2.resize(g, (128, 128), interpolation=cv2.INTER_AREA)
        return float(cv2.Laplacian(g, cv2.CV_64F).var())

    def score(self, img: Image.Image) -> dict:
        """Score one upright RGB image (long edge about ANALYSIS_EDGE)."""
        rgb = np.asarray(img.convert("RGB"))
        boxes = [b for b in self._detect(rgb) if b[2] >= _MIN_FACE_PX]
        if boxes:
            biggest = max(b[2] for b in boxes)
            boxes = [b for b in boxes if b[2] >= _BACKGROUND_RATIO * biggest]
        faces = []
        for b in sorted(boxes, key=lambda b: b[0]):
            faces.append({
                "box": [round(v) for v in b[:4]],
                "blink": self._blink(rgb, b[:4]),
                "sharp": self._face_sharpness(rgb, b[:4]),
            })
        closed = sum(1 for f in faces if f["blink"] is not None and f["blink"] >= BLINK_CLOSED)
        unknown = sum(1 for f in faces if f["blink"] is None)
        return {
            "faces": len(faces), "eyes_closed": closed, "eyes_unknown": unknown,
            "face_sharp": float(np.mean([f["sharp"] for f in faces])) if faces else None,
            "detail": faces,
        }


class Finder(FaceScorer):
    """The face detector alone, without the model that reads the eyes: for
    work that only needs to know where the faces are (adjust.py)."""

    def _load(self):
        import cv2

        self._cv2 = cv2
        self._det = cv2.FaceDetectorYN.create(
            _model_path("face_detection_yunet_2023mar.onnx"), "", (320, 320), _MIN_SCORE, 0.3, 5000)

    def close(self):
        pass


# Finders are lent out one per call and handed back (one cannot be shared
# between threads); a new one is made only when every existing one is busy.
_finders: list[Finder] = []
_finders_lock = threading.Lock()


def main_boxes(rgb: np.ndarray) -> list[tuple[float, float, float, float]]:
    """(x, y, w, h) of each main face in an upright 8-bit RGB array, in its
    pixels. Background faces are left out, as in `score`."""
    with _finders_lock:
        finder = _finders.pop() if _finders else None
    if finder is None:
        finder = Finder()
    try:
        boxes = [b for b in finder._detect(rgb) if b[2] >= _MIN_FACE_PX]
    finally:
        with _finders_lock:
            _finders.append(finder)
    if not boxes:
        return []
    biggest = max(b[2] for b in boxes)
    return [tuple(b[:4]) for b in boxes if b[2] >= _BACKGROUND_RATIO * biggest]


# --- the skin of a person ---------------------------------------------------------
#
# A model that marks, for a picture of a person, what is skin, hair, clothes
# and background (MediaPipe's "selfie multiclass", 16 MB, 0.1 s a person). It
# is lent out like the finders above.
_markers: list = []
_markers_lock = threading.Lock()
_marker_load = threading.Lock()


def _marker():
    import mediapipe as mp  # noqa: F401
    from mediapipe.tasks import python as mpp
    from mediapipe.tasks.python import vision

    with _QuietStderr():
        return vision.ImageSegmenter.create_from_options(vision.ImageSegmenterOptions(
            base_options=mpp.BaseOptions(model_asset_path=_model_path("selfie_multiclass_256x256.tflite")),
            output_confidence_masks=True, output_category_mask=False))


def skin(rgb: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """(skin, person) for an upright 8-bit RGB picture of a person or a few:
    how sure the model is, 0 .. 1, that each point is bare skin (face, neck,
    arms, hands), and that it is part of a person at all. Both are small
    pictures (256 x 256) to be stretched over the one given."""
    import mediapipe as mp

    with _markers_lock:
        marker = _markers.pop() if _markers else None
    if marker is None:
        with _marker_load:
            marker = _marker()
    try:
        res = marker.segment(mp.Image(image_format=mp.ImageFormat.SRGB, data=np.ascontiguousarray(rgb)))
        # background, hair, body skin, face skin, clothes, other things worn or held
        m = [np.asarray(c.numpy_view()).squeeze().astype(np.float32) for c in res.confidence_masks]
    finally:
        with _markers_lock:
            _markers.append(marker)
    return np.clip(m[2] + m[3], 0.0, 1.0), np.clip(1.0 - m[0], 0.0, 1.0)
