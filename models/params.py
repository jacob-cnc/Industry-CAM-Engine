"""Machining parameters for Industry CAM Engine.

Defines roughing and finishing parameter sets.
Zero external dependencies.
"""

from dataclasses import dataclass
from math import isfinite
from enum import Enum


def final_contour_tool(fin_allowance, rough_tool, finish_tool):
    """Which tool cuts the final contour (a tool number or a ToolDef, as passed).

    Finish allowance 0 (owner ruling 2026-12-09, issue #31): the roughing tool,
    whatever tool the finish panel holds. Otherwise the finish tool, or the
    roughing tool when there is none. One rule for the Program tab's Generate
    and its preview, so they cannot disagree on the tool.
    """
    if fin_allowance == 0 or finish_tool is None:
        return rough_tool
    return finish_tool


class FaceFeed(Enum):
    """How face roughing removes the stock in front of the finished face (Z0).

    X: radial levels at constant Z, stepping Z by the roughing DOC (on the radius).
    Z: axial columns at constant X, stepping X by the roughing DOC (on the radius).
    The pass ORDER is fixed by the side, not by this choice (owner 2026-12-10,
    issue #26): OD passes progress X+ toward X-, ID passes X- toward X+.
    """
    X = "x"
    Z = "z"


@dataclass(frozen=True)
class FacingParams:
    """A profile block's facing settings (owner rulings 2026-12-10, issue #26).

    The segments define the part; facing is an operation setting. The finished
    face is always Z0 (Z is touched off on the faced end). Feeds, speeds and DOC
    come from the block's roughing / finish settings.

    Coordinates:
        stock_face_z: where the raw bar end is (inches, + is in front of Z0)
        face_limit_x: where facing stops (DIAMETER): the inner diameter for an
            OD block (0 = full face), the outer diameter for an ID block
        approach_x: where the cleanup and finish come in when Finish with
            Facing is off (DIAMETER), at or outside the first point (OD), at or
            inside it (ID)
        approach_z: the approach Z when no stock stands in front of Z0
            (inches); at or below the allowance it is raised to the allowance
            + .050, as Z Start always was
    """
    face_roughing: bool
    finish_with_facing: bool
    stock_face_z: float
    face_limit_x: float
    approach_x: float
    approach_z: float
    feed_direction: FaceFeed = FaceFeed.X
    # Profile Off (a facing-only block, owner ruling 2026-12-10 on issue #26):
    # no segments; the block faces the rectangle X start..X end (DIAMETER) by
    # Z start..Z end, starting at (X start, Z start). Z start is the raw face,
    # Z end the finished face (normally 0). OD: X start > X end (outside in);
    # ID: X start < X end (bore out). Stock face Z / Face limit X are not used.
    profile: bool = True
    rect_x_start: float | None = None
    rect_x_end: float | None = None
    rect_z_start: float | None = None
    rect_z_end: float | None = None


class RoughingStrategy(Enum):
    """Roughing pass generation strategy."""
    STAIRCASE = "staircase"
    OFFSET_CONTOUR = "offset_contour"


@dataclass(frozen=True)
class RoughingParams:
    """Parameters controlling roughing pass generation.

    Coordinates:
        doc_dia: Depth of cut in DIAMETER per pass (inches)
        feed: Feed rate (inches/rev)
        fin_allowance: Finish allowance in DIAMETER (inches). Engine converts to radius for offset.
        peck_length: Peck interval along toolpath (inches). None if peck disabled.
        spindle_rpm: Spindle speed for dwell calculations and G-code header.
    """
    doc_dia: float
    feed: float
    strategy: RoughingStrategy
    fin_allowance: float = 0.005
    peck_enabled: bool = False
    peck_length: float | None = None
    spindle_rpm: float = 1200.0


@dataclass(frozen=True)
class FinishingParams:
    """Parameters controlling finish pass generation.

    Coordinates:
        doc_dia: Derived finish allowance / cutting passes, in DIAMETER (inches)
        feed: Finish feed rate (inches/rev)
        spring_pass: Repeat final contour once; excluded from cutting pass count
    """
    passes: int = 1
    doc_dia: float = 0.002  # Derived from allowance/passes at model/pipeline boundary.
    feed: float = 0.003
    spring_pass: bool = False

    def __post_init__(self):
        if type(self.passes) is not int or self.passes < 1:
            raise ValueError(
                f"Finish cutting passes must be a whole number of 1 or more. "
                f"Got: {self.passes!r}")
        if not isfinite(self.feed) or self.feed <= 0:
            raise ValueError(
                f"Finish feed must be a positive number of inches per revolution. "
                f"Got: {self.feed!r}")

    @staticmethod
    def doc_from_allowance(allowance: float, passes: int) -> float:
        if type(passes) is not int or passes < 1:
            raise ValueError(
                f"Finish cutting passes must be a whole number of 1 or more. "
                f"Got: {passes!r}")
        if not isfinite(allowance) or allowance < 0:
            raise ValueError(
                f"Finish allowance must be zero or a positive diameter. Got: {allowance!r}")
        if allowance == 0 and passes > 1:
            raise ValueError(
                f"{passes} finish cutting passes need material to divide between them, "
                "but the finish allowance is zero. Set an allowance, or use 1 pass.")
        return allowance / passes
