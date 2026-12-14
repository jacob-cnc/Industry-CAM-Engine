---
inclusion: auto
---

# Architecture Rules — Industry CAM Engine

## Module Dependency Order (strict)

```
models → tools → geometry → intervals → planners → transitions → validation → outputs → pipeline → gui
```

Each module may only import from modules to its LEFT in this chain. No exceptions.

## Module Responsibilities

| Module | Imports From | Responsibility | External Deps |
|--------|-------------|----------------|---------------|
| `models/` | Nothing | Pure dataclasses (ClosedProfile, StockDef, ToolMove, etc.). Exception: `models/tool_policy.py`, pure data-only tool rules shared by planners and validation (no I/O, no imports above `models/`); see ARCHITECTURE.md | None |
| `tools/` | `models/` | Tool geometry, reach analysis, TNR computation | None |
| `geometry/` | `models/`, `tools/` | Build123d zone construction, ZoneQueryAPI, boundary extraction | build123d, OCP |
| `intervals/` | `models/`, `geometry/` | Fiber/Interval classes wrapping kernel queries | None |
| `planners/` | `models/`, `tools/`, `intervals/` | Pass planning (staircase, offset-contour, face, cleanup) | None |
| `transitions/` | `models/`, `intervals/` | Retract/approach/link logic between passes | None |
| `validation/` | `models/`, `geometry/` | Shapely polygon construction, runtime safety checking | shapely |
| `outputs/` | `models/` | G-code writer, graph adapter, DXF, SVG, simulation adapter | ezdxf, matplotlib (export only) |
| `pipeline/` | Everything above | Orchestration, wires modules together | None |
| `gui/` | `outputs/`, `pipeline/`, `models/` | PyQtGraph visualization, Program Tab, Debug Tab, all Qt UI | pyqtgraph, PyQt5 |

## The 7 Design Principles

### P1: Top-Down Rule Propagation
Define rules at the highest level and let them cover all cases. No per-case special handling.

### P2: Geometry Kernel as Single Source of Truth
All geometric answers come from Build123d/OCCT. No hand math.

### P3: One Path, One Implementation
Every operation has exactly one code path. No fallbacks, no dual implementations.

### P4: Tool as Geometry
The tool is a geometric shape, not a scalar. It participates in offset and reach computations.

### P5: Explicit Over Implicit
Transitions are named objects. Intervals have merge methods. Every coordinate has a traceable origin.

### P6: Validate at Every Boundary
Pre-planning → Post-planning (Shapely) → Pre-output. Three gates, all must pass.

### P7: Separation of Boundary-Finding from Path-Ordering
Finding where material exists (Fiber/Interval) is separate from deciding cut order (planners).

## Hard Rules (NEVER violate)

1. **No silent fallbacks.** If an operation fails, it raises. Never produce degraded output.
2. **No dual implementations.** One function computes each geometric quantity. Period.
3. **No hand math on coordinates.** Offsets come from the kernel. Crossings come from queries.
4. **No dead code.** Every function has callers. Every import is used. Architecture check enforces this.
5. **Shapely validates every move.** Not spot-checks — every endpoint, every rapid, every feed.
6. **Build123d produces coordinates. Shapely confirms safety. G-code writer emits.** Three systems agreeing = high confidence.

## Allowed Arithmetic (Owner-Approved Exceptions)

Hard Rule 3 still holds: **new hand math on coordinates is forbidden.** The
sites below are the only exceptions. The owner approved them on 2026-12-11
(audit 3.3, architecture finding M4): axis-aligned nose offsets, closed-form
entry predictions and the move arithmetic around them stay closed-form, are
not routed through the kernel, and are proved against the kernel (or
Shapely) in tests.
Speed was measured (formula 0.2-0.3 us, kernel 0.6-5 ms) and is not the reason.
The owner may revoke any of them later; each marker says how to remove it.

Each site carries one marker block in the source, in this exact form:

