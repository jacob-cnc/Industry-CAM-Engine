"""THROWAWAY DIAGNOSTIC (WP1, PR #73) - not for merge. Always passes.

Codex: Bookworm reports 0.0119 and Trixie 0.0120 for the thread_then_profile
threading_od rapid X1.0500 Z0.0500 -> X0.9200 Z0.0500. Capture full-precision
depth, its geometry inputs and library versions on each platform, so the first
divergence can be found. Writes $REPORTS/depth-probe-<python>.json.
"""
import hashlib
import json
import os
import sys


def _h(s):
    return hashlib.sha256(s.encode()).hexdigest()[:16]


def test_depth_probe():
    import shapely
    import numpy
    import build123d
    import validation.rapid_collision as rc
    from validation.cut_regions import run_rs274
    from tests.integration.test_tool_body_programs import BUILT

    seen, calls = {}, []
    orig_check, orig_depth = rc.check_program_rapids, rc._depth

    def spy(gcode, tools, material, **kw):
        seen.update(gcode=gcode, tools=dict(tools), material=material, kw=kw)
        out = orig_check(gcode, tools, material, **kw)
        seen["reports"] = out
        return out

    def depth_spy(geom):
        d = orig_depth(geom)
        if d > 0.005:
            calls.append({"depth": repr(d), "area": repr(geom.area),
                          "wkt": shapely.to_wkt(geom, rounding_precision=-1),
                          "mic": {str(t): repr(2.0 * max(
                              (shapely.maximum_inscribed_circle(g, t).length
                               for g in getattr(geom, "geoms", [geom]) if g.geom_type == "Polygon"),
                              default=0.0)) for t in (1e-4, 1e-5, 1e-6, 1e-7, 1e-8)}})
        return d

    rc.check_program_rapids, rc._depth = spy, depth_spy
    from tests.integration.test_tool_body_programs import _program, generate_saved
    try:
        r = generate_saved(_program("thread_then_profile"))
    except Exception as exc:  # report, never fail
        r = None
        seen["exc"] = repr(exc)
    finally:
        rc.check_program_rapids, rc._depth = orig_check, orig_depth

    out = {
        "python": sys.version, "shapely": shapely.__version__,
        "geos": shapely.geos_version_string, "numpy": numpy.__version__,
        "build123d": build123d.__version__,
        "errors": list(r.errors) if r is not None else None,
        "exc": seen.get("exc"),
    }
    if "gcode" in seen:
        canon = run_rs274(seen["gcode"], seen["tools"].values())
        out.update(
            gcode_sha=_h(seen["gcode"]), canon_sha=_h(canon),
            material_sha=_h(shapely.to_wkt(seen["material"], rounding_precision=-1)),
            material_area=repr(seen["material"].area),
            gcode=seen["gcode"], canon=canon,
            material_wkt=shapely.to_wkt(seen["material"], rounding_precision=-1),
            reports=[{"from": r_.start, "to": r_.end, "depth": repr(r_.hit_depth),
                      "area": repr(r_.hit_area) if hasattr(r_, "hit_area") else None,
                      "hit_wkt": (shapely.to_wkt(r_.hit_geom, rounding_precision=-1)
                                  if getattr(r_, "hit_geom", None) is not None else None)}
                     for r_ in seen.get("reports", []) if r_.hit_depth > 0.005],
            depth_calls=calls)
    d = os.environ.get("REPORTS", "reports")
    os.makedirs(d, exist_ok=True)
    tag = f"{sys.version_info.major}{sys.version_info.minor}"
    with open(os.path.join(d, f"depth-probe-{tag}.json"), "w") as f:
        json.dump(out, f, indent=1, default=str)
    print("DEPTH-PROBE", json.dumps({k: out.get(k) for k in (
        "shapely", "geos", "gcode_sha", "canon_sha", "material_sha", "errors")}, default=str))
    for c in calls:
        print("DEPTH-PROBE call", c["depth"], c["area"], c["mic"])
