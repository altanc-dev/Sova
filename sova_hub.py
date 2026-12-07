"""Sova hub: one entry point for all the newer tools (notes, reminders, calendar, web, screen, control, routines,
self-edit). The listener only talks to this file; each tool is a small module with  handle(low, ws)  and optionally
setup(hub)  and  selftest().  A tool that crashes can never take the others (or the listener) down.

Risky actions use hub.confirm(...): the user has to say "confirm" first (same flow as the rest of Sova).
"""
import importlib
import os
import re
import subprocess
import threading
import time
import traceback

BASE = os.path.dirname(os.path.abspath(__file__))
DATA_DIR = os.path.join(BASE, "data")
MODULE_ORDER = ["sova_control", "sova_notes", "sova_reminders", "sova_calendar", "sova_screen", "sova_search",
                "sova_routines", "sova_selfedit"]

ctx = {"set_pending": None, "notify": None, "run_text": None, "model": "qwen2.5:1.5b"}
modules = []
executors = {}


def init(set_pending=None, notify=None, run_text=None, model=None):
    ctx.update(set_pending=set_pending, notify=notify, run_text=run_text)
    if model:
        ctx["model"] = model
    os.makedirs(DATA_DIR, exist_ok=True)
    modules.clear()
    for name in MODULE_ORDER:
        try:
            mod = importlib.import_module(name)
            if hasattr(mod, "setup"):
                mod.setup(__import__(__name__))
            modules.append(mod)
        except Exception as e:                       # one broken module must not stop the others
            print(f"[hub] could not load {name}: {e}")
    print(f"[hub] tools loaded: {', '.join(m.__name__.replace('sova_', '') for m in modules)}")


def handle(low, ws, words=None):
    if re.match(r"^(?:run|do)\s+(?:the\s+|a\s+)?self[- ]?test$|^(?:test|check)\s+yourself$", low.strip(" .,!?")):
        run_in_background(_selftest_job)
        return "Running my self test."
    for mod in modules:
        try:
            reply = mod.handle(low, ws)
        except Exception:
            print(f"[hub] {mod.__name__} crashed:\n{traceback.format_exc()}")
            continue
        if reply:
            return reply
    return None


# ---------------------------------------------------------------- helpers for the tools
def confirm(kind, data, prompt, executor):
    """Ask the user to say 'confirm' before something risky. executor(data) -> spoken reply runs after 'confirm'."""
    executors[kind] = executor
    if ctx["set_pending"]:
        ctx["set_pending"](kind, data)
    return f"{prompt.rstrip('. ')}. Say confirm, or cancel."


def execute_pending(kind, data):
    ex = executors.get(kind)
    if not ex:
        return None
    try:
        return ex(data) or "Done."
    except Exception as e:
        print(f"[hub] {kind} failed: {e}")
        return "Something went wrong while doing that."


def toast(title, text):
    """Windows notification balloon (works even when nobody is listening)."""
    if os.name != "nt":
        return
    ps = ("Add-Type -AssemblyName System.Windows.Forms; $n = New-Object System.Windows.Forms.NotifyIcon; "
          "$n.Icon = [System.Drawing.SystemIcons]::Information; $n.Visible = $true; "
          f"$n.ShowBalloonTip(10000, '{title}', '{text.replace(chr(39), chr(34))[:200]}', 'Info'); Start-Sleep 11; $n.Dispose()")
    try:
        subprocess.Popen(["powershell", "-NoProfile", "-Command", ps], creationflags=0x08000000)
    except Exception:
        pass


def say(text, title="Sova"):
    """Tell the user something on their own (reminders, finished jobs): console + notification + voice if enabled."""
    print(f"\n[{title}] {text}\n")
    toast(title, text)
    if ctx.get("notify"):
        try:
            ctx["notify"](text)
        except Exception:
            pass


def _selftest_job():
    try:
        import sova_selftest
        problems = sova_selftest.run()
        say("Self test passed, everything works." if not problems else
            f"Self test found {len(problems)} problem{'s' if len(problems) != 1 else ''}: " + problems[0][:150], "Sova self test")
        for p in problems:
            print("[selftest]", p)
    except Exception as e:
        say(f"The self test could not run: {e}", "Sova self test")


def run_in_background(fn, *args):
    t = threading.Thread(target=fn, args=args, daemon=True)
    t.start()
    return t


def data_path(name):
    os.makedirs(DATA_DIR, exist_ok=True)
    return os.path.join(DATA_DIR, name)


def selftest():
    fails = []
    n_before = len(executors)
    ctx["set_pending"] = lambda k, d: None
    r = confirm("test_kind", {"x": 1}, "I'm about to test", lambda d: f"ok {d['x']}")
    if "Say confirm" not in r:
        fails.append("hub.confirm prompt")
    if execute_pending("test_kind", {"x": 1}) != "ok 1":
        fails.append("hub.execute_pending")
    if execute_pending("unknown_kind", {}) is not None:
        fails.append("unknown kind should return None")
    executors.pop("test_kind", None)
    return fails
