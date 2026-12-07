"""Sova routines: your own voice-made shortcuts that run several commands.

"create a routine called study mode: open discord, set a timer for 25 minutes, turn the light blue"
"run study mode"  /  "study mode"  /  "start my study mode routine"
"list my routines"  /  "delete the routine study mode" (asks to confirm)
Every step is a normal Sova command. If a step needs a "confirm" (risky), the routine stops there and asks.
"""
import difflib
import json
import re
import threading
import time

hub = None
_path_override = None
STEP_DELAY = 1.2


def setup(h):
    global hub
    hub = h


def _file():
    return _path_override or hub.data_path("routines.json")


def _load():
    try:
        with open(_file(), "r", encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def _save(d):
    with open(_file(), "w", encoding="utf-8") as f:
        json.dump(d, f, ensure_ascii=False, indent=1)


def _find(name, routines):
    name = name.strip().lower()
    if name in routines:
        return name
    best = difflib.get_close_matches(name, list(routines), n=1, cutoff=0.8)
    return best[0] if best else None


def _split_steps(text):
    parts = re.split(r"\s*(?:,\s*and then|,\s*then|\band then\b|\bthen\b|;|,)\s*", text)
    return [p.strip(" .") for p in parts if p.strip(" .")]


CREATE_RE = re.compile(r"^(?:please\s+)?(?:create|make|save|define|add)\s+(?:a\s+|new\s+|a new\s+)?routine\s+(?:called|named)?\s*([\w' -]+?)\s*(?::|\bthat does\b|\bwhich does\b|\bthat\b|\bto do\b|\bto\b)\s+(.+)$")
LIST_RE = re.compile(r"^(?:list|what are|what|show)\s+(?:me\s+)?(?:my\s+)?routines(?:\s+do i have)?$")
DELETE_RE = re.compile(r"^(?:delete|remove)\s+(?:my\s+|the\s+)?routine\s+(?:called\s+)?(.+)$")
RUN_RE = re.compile(r"^(?:please\s+)?(?:run|start|do|activate|launch|begin|play)?\s*(?:my\s+|the\s+)?(?:routine\s+)?(.+?)(?:\s+routine)?$")


def handle(low, ws=None):
    t = low.strip(" .,!?")
    routines = _load()
    m = CREATE_RE.match(t)
    if m:
        name, steps = m.group(1).strip(), _split_steps(m.group(2))
        if not steps:
            return "What should the routine do?"
        routines[name] = steps
        _save(routines)
        return f"Okay, routine {name} saved with {len(steps)} step{'s' if len(steps) != 1 else ''}."
    if LIST_RE.match(t):
        if not routines:
            return "You have no routines yet."
        return "Your routines: " + ", ".join(routines) + "."
    m = DELETE_RE.match(t)
    if m:
        name = _find(m.group(1), routines)
        if not name:
            return f"I don't have a routine called {m.group(1).strip()}."
        return hub.confirm("routine_delete", {"name": name}, f"I'm about to delete the routine {name}", _do_delete)
    if routines:
        m = RUN_RE.match(t)
        if m:
            name = _find(m.group(1), routines)
            if name and (t == name or re.match(r"^(?:please\s+)?(?:run|start|do|activate|launch|begin)\b", t) or t.endswith("routine")):
                runner = hub.ctx.get("run_text")
                if not runner:
                    return "I can't run routines right now."
                hub.run_in_background(_run, name, list(routines[name]), runner)
                return f"Running {name}, {len(routines[name])} steps."
    return None


def _run(name, steps, runner):
    for i, step in enumerate(steps, 1):
        try:
            reply = runner(step) or ""
        except Exception as e:
            print(f"[routine {name}] step {i} failed: {e}")
            reply = ""
        print(f"[routine {name}] {i}/{len(steps)}: {step} -> {reply}")
        if "Say confirm" in reply:
            hub.say(f"Routine {name} paused: {reply}", "Sova routine")
            return
        time.sleep(STEP_DELAY)
    hub.say(f"Routine {name} is done.", "Sova routine")


def _do_delete(data):
    d = _load()
    d.pop(data["name"], None)
    _save(d)
    return f"Deleted the routine {data['name']}."


def selftest():
    import os
    import tempfile
    global _path_override, hub, STEP_DELAY
    fails = []
    old = (_path_override, hub, STEP_DELAY)
    _path_override = os.path.join(tempfile.mkdtemp(), "ro.json")
    STEP_DELAY = 0
    log, said = [], []

    class FakeHub:
        ctx = {"run_text": lambda s: (log.append(s), "Say confirm, or cancel." if "delete" in s else "ok")[1]}

        @staticmethod
        def confirm(kind, data, prompt, ex):
            return prompt + ". Say confirm, or cancel."

        @staticmethod
        def say(text, title=""):
            said.append(text)

        @staticmethod
        def run_in_background(fn, *a):
            fn(*a)
    hub = FakeHub
    try:
        r = handle("create a routine called study mode: open discord, set a timer for 25 minutes, turn the light blue")
        if r != "Okay, routine study mode saved with 3 steps.":
            fails.append(f"routines create: {r!r}")
        if handle("list my routines") != "Your routines: study mode.":
            fails.append("routines list")
        for q in ("run study mode", "study mode", "start my study mode routine"):
            log.clear(), said.clear()
            r = handle(q)
            if not r or log != ["open discord", "set a timer for 25 minutes", "turn the light blue"] or "done" not in said[-1]:
                fails.append(f"routines run {q!r}: {r!r} {log} {said}")
        handle("create a routine called danger: open discord, delete my files")
        log.clear(), said.clear()
        handle("run danger")
        if log != ["open discord", "delete my files"] or "paused" not in said[-1]:
            fails.append(f"routines pause on confirm: {log} {said}")
        if handle("open discord") is not None or handle("what's the weather") is not None:
            fails.append("routines should not handle ordinary commands")
        if "Say confirm" not in (handle("delete the routine study mode") or ""):
            fails.append("routines delete confirm")
    finally:
        _path_override, hub, STEP_DELAY = old
    return fails
