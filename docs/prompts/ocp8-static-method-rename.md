# Parked: build123d 0.14 / OCCT 8.0 and the OCP static-method rename

**Status: PARKED. Rainy-day work. Do not start before the Debian 13 migration has
landed and been machine-verified.**

Nothing depends on this. It is written down now only because the measurement that
produced it was free — it fell out of the migration probe — and re-deriving it
later would cost a day. Pick it up when there is nothing better to do and the
machine is otherwise quiet.

| | |
|---|---|
| Change class | **motion-affecting** — the files are the geometry kernel |
| Blocked by | The Debian 13 migration, end to end, including the Gate |
| Forced by | **Nothing.** See "Why this is optional" |
| Measured | 2026-12-17, CI runs 50182302665 and 50184193012 |
| Branch | `claude/ocp8-rename` (this document only; no code) |
| Issue | [#66](https://github.com/jacob-cnc/Industry-CAM-Engine/issues/66), labelled `rainy-day` + `after-migration` |

## Why this is optional

The migration had to move build123d 0.10 → 0.11 because the dependency closure
left no choice: `cadquery-ocp` 7.8 hard-pins `vtk==9.3.1`, vtk has no cp313
wheel, so OCP 7.8 cannot install on Python 3.13; the first OCP that can is
7.9.3.x, and build123d 0.10.0 caps OCP below 7.9.

Nothing forces the next step. build123d **0.14.0** and `cadquery-ocp-novtk`
**8.0.1.1.0** (OCCT 8.0) exist, and the migration deliberately stops at 0.11.1 /
OCCT 7.9. 0.14 buys no capability this machine needs. The only argument for it is
staying current. That is a real argument — it is just not an urgent one, and it
is the whole reason this is a rainy-day item rather than a scheduled one.

## What the measurement found

`claude/debian13-latest-stack` is the four-PR build123d 0.11 fix stack with
`build123d>=0.14,<0.15` swapped in for the 0.11 cap.

| Stack | Suite | Layout | Architecture |
|---|---|---|---|
| 0.11.1 / OCCT 7.9 ([50184193012](https://github.com/jacob-cnc/Industry-CAM-Engine/actions/runs/50184193012)) | **1502 passed, 0 failed** | 36 / 0 | 15 |
| 0.14.0 / OCCT 8.0 ([50182302665](https://github.com/jacob-cnc/Industry-CAM-Engine/actions/runs/50182302665)) | 989 passed, **513 failed** | 36 / 0 | 15 |

**513 looks like a catastrophe and is not.** 501 of them are one API change: OCP
8.0 dropped the `_s` suffix from static method bindings.

~~~
AttributeError: module 'OCP.OCP.TopoDS.TopoDS' has no attribute 'Edge_s'.
                Did you mean: 'Edge'?
~~~

The architecture check stays at 15 and the layout tests stay 36 / 0, which is
what you would expect from a naming break rather than a geometry one.

## The whole job, as far as it is known

### 1. The rename: 20 occurrences, 19 lines, 4 files — all in `geometry/`

| File | Lines |
|---|---|
| `geometry/zone_query.py` | 123, 124, 131, 179, 184, 185, 209, 297, 338, 391, 397 |
| `geometry/contour_intersect.py` | 154, 155, 162, 313 |
| `geometry/face_ops.py` | 43, 71 (**two on this line**), 95 |
| `geometry/corner_breaks_od.py` | 250 |

| Symbol | Count | Becomes |
|---|---|---|
| `TopoDS.Face_s` | 6 | `TopoDS.Face` |
| `BRep_Tool.Pnt_s` | 4 | `BRep_Tool.Pnt` |
| `TopoDS.Edge_s` | 3 | `TopoDS.Edge` |
| `BRepTools.OuterWire_s` | 3 | `BRepTools.OuterWire` |
| `TopoDS.Wire_s` | 2 | `TopoDS.Wire` |
| `TopoDS.Vertex_s` | 2 | `TopoDS.Vertex` |

Find them again with:

~~~sh
grep -rnE '\b(TopoDS|BRep_Tool|BRepTools)\.[A-Za-z_]+_s\b' --include='*.py' .
~~~

Do **not** use a looser pattern. `validation/cycle_time.py` has eleven matches for
`est.total_s`, `est.cutting_s`, `est.rapid_s` and `est.dwell_s` — our own attribute
names, nothing to do with OCP. A blind `sed` over `_s` would corrupt them.

### 2. It is a flag day — the rename cannot land early

Verified on the lathe's own OCP 7.8.1.1: the unsuffixed names **do not exist**.

~~~
TopoDS      Edge: False   Edge_s: True    Face: False   Face_s: True
            Wire: False   Wire_s: True    Vertex: False Vertex_s: True
BRep_Tool   Pnt: False    Pnt_s: True
BRepTools   OuterWire: False   OuterWire_s: True
~~~

So the rename and the dependency bump are **one change in one PR**. It cannot be
merged ahead of the upgrade to warm the path, and the suite cannot be green on
both versions at once.

If splitting it ever becomes worth it, the alternative is a two-line compatibility
helper in `geometry/` that resolves each symbol by `getattr` with a fallback —
which would let the rename land and be tested on 0.11 first. Not recommended
unasked: it adds indirection to the kernel to solve a scheduling problem, and
`geometry/` is the one place in this repository where indirection is expensive.

### 3. The other 12 failures are probably the same cause

Every one is a **GUI** test, and the symptoms read as downstream of an engine that
threw inside geometry rather than as independent defects:

| Test | Symptom |
|---|---|
| `test_corner_break_tool` ×6 | `assert 0 == 1`, `AssertionError: []`, `'NoneType' object has no attribute 'geometry'` |
| `test_cut_sections_ui` ×4 | `'ProgramTab' object has no attribute '_last_cut_rings'`, `assert False`, `assert (None)` |
| `test_uncut_overlay_ui` ×1 | `assert 'note' in 'Ready to generate'` |

Nothing was drawn because nothing was generated. **This is a hypothesis, not a
finding** — it has not been tested, and the way to test it is step 1 of the
method below, not analysis.

## Method, when the rainy day comes

1. Do the rename and bump the lock to 0.14 / OCCT 8.0 in the same commit. Nothing
   else in the same PR.
2. Re-run the probe. **Expect the 12 GUI failures to clear on their own.** If they
   do, the whole job was a rename. If any survive, that is the real work, and it
   starts here with a clean signal.
3. Then, and only then, read what is left one test at a time. The 0.10 → 0.11 step
   looked equally mechanical and hid three genuine defects in our own code — two of
   them degenerate zero-length elements the older version had silently tolerated
   for years. Assume this one hides something too until the corpus says otherwise.
4. The bar is the same one PRs #58, #60, #62 and #63 met:
   - full suite green on the lathe's own runtime;
   - architecture check no worse than its baseline (15);
   - **all 23 corpus programs regenerated byte-identical** against the live tool
     table — `scripts/regression/regen.py`, run as a script, not imported;
   - `rs274` accepts every program.
5. Motion-affecting, so it needs the Gate and the owner at the machine, batched
   with whatever else is waiting.

## What this is not

Not a bug. Not a blocker for the migration, which is green and complete at 0.11.1
/ OCCT 7.9. Not a prerequisite for anything else in the repository. If it is never
done, the lathe keeps running a geometry kernel one minor version behind, and
nothing else follows from that.

Background and the full version picture: `docs/migration/versions.md`.
