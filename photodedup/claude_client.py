"""Thin wrapper around the Claude Code CLI (`claude -p`).

This is the ONLY place the tool talks to an LLM. It mirrors the myswitchboard
pattern: the container bakes in its own `claude` install with credentials in a
mounted volume at ~/.claude, so no API key is needed — auth comes from a one-time
`/login` inside the container.

Stage 5 (`decide`) calls `run_claude()` with a JSON-mode prompt + image thumbnails
and parses the structured result. Wiring of the adjudication prompt itself lands
in a later phase; for now this module exists so Phase 1's `doctor` can verify the
CLI is reachable and authenticated.
"""

from __future__ import annotations

import os
import shutil
import subprocess

# Default model for adjudication. Opus gives the best visual judgment on the
# tricky near-tie / burst groups that reach the AI stage. Overridable via env.
DEFAULT_MODEL = os.environ.get("PHOTODEDUP_MODEL", "opus")


def claude_path() -> str | None:
    """Absolute path to the `claude` executable, or None if not on PATH."""
    return shutil.which("claude")


def claude_version() -> str:
    """Return `claude --version` output. Raises if the CLI is missing/broken."""
    exe = claude_path()
    if not exe:
        raise FileNotFoundError("`claude` CLI not found on PATH")
    out = subprocess.run(
        [exe, "--version"], capture_output=True, text=True, timeout=30
    )
    if out.returncode != 0:
        raise RuntimeError(f"`claude --version` failed: {out.stderr.strip()}")
    return out.stdout.strip()


def build_cmd(
    *,
    model: str = DEFAULT_MODEL,
    system_prompt_file: str | None = None,
) -> list[str]:
    """Build the base `claude -p` argv used by the decide stage.

    Output is stream-json so we can read structured tool/result events. The
    caller feeds the actual prompt (group scorecard + image refs) over stdin and
    appends any per-call flags. Kept as a builder so Phase 4 can extend it without
    re-deriving the invariant flags.
    """
    cmd = [
        claude_path() or "claude",
        "-p",
        "--output-format",
        "stream-json",
        "--verbose",
        "--model",
        model,
    ]
    if system_prompt_file:
        cmd += ["--append-system-prompt-file", system_prompt_file]
    return cmd
