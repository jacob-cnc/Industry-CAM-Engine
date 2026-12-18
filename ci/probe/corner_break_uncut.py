"""PROBE (throwaway branch only): where does Trixie's Corner Break Test uncut
outline first differ from Bookworm's? Prints library versions, the raw uncut
outlines handed to compute_sections, the tool_reach regions, and the tool
outline, all with repr() precision, so the two platform logs can be diffed."""
import json, os, sys
sys.path.insert(0, os.getcwd())
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
import shapely, OCP, build123d, numpy
print("VERSIONS", json.dumps({"shapely": shapely.__version__, "geos": shapely.geos_version_string,
      "build123d": build123d.__version__, "numpy": numpy.__version__,
      "OCP": getattr(OCP, "__version__", "?"), "python": sys.version.split()[0]}))
import importlib.util
spec = importlib.util.spec_from_file_location("regen", "scripts/regression/regen.py")
regen = importlib.util.module_from_spec(spec); spec.loader.exec_module(regen)
from PyQt5.QtWidgets import QApplication
app = QApplication.instance() or QApplication([])
regen._record_dialogs()
import geometry.tool_reach as tr
real = tr.__dict__.get("apply_tool_reach") or None
calls = []
for name in [n for n in dir(tr) if not n.startswith("_")]:
    f = getattr(tr, name)
    if callable(f) and getattr(f, "__module__", "") == tr.__name__:
        def wrap(f=f, name=name):
            def w(*a, **k):
                r = f(*a, **k)
                calls.append((name, a, k, r))
                return r
            return w
        setattr(tr, name, wrap())
from gui.program_tab import ProgramTab, ProgramState
tab = ProgramTab()
tab.set_tool_resolver(regen._tool_resolver("tool.tbl"))
tab._load_program_data(json.load(open("reference/CAD Reference/Engine Output/Conv Tests/Corner Break Test.json")))
tab.set_state(ProgramState.READY)
tab._on_generate_clicked()
for i, (g, plan, outlines) in enumerate(tab._section_inputs):
    for j, o in enumerate(outlines):
        print(f"UNCUT block{i} outline{j} n={len(o)}")
        for p in o:
            print("  UPT", repr(p[0]), repr(p[1]))
for name, a, k, r in calls:
    print("CALL", name, "args-types", [type(x).__name__ for x in a])
    if isinstance(r, tuple) and len(r) == 2 and isinstance(r[1], list):
        prof, regions = r
        for reg in regions:
            print("  REGION P", repr(reg[8]) if len(reg) > 8 else reg)
            print("  REGION Q", repr(reg[9]) if len(reg) > 9 else "")
            print("  REGION depth", repr(reg[4]))
            for p in reg[-1]:
                print("    RPT", repr(p[0]), repr(p[1]))
