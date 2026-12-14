"""Cases for the tool-policy table (audit 2026-12-10 item 1.3).

Every Tools-tab type x every orientation Q1-Q9 x five tool-table geometries
x every block kind. gui_result() drives Generate's own per-block code
(pipeline.program.ProgramBuilder; in the Program tab's code before audit 3.1)
for one case and returns what it does with the tool before
anything is planned: "planned" or "refused: <message>". The expected table
(tests/fixtures/tool_policy_table_8e2086c.json) was captured with it on
8e2086c, before the policy existed (scripts/regression/tool_policy_table.py),
so the table is the GUI's behaviour then; test_tool_policy_table.py holds the
policy, and the Program tab, to it.

Planning is replaced by a sentinel (Reached), so a case costs no kernel time:
profile blocks stop at pipeline.execute, grooves at groove_plunges, threads
at the Z-limit read that starts threading planning. Drilling plans for real
(a few moves).
"""

import copy
import itertools

from models.program import ProgramBlock
from models.tool import REFERENCE_INSERT
from tools.tool_card_data import TOOL_TYPES, ToolCardData, tool_card_to_tool_def

TOOL_N = 7
LABEL = "Blk"

# name -> card fields. "full": a CNMG432 with I/J, a blade and a drill point;
# the others take one thing away (or mark the insert as the reference insert).
GEOMETRIES = {
    "full": dict(nose_radius=0.016, front_angle=95.0, back_angle=175.0, blade_width=0.05,
                 iso_code="CNMG432", insert_code="CNMG"),
    "no_angles": dict(nose_radius=0.016, front_angle=0.0, back_angle=0.0, blade_width=0.05,
                      iso_code="CNMG432", insert_code="CNMG"),
    "no_geometry": dict(nose_radius=0.0, front_angle=0.0, back_angle=0.0, blade_width=0.05,
                        iso_code="", insert_code="Custom"),
    "no_blade_no_ic": dict(nose_radius=0.016, front_angle=95.0, back_angle=175.0,
                           blade_width=0.0, iso_code="", insert_code="Custom"),
    "ref_insert": dict(nose_radius=0.016, front_angle=0.0, back_angle=0.0, blade_width=0.05,
                       iso_code="", insert_code=REFERENCE_INSERT),
}

_STOCK = {"diameter": 1.0, "x_start": 0.0, "z_start": 0.05, "z_end": -1.0,
          "x_park": 3.0, "z_park": 3.0, "pilot_hole_dia": 0.0, "mode": "od"}
_ID_STOCK = dict(_STOCK, pilot_hole_dia=0.25, mode="id")
_OD_SEGS = [{"type": "line", "x": 0.9, "z": 0.0, "radius": 0},
            {"type": "line", "x": 0.9, "z": -0.6, "radius": 0},
            {"type": "line", "x": 1.0, "z": -0.6, "radius": 0},
            {"type": "line", "x": 1.0, "z": -1.0, "radius": 0}]
_ID_SEGS = [{"type": "line", "x": 0.4, "z": 0.0, "radius": 0},
            {"type": "line", "x": 0.4, "z": -0.5, "radius": 0},
            {"type": "line", "x": 0.25, "z": -0.5, "radius": 0}]


def _profile(stock, segs, facing=None):
    data = {"stock": dict(stock),
            "roughing": {"tool_number": TOOL_N, "doc_dia": 0.04, "feed": 0.006,
                         "strategy": "staircase", "fin_allowance": 0.004,
                         "peck_enabled": False, "peck_length": None, "spindle_rpm": 1200.0},
            "finishing": {"tool_number": TOOL_N, "passes": 1, "doc_dia": 0.002,
                          "feed": 0.003, "spindle_rpm": 1200.0, "spring_pass": False},
            "segments": list(segs)}
    if facing is not None:
        data["facing"] = dict(facing, profile=False, face_roughing=True,
                              finish_with_facing=True, stock_face_z=0.05)
    return data


def _groove(start_dia):
    return {"groove_type": "single", "z_start": -0.30, "z_end": -0.35, "groove_depth": 0.05,
            "start_diameter": start_dia, "peck_enabled": False, "peck_depth": 0.03,
            "peck_retract": 0.01, "feed": 0.002, "spindle_rpm": 600, "tool_number": TOOL_N}


_OD_THREAD = {"thread_standard": "UN", "designation": "custom", "major_diameter": 0.9,
              "pitch": 0.05, "thread_depth": 0.02706, "start_z": 0.05, "end_z": -0.5,
              "infeed_method": "modified_flank", "num_passes": 6, "spring_passes": 1,
              "chamfer_threads": 1.0, "num_starts": 1, "spindle_rpm": 400.0,
              "tool_number": TOOL_N, "is_internal": False, "fit": "mid", "thread_class": "2A"}
