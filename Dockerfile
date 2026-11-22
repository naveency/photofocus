# photo-dedup container image.
#
# A batch CLI tool, not a daemon. Bakes in its OWN Claude Code install with its
# OWN credential store (mount a named volume at ~/.claude — see docker-compose.yml),
# fully decoupled from any Claude Code install on the host. Pattern mirrors
# myswitchboard / reports-web.
#
# Runtime state that must NOT live in the image (mount for these):
#   /home/app/.claude   -> Claude Code creds (named volume; one-time `/login`)
#   /media              -> the media folder to dedup (host bind, read-write)
#
# The deterministic stages (scan/report/apply/undo) need no network or creds;
# only `decide` shells out to `claude -p`.

FROM python:3.13-slim-bookworm

# System deps:
#   libimage-exiftool-perl — EXIF/QuickTime metadata + RAW embedded-preview extraction
#   ffmpeg                 — video keyframe extraction for video near-dup hashing
#   curl, ca-certs, gnupg  — NodeSource setup for the Claude Code CLI
# rawpy / opencv / Pillow / pillow-heif all ship manylinux wheels, so no compiler.
RUN apt-get update && apt-get install -y --no-install-recommends \
        libimage-exiftool-perl ffmpeg curl ca-certificates gnupg \
        libgl1 libegl1 libgles2 libglib2.0-0 libportaudio2 \
    && curl -fsSL https://deb.nodesource.com/setup_22.x | bash - \
    && apt-get install -y --no-install-recommends nodejs \
    && rm -rf /var/lib/apt/lists/*

# Claude Code CLI — the `decide` stage shells out to `claude -p`.
RUN npm install -g @anthropic-ai/claude-code

# Non-root user; HOME holds the ~/.claude creds volume mount.
RUN useradd --create-home --uid 10001 app
ENV HOME=/home/app
WORKDIR /app

# Face models for the `pick` stage, baked in so it runs with no network:
#   YuNet (OpenCV zoo)         — face detector, finds small faces in group shots
#   MediaPipe Face Landmarker  — per-face eye-blink scores
ENV PHOTODEDUP_MODELS=/opt/photodedup-models
RUN mkdir -p $PHOTODEDUP_MODELS \
    && curl -fsSL -o $PHOTODEDUP_MODELS/face_detection_yunet_2023mar.onnx \
        https://github.com/opencv/opencv_zoo/raw/main/models/face_detection_yunet/face_detection_yunet_2023mar.onnx \
    && curl -fsSL -o $PHOTODEDUP_MODELS/face_landmarker.task \
        https://storage.googleapis.com/mediapipe-models/face_landmarker/face_landmarker/float16/1/face_landmarker.task

# Install Python deps first against a stub package (so code edits don't re-download
# the heavy wheels), then the package itself.
COPY pyproject.toml /app/pyproject.toml
RUN mkdir -p /app/photodedup && touch /app/photodedup/__init__.py \
    && pip install --no-cache-dir . && pip uninstall -y photo-dedup
COPY photodedup /app/photodedup
# The stub install above leaves build/ behind, holding an empty __init__.py.
# setuptools only overwrites it when the real file is newer, which a freshly
# cloned file is not, so the stale build output must go first.
RUN rm -rf build ./*.egg-info \
    && pip install --no-cache-dir --no-deps . \
    && chown -R app:app /app

# Pre-create the creds mount point owned by app (Docker would otherwise create
# it root-owned on first mount of an empty named volume).
RUN mkdir -p /home/app/.claude && chown -R app:app /home/app/.claude

USER app

# `docker compose run --rm photo-dedup scan /media` etc. With no args, prints help.
ENTRYPOINT ["photo-dedup"]
CMD ["--help"]
