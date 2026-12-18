# How far each layer goes, and where the ceiling is

Owner, 2026-12-17: *"If we're taking the time to make significant changes I want
to update as much as possible — 2.9.10 has been out long enough now it's worth
rolling into."*

This page records how far each layer actually goes, which of those are the
**maximum available** rather than a compromise, and the one place where the
newest version was measured and deliberately not taken. Every figure here was
checked on 2026-12-17; re-check before the machine session with the commands at
the bottom.

## The layers

| Layer | Lathe today | Target | At the ceiling? |
|---|---|---|---|
| OS | Debian 12.12 bookworm | Debian 13 trixie | **Yes**, for stable |
| Kernel | 6.1.0-30-rt-amd64, held, no metapackage | `linux-image-rt-amd64`, 6.12 series PREEMPT_RT | **Yes**, for trixie stable |
| LinuxCNC | `linuxcnc-uspace` 1:2.9.6 | **1:2.9.10** | **Yes** — see below |
| Interpreter | `/usr/bin/python3` 3.11.2 | 3.13.5 | **Yes**, trixie's |
| PyQt5 / Qt | 5.15.9 / apt | 5.15.11 / Qt 5.15.15, apt | **Yes**, trixie's |
| numpy | 2.4.5 (pip `--user`) | newest ≥ 2.4.5 (pip `--user`) | **Yes** — and see the trap below |
| scipy, matplotlib, shapely, pyqtgraph, ezdxf, pytest, hypothesis | pinned 2026-11-11 | PyPI latest | **Yes**, the loose candidate set already resolves to latest |
| **Geometry kernel** | build123d 0.10.0 / OCCT 7.8 | **build123d 0.11.1 / OCCT 7.9** | **No — deliberately.** 0.14.0 / OCCT 8.0 exists. See below. |
| Fonts | jetbrains-mono 2.242, inter 4.0~beta7 | 2.304, 4.1, apt | **Yes**, trixie's |

## LinuxCNC 2.9.10 is the ceiling, not a half-step

The trixie suite carries **2.9.5 through 2.9.10 and nothing newer**. There is no
`2.10` component for trixie at all — the suite's `Components:` line reads
`base 2.9-uspace`. A `sid` suite exists with only a `base` component, dated
July 2026, which is not an appropriate source for a machine controller.

So 2.9.10 is simultaneously the newest available, the mill's pin, and the
owner's decision. Nothing is left on the table here. What remains is reading the
2.9.7–2.9.10 changes to know what to watch for in phase 7 —
[blockers.md](blockers.md) S2.

## The numpy trap, found by probing rather than reasoning

A bare `numpy>=2` in the candidate set resolved to **trixie's apt
`python3-numpy` 2.2.4**, because that satisfies the requirement and pip then
installs nothing. Two problems at once:

1. The committed lock is `pip freeze --user`, so an apt-supplied numpy is
   **invisible to it and unpinned**.
2. 2.2.4 is a **downgrade** — the lathe runs 2.4.5 today. "Update as much as
   possible" would have quietly gone backwards on the package the geometry and
   validation code leans on hardest.

Fixed with a floor of `numpy>=2.4.5`, which forces numpy into `~/.local` where
the lock records it. This is why the probe now prints where every runtime module
resolves from, apt or pip. On bookworm the question never arose: Debian 12
shipped numpy 1.x, so pip always had to install 2.x.

## The geometry kernel stops at 0.11 / OCCT 7.9 on purpose

This was measured, not assumed. `claude/debian13-latest-stack` is the fix stack
with `build123d>=0.14,<0.15` in place of the 0.11 cap:

