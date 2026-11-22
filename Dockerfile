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
    && curl -fsSL https://deb.nodesource.com/setup_22.x | bash - \
    && apt-get install -y --no-install-recommends nodejs \
    && rm -rf /var/lib/apt/lists/*

# Claude Code CLI — the `decide` stage shells out to `claude -p`.
RUN npm install -g @anthropic-ai/claude-code

# Non-root user; HOME holds the ~/.claude creds volume mount.
RUN useradd --create-home --uid 10001 app
ENV HOME=/home/app
WORKDIR /app

# Install Python deps first (better layer caching), then the package itself.
COPY pyproject.toml /app/pyproject.toml
COPY photodedup /app/photodedup
RUN pip install --no-cache-dir . \
    && chown -R app:app /app

# Pre-create the creds mount point owned by app (Docker would otherwise create
# it root-owned on first mount of an empty named volume).
RUN mkdir -p /home/app/.claude && chown -R app:app /home/app/.claude

USER app

# `docker compose run --rm photo-dedup scan /media` etc. With no args, prints help.
ENTRYPOINT ["photo-dedup"]
CMD ["--help"]