_ID_THREAD = {"thread_v": 2, "thread_type": "UNC", "designation": "1-8 UNC",
              "thread_class": "2B", "form": "60", "is_internal": True, "x_start": 1.0,
              "x_end": 1.0, "start_z": 0.1, "end_z": -0.5, "pitch": 0.125, "pilot_dia": 0.875,
              "spindle_rpm": 100.0, "num_passes": 6, "spring_passes": 1, "num_starts": 1,
              "entry_angle": 29.5, "tool_number": TOOL_N, "pitch_unit": "TPI"}

# block kind -> (ProgramBlock.block_type, saved params)
BLOCKS = {
    "od_profile": ("od_profile", _profile(_STOCK, _OD_SEGS)),
    "id_profile": ("id_profile", _profile(_ID_STOCK, _ID_SEGS)),
    "od_facing": ("od_profile", _profile(_STOCK, [], dict(rect_x_start=1.0, rect_x_end=0.0,
                                                          rect_z_start=0.05, rect_z_end=0.0))),
    "id_facing": ("id_profile", _profile(_ID_STOCK, [], dict(rect_x_start=0.25, rect_x_end=0.8,
                                                             rect_z_start=0.05,
                                                             rect_z_end=0.0))),
    "od_groove": ("grooving_od", _groove(0.9)),
    "id_groove": ("grooving_id", _groove(0.4)),
    "parting": ("parting", _groove(0.9)),
    "od_thread": ("threading_od", _OD_THREAD),
    "id_thread": ("threading_id", _ID_THREAD),
    "drilling": ("drilling", {"tool_number": TOOL_N, "spindle_rpm": 800.0, "feed": 0.004,
                              "z_start": 0.1, "z_end": -0.5, "peck_style": "none"}),
}


def card(tool_type: str, q: int, geometry: str) -> ToolCardData:
    g = GEOMETRIES[geometry]
    return ToolCardData(tool_number=TOOL_N, tool_type=tool_type, insert_code=g["insert_code"],
                        orientation=q, description="", nose_radius=g["nose_radius"],
                        front_angle=g["front_angle"], back_angle=g["back_angle"],
                        x_offset=0.0, z_offset=0.0, x_wear=0.0, z_wear=0.0,
                        blade_width=g["blade_width"], iso_code=g["iso_code"],
                        point_angle=118.0)


def tool_def(tool_type: str, q: int, geometry: str):
    return tool_card_to_tool_def(card(tool_type, q, geometry))


def case_keys():
    """(tool type, Q, geometry, block kind) in table order."""
    return list(itertools.product(TOOL_TYPES, range(1, 10), GEOMETRIES, BLOCKS))


def key_text(key) -> str:
    return "|".join(map(str, key))


class Reached(Exception):
    """Planning started: every tool check before it passed."""


def _reached(*_a, **_k):
    raise Reached()


def planning_stubs():
    """(object, attribute, replacement) for the first planning call of each
    block kind. Apply with monkeypatch.setattr (tests) or setattr (script)."""
    import pipeline.program as prog
    import planners.grooving_planner as gp
    import validation.cycle_time as ct
    return [(prog, "pipeline_execute", _reached), (gp, "groove_plunges", _reached),
            (ct, "_limits", _reached)]


def gui_result(key) -> str:
    """What Generate's per-block code (pipeline.program.ProgramBuilder, which
    the Program tab's Generate runs) does with this case's tool: "planned",
    "refused: <message>", or "error: <type>: <message>"."""
    from outputs.gcode_writer import GCodeWriter
    from pipeline.program import ProgramBuilder
    tool_type, q, geometry, kind = key
    tdef = tool_def(tool_type, q, geometry)
    block_type, params = BLOCKS[kind]
    block = ProgramBlock(block_id=1, block_type=block_type, tool_number=TOOL_N, label=LABEL,
                         params_data=copy.deepcopy(params))
    builder = ProgramBuilder(tool_resolver=lambda n: tdef if n == TOOL_N else None)
    writer = GCodeWriter()
    try:
        if block.is_profile:
            builder.profile_block(block, writer)
        elif block.is_threading:
            builder.threading_block(block, writer, clear_x=1.0, first=True)
        elif block.is_drilling:
            builder.drilling_block(block, writer, first=True)
        else:
            builder.grooving_block(block, writer, clear_x=1.0, first=True)
    except Reached:
        return "planned"
    except ValueError as exc:
        return f"refused: {exc}"
    except Exception as exc:  # recorded, so a change shows up in the table
        return f"error: {type(exc).__name__}: {exc}"
    return "planned"
