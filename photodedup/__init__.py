"""photo-dedup — deterministic-first media de-duplication.

The pipeline (scan → decide → report → apply) is fully deterministic except for
the `decide` stage, which shells out to the Claude Code CLI (`claude -p`) to
adjudicate only the groups that deterministic scoring could not resolve.
"""

__version__ = "0.2.0"
