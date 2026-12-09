"""Atomic text-file writes for program files (debug campaign C1/C2/C3).

Write to a temp file in the same directory, fsync, then os.replace(). A reader
that already has the old file open - LinuxCNC running the program - keeps
reading the old, complete file; nobody ever sees a half-written one.
"""

import os


def atomic_write(path: str, text: str) -> None:
    d = os.path.dirname(os.path.abspath(path))
    tmp = os.path.join(d, f".{os.path.basename(path)}.tmp")
    try:
        with open(tmp, "w", encoding="utf-8") as f:
            f.write(text)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            os.remove(tmp)