| Stack | Suite | Layout | Architecture |
|---|---|---|---|
| build123d **0.11.1** / OCCT 7.9 ([run 50174179287](https://github.com/jacob-cnc/Industry-CAM-Engine/actions/runs/50174179287)) | **1502 passed, 0 failed** | 36 / 0 | 15 |
| build123d **0.14.0** / OCCT 8.0 ([run 50182302665](https://github.com/jacob-cnc/Industry-CAM-Engine/actions/runs/50182302665)) | 989 passed, **513 failed** | 36 / 0 | 15 |

**But 501 of those 513 are a single API rename.** OCP 8.0 dropped the `_s`
suffix from static methods:

~~~
AttributeError: module 'OCP.OCP.TopoDS.TopoDS' has no attribute 'Edge_s'.
                Did you mean: 'Edge'?
~~~

Our code has **20 such call sites in 4 files**, all inside `geometry/`:
`zone_query.py` (11), `face_ops.py` (4), `contour_intersect.py` (4),
`corner_breaks_od.py` (1) — `TopoDS.Edge_s`, `Face_s`, `Vertex_s`, `Wire_s`,
`BRep_Tool.Pnt_s`, `BRepTools.OuterWire_s`. (Grep also matches
`validation/cycle_time.py`; those are our own `est.total_s` attributes, not OCP.)

So the real job is a 20-site rename plus roughly a dozen genuine failures —
tractable, and **not** 513 separate problems. It is still deferred, for three
reasons:

1. Those four files are the motion-critical geometry kernel. The 0.10 → 0.11
   step, which looked equally mechanical, turned out to hide three real defects
   in our own code — two of them degenerate zero-length elements that the old
   version silently tolerated. A rename sweep through the same code deserves the
   same scrutiny, with the corpus byte-comparison as its test.
2. Nothing forces it. 0.11 is what the dependency closure requires to leave
   Python 3.11; 0.14 buys no capability this machine needs today.
3. Folding it into the OS migration puts two unrelated variables on the machine
   at once, which is the specific thing this whole plan exists to avoid.

**Scoped and parked**, 2026-12-17, at the owner's direction: issue
[#66](https://github.com/jacob-cnc/Industry-CAM-Engine/issues/66), labelled
`rainy-day` and `after-migration`, with the full line-by-line scope in
[`docs/prompts/ocp8-static-method-rename.md`](../prompts/ocp8-static-method-rename.md)
on branch `claude/ocp8-rename` (PR #67, document only). Nothing is scheduled; the
scope exists so picking it up later costs nothing but reading.

Two things that scoping turned up, both of which change how it should be done:

- **It is a flag day.** Checked against the lathe's own OCP 7.8.1.1 — the
  unsuffixed names do not exist, so the rename and the dependency bump are one PR
  and the suite cannot be green on both versions at once.
- **The other 12 failures are all GUI tests** whose symptoms read as downstream of
  an engine that threw inside geometry, so the real job may be the rename alone.
  Recorded as a hypothesis; step 2 of the method is to re-run and find out.

## Deliberately not updated

| Not taken | Why |
|---|---|
| LinuxCNC 2.10 | Does not exist for trixie. |
| `sid` LinuxCNC packages | Unstable archive; wrong source for a controller. |
| `trixie-backports` kernel | Stable PREEMPT_RT is the point. Revisit only if 6.12 latency fails phase 7.6. |
| PyQt6 | A GUI port, unrelated to the OS. The GUI, its layout tests and its pixel budgets are all PyQt5. |
| build123d 0.14 / OCCT 8.0 | Measured; see above. |
| QtPyVCP, openSUSE EtherLab | Nothing installed from either on this machine. |
| `mesact` | Dropped by decision (owner, 2026-12-17): a configuration generator, not runtime. `mesaflash` stays. |
| VS Code | Dropped by decision (owner, 2026-12-17). Chrome stays. |
| VTK | Leaves the tree with build123d 0.11's `cadquery-ocp-novtk`. A large, fragile wheel gone. |

## Re-checking the ceilings

~~~sh
# LinuxCNC: which suites, components and versions exist
curl -sS https://www.linuxcnc.org/dists/trixie/Release | grep -iE '^(Suite|Codename|Components|Date):'
curl -sS https://www.linuxcnc.org/dists/trixie/2.9-uspace/binary-amd64/Packages.gz \
  | gunzip -c | awk '/^Package: linuxcnc-uspace$/{p=1} p&&/^Version:/{print $2; p=0}' | sort -V

# PyPI latest for the geometry chain
for p in build123d cadquery-ocp-novtk ocp-gordon ocpsvg shapely numpy; do
  printf '%-20s %s\n' "$p" "$(curl -sS https://pypi.org/pypi/$p/json | \
    /usr/bin/python3 -c 'import sys,json;print(json.load(sys.stdin)["info"]["version"])')"
done
~~~

Note that `ocp_gordon` and `ocpsvg` are build123d's own dependencies and it caps
both, so their PyPI latest is not installable on its own. Two `ResolutionImpossible`
runs proved that before the lesson stuck: let pip resolve the closure, and read
the lock the probe publishes.
