"""Read machine values from the active LinuxCNC INI (debug campaign E5).

hal/constants.py and the Help tab used hand-copied numbers that had drifted
from industry-cam.ini (X travel 4.25 vs 5.95 r, Z 0..23.5 vs -5..5, PID P 1000,
FERROR .005, ...). The INI is the source of truth (CLAUDE.md); these helpers
read it - the INI LinuxCNC was started with (INI_FILE_NAME), else the repo's
industry-cam.ini. A missing file or key gives the caller's fallback.
"""

import configparser
import functools
import os

_REPO_INI = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                         "industry-cam.ini")


def ini_path() -> str:
    env = os.environ.get("INI_FILE_NAME", "")
    return env if env and os.path.isfile(env) else _REPO_INI


@functools.lru_cache(maxsize=4)
def _load(path: str):
    cp = configparser.ConfigParser(strict=False, interpolation=None,
                                   inline_comment_prefixes=("#", ";"))
    cp.optionxform = str                 # INI keys are case-sensitive (P, D ...)
    try:
        cp.read(path)
    except configparser.Error:
        pass
    return cp


def ini_num(section: str, key: str, fallback: float, path: str = None) -> float:
    cp = _load(path or ini_path())
    try:
        return float(cp.get(section, key))
    except (configparser.Error, ValueError, TypeError):
        return fallback
