"""How the G-code writer prints a coordinate: the ONE rule.

outputs/gcode_writer.py formats every X / Z / I / K word with coord_format;
checks that must judge the coordinate the machine actually receives use the
same rule: printed() (F6 pilot depth, PR #29 review) and coord_text() (F2's
"prints as the start", pipeline._as_printed; audit 2026-12-10 item 3.2).

Imports from: nothing (stdlib only).
"""

from typing import Tuple

# unit mode -> (factor from inches, format spec). "z": never print -0.0000.
_FORMATS = {"inch": (1.0, "z.4f"), "metric": (25.4, "z.3f")}


def coord_format(unit_mode: str) -> Tuple[float, str]:
    """(conversion from inches, format spec) for a program in unit_mode."""
    return _FORMATS["metric" if unit_mode == "metric" else "inch"]


def coord_text(value_inches: float, unit_mode: str) -> str:
    """value as the G-code prints it (the digits, in the printed unit)."""
    conv, fmt = coord_format(unit_mode)
    return f"{value_inches * conv:{fmt}}"


def printed(value_inches: float, unit_mode: str) -> float:
    """value as the G-code prints it, in the printed unit (in or mm)."""
    return float(coord_text(value_inches, unit_mode))