```python
# HAND-MATH EXCEPTION (owner-approved 2026-12-11, audit 3.3)
#   Computes: <what it computes>
#   Kernel equivalent: <the kernel query that would replace it>
#   Cross-checked by: <test path>::<test name>   (one line per test)
#   To remove: <one line>
```

One row per marker (a function may hold several).
`tests/architecture/test_hand_math_exceptions_listed.py` fails if a marker is
not in this table, a row has no marker, or a named test does not exist. Adding
or removing an exception means changing the code, this table and its test
together, with the owner's approval.

| File | Function | Computes | Why allowed | Kernel equivalent | Cross-checked by |
|---|---|---|---|---|---|
| `planners/comp_contour.py` | `entry_corner_sliver` | The face-edge sliver a straight -Z comp entry onto an OD face chamfer leaves: `r*(1-sqrt(1-tan^2(turn/2)))*cos(turn)`. Decides straight-down vs collinear entry against `EDGE_SLIVER_LIMIT` (.002): motion-affecting. | It predicts the inside-corner position LinuxCNC's G42 will choose, in closed form; the kernel boolean gives the same number. | Face/chamfer wedge minus the nose disk at the G42 inside-corner centre; leftover thickness normal to the chamfer. | `tests/unit/test_hand_math_kernel.py::test_sliver_formula_vs_kernel`, `tests/unit/test_hand_math_kernel.py::test_sliver_limit_side_vs_kernel` |
| `planners/comp_contour.py` | `plan_comp_contour` | `turn = math.atan2(...)`: the first cut's angle from the -Z entry, the input to `entry_corner_sliver`. | Direction of a move (move arithmetic) feeding the closed-form sliver. | `gp_Dir2d(0, -1).Angle(gp_Dir2d(first cut))`, or the sliver measured on the kernel from the points. | `tests/unit/test_hand_math_kernel.py::test_comp_entry_sliver_vs_kernel` |
| `planners/comp_contour.py` | `_collinear_on` | Whether two moves run on one line the same way (normalised cross product < tol, dot > 0). | A direction comparison between moves, not a part coordinate. | `gp_Dir2d(d1).IsEqual(gp_Dir2d(d2), asin(tol))`. | `tests/unit/test_hand_math_kernel.py::test_collinear_on_vs_occt` |
| `planners/comp_contour.py` | `plan_comp_contour` | Comp-off chamfer drop: `entry_x = px + 2*(r - nose_centre_offset(tool)[0])`, the tip X that puts the nose's lowest X on the chamfer start's X. | An axis-aligned nose offset (one R, minus the tip offset). | The tip whose kernel nose disk has bounding-box min X at the chamfer start's X. | `tests/unit/test_hand_math_kernel.py::test_comp_off_chamfer_drop_vs_kernel` |
| `planners/comp_contour.py` | `plan_comp_contour` | ID mouth lead: `lead_len = math.hypot(...)`, a lead shorter than the nose radius is air. | Move arithmetic: a move's length. | `Edge.make_line(start, end).length`. | `tests/unit/test_hand_math_kernel.py::test_mouth_lead_vs_kernel_length` |
| `planners/face_planner.py` | `plan_rect` | Facing-only roughing: the deepest level `zb = Z end + allowance`, nose centres from nose-bottom levels (`z + R`, `zb + R`, clearance `+ R`), the 45 deg pull-offs, and the column air test (`c - R >= bar OD / 2`, `c + R <= pilot / 2`). | Axis-aligned allowance and nose offsets, and move arithmetic. | Top of `offset_face` of the part below Z end by the allowance; lowest Z of the kernel nose disk at each centre; kernel boolean of the disk with the bar (empty = air). | `tests/unit/test_hand_math_kernel.py::test_plan_rect_nose_levels_and_air_vs_kernel` |
| `planners/face_planner.py` | `rect_tip` | Imaginary tip of a nose centre: the centre moved by `models.tool.nose_centre_offset`. | An axis-aligned nose offset (+/-R or 0 per axis). | The point of the kernel nose disk's bounding box the Q names (corner Q1-Q4, edge midpoint Q5-Q8, centre Q9). | `tests/unit/test_hand_math_kernel.py::test_rect_tip_puts_the_tip_on_the_nose_box` |
| `planners/face_planner.py` | `rect_nose` | Nose centre of a programmed tip (`rect_tip`'s inverse). | As `rect_tip`. | As `rect_tip`. | `tests/unit/test_hand_math_kernel.py::test_rect_tip_puts_the_tip_on_the_nose_box` |
| `pipeline/pipeline.py` | `_execute_facing_only` | Facing-only finish nose centres (`level + R`, clearance `+ R`; the levels step uniformly from Z end + the allowance to Z end, the allowed pass-level pattern) and the 45 deg pull-off (`c_xs +/- pull`). The hand fail-closed nose-in-rectangle check that was here is gone (audit 1.5): the moves go through Gate 2 (`validate_all_moves` + `nose_gouges`) and the Shapely body / rapid-gate check. | Axis-aligned nose offsets and move arithmetic. | Kernel nose disks: lowest Z on the level / clearance; no overlap with the part below Z end or the bar outside the rectangle. | `tests/unit/test_hand_math_kernel.py::test_facing_only_finish_vs_kernel` |
| `validation/post_planning_validator.py` | `_nose_check` | Comp-off gouge check: nose centres = tip + `nose_centre_offset`; depth = R - the centre path's Shapely distance to the part (R + the deepest centre's depth when the path enters it). | Axis-aligned nose offset; the distance itself comes from Shapely. | Centres placed by LinuxCNC's own tip translation (`interp_queue.cc` `latheorigin_x/z`, transcribed); Shapely's swept nose (the centre path buffered by R) for the verdict; kernel distances (BRepExtrema) for the reported depth. | `tests/unit/test_hand_math_kernel.py::test_nose_check_vs_shapely_swept_disk` |
| `geometry/tool_outline.py` | `_drill` | Drill point axial length `radius / tan(point/2)` in the drill outline (also the tier-1 drill body of the rapid / gouge checks). | Closed-form cone. | The point edge at half the point angle to the axis (`gp_Dir2d.Angle`), cut at the drill radius. | `tests/unit/test_hand_math_kernel.py::test_drill_point_lengths_vs_kernel_angle` |
| `models/program.py` | `legacy_tip_length` | Drill point axial length `(D/2) / tan(point/2)`, turning a legacy saved program's depth into its Z end. | Closed-form cone; `models/` may not import the kernel. | As `_drill`. | `tests/unit/test_hand_math_kernel.py::test_drill_point_lengths_vs_kernel_angle` |
| `planners/face_planner.py` | `rect_nose_limits` | Nose-centre X limits of a facing-only rectangle: X start / X end / bar edge moved by the nose radius (axis-aligned), with the bar-edge and centreline clamps. Also used by `pipeline/pipeline.py` (facing-only finish) and `pipeline/model_builder.py::_check_facing_tool`. | An axis-aligned offset of straight lines by a constant; identical to the kernel offset. | X extents of `geometry.kernel_offset.offset_face` of the rectangle by -R (reflected across the axis for an OD X end on it) and of the bar by +R. | `tests/unit/test_hand_math_kernel.py::test_rect_nose_limits_vs_offset_face` |
| `planners/cleanup_planner.py` | `plan` | The cleanup's start X: X start + the allowance on OD (pre-campaign), X start - the allowance for the ID Finish with Facing face leg (issue #26). | An axis-aligned allowance offset. | X extent of `offset_face` of the face band inside X start (OD: max X) / outside it (ID: min X) by the allowance. | `tests/unit/test_hand_math_kernel.py::test_cleanup_start_x_vs_offset_face` |
| `planners/face_planner.py` | `_columns` | Feed in Z face columns' 45 deg pull-off: `x + away * 2 * FACE_PULL`, Z up by `FACE_PULL`. | Move arithmetic. | The pull-off edge at 45 deg to the axis (`gp_Dir2d.Angle`), ending in the cleared region (Shapely). | `tests/unit/test_hand_math_kernel.py::test_face_columns_pull_off_vs_kernel` |
| `models/tool.py` | `groove_corner_z` | Groove control point's Z offset from the blade's +Z edge: 0, `-w`, `-w/2` by Q. | An axis-aligned blade-width offset; `models/` may not import the kernel. | Z extent of the kernel blade rectangle (`geometry/tool_outline._groove`) about its controlled point. | `tests/unit/test_hand_math_kernel.py::test_groove_blade_vs_kernel_outline` |
| `planners/grooving_planner.py` | `groove_plunges` | `chuck_reach = w + groove_corner_z`: how far the blade reaches toward the chuck past the programmed point. | An axis-aligned blade-width offset. | Minus the lowest Z of the kernel blade rectangle about its controlled point. | `tests/unit/test_hand_math_kernel.py::test_groove_blade_vs_kernel_outline` |
| `planners/grooving_planner.py` | `corner_plunge_positions` | Each plunge's programmed Z: the blade's +Z edge moved by the Q corner offset (`z + shift`). | An axis-aligned blade-width offset. | The controlled point of the kernel blade rectangle placed with its +Z edge there. | `tests/unit/test_hand_math_kernel.py::test_groove_blade_vs_kernel_outline` |
| `models/program.py` | `blade_at` | The blade's physical Z interval `(z - chuck_reach, z - chuck_reach + w)`; drives the pilot / collision checks. | An axis-aligned blade-width offset; `models/` may not import the kernel. | Z bounds of the kernel blade rectangle translated to the programmed point. | `tests/unit/test_hand_math_kernel.py::test_groove_blade_vs_kernel_outline` |

