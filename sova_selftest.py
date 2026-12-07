"""Sova self-test: compiles every .py file and runs each module's selftest().
  python sova_selftest.py          -> readable report
  python sova_selftest.py --json   -> last line is a JSON list of problems (used by sova_patch before keeping a patch)
Say "run the self test" to Sova (see sova_hub) to run it by voice.
"""
import importlib
import io
import json
import os
import py_compile
import sys
import contextlib

BASE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, BASE)
SKIP = {"sova_selftest.py", "sova_patch.py"}
MODULES = ["sova_hub", "sova_notes", "sova_reminders", "sova_calendar", "sova_screen", "sova_search",
           "sova_control", "sova_routines", "sova_selfedit", "sova_echo"]


def run():
    problems = []
    for name in sorted(os.listdir(BASE)):
        if name.endswith(".py"):
            try:
                py_compile.compile(os.path.join(BASE, name), doraise=True)
            except py_compile.PyCompileError as e:
                problems.append(f"{name}: syntax error {str(e)[:120]}")
    for m in MODULES:
        if not os.path.isfile(os.path.join(BASE, m + ".py")):
            continue
        try:
            with contextlib.redirect_stdout(io.StringIO()):
                mod = importlib.import_module(m)
                fails = mod.selftest() if hasattr(mod, "selftest") else []
            problems += [f"{m}: {f}" for f in fails]
        except Exception as e:
            problems.append(f"{m}: crashed {type(e).__name__}: {str(e)[:100]}")
    return problems


if __name__ == "__main__":
    p = run()
    if "--json" in sys.argv:
        print(json.dumps(p))
    else:
        print("ALL OK" if not p else "PROBLEMS:\n" + "\n".join(p))
    sys.exit(1 if p and "--json" not in sys.argv else 0)
