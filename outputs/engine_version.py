"""Which engine produced a program (debug campaign E7 / audit F19).

The G-code header had no engine version or commit, so a saved .ngc could not
be matched to the code that generated it. Read once per process from git;
'unknown' when git or the repository is not available.
"""

import datetime
import functools
import os
import subprocess

_REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


@functools.lru_cache(maxsize=1)
def engine_version() -> str:
    def git(*args):
        r = subprocess.run(["git", "-C", _REPO, *args], capture_output=True,
                           text=True, timeout=5)
        return r.stdout.strip() if r.returncode == 0 else ""
    try:
        commit = git("rev-parse", "--short", "HEAD")
        if not commit:
            return "unknown"
        branch = git("rev-parse", "--abbrev-ref", "HEAD") or "?"
        dirty = git("status", "--porcelain", "--untracked-files=no", "--",
                    "geometry", "planners", "pipeline", "outputs", "validation",
                    "transitions", "models", "gui", "tools")
        return f"{branch}@{commit}{'+local-changes' if dirty else ''}"
    except (OSError, subprocess.SubprocessError):
        return "unknown"


def header_line() -> str:
    stamp = datetime.datetime.now().strftime("%Y-%m-%d %H:%M")
    return f"; Engine: {engine_version()}, generated {stamp}"