## File Naming Conventions

- One class per file (for major classes): `staircase_planner.py`, `offset_contour_planner.py`
- Shared utilities: `_helpers.py` suffix (private to module)
- Protocols/interfaces: `protocols.py` in each module that defines them
- Tests mirror source: `tests/planners/test_staircase_planner.py`

## Error Handling Pattern

```python
# CORRECT: Raise with context
raise RuntimeError(
    f"boundary_at_x failed at x_dia={x_dia:.4f} for zone '{zone_name}': "
    f"BRepAlgoAPI_Section returned no edges"
)

# WRONG: Catch and degrade
try:
    result = kernel_operation()
except Exception:
    result = fallback_computation()  # NEVER DO THIS
```

## Data Flow

```
UI fields → model_builder → ClosedProfile + StockDef + RoughingParams + ToolDef
    → pipeline.execute()
        → geometry.build_zones() → ZoneSet (Finished Part, Finish Allowance, Material to Rough, True Face)
        → validation.build_polygons() → ShapelyPolygons (cached)
        → planners.plan_face() → FaceZoneResult
        → planners.plan_turning() → TurningStaircaseResult
        → planners.plan_cleanup() → List[ToolMove]
        → validation.verify_all_moves() → PASS or raise
    → PlanResult (immutable)
        → outputs.gcode_writer.write() → G-code text
        → outputs.graph_adapter.convert() → GraphData (plain coordinate arrays + metadata)
            → gui.graph_widget renders via PyQtGraph
        → outputs.sim_adapter.export() → SimMove list
```

## Visualization as Core Architecture

The graph is NOT a bonus feature. It is the machinist's primary interface for confirming program safety. The architecture is designed to feed the graph cleanly:

1. **PlanResult carries everything the graph needs** — no callbacks into the engine
2. **graph_adapter produces plain arrays** — no PyQtGraph imports in engine code
3. **gui/ is the only PyQtGraph consumer** — clean separation of concerns
4. **Same data feeds both graph and G-code** — what you see IS what will cut
5. **Arcs pre-densified once** — reused by graph, Shapely, and export (no redundant computation)

Technology choices:
- **PyQtGraph** — interactive Program Tab and Debug Tab (vector zoom, coordinate readout, real-time playback)
- **Matplotlib** — static PNG export only (Shapely polygon plots for archiving/debugging)
- **ezdxf** — DXF export with true arc entities
