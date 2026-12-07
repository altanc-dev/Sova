"""Sova notes and lists (stored in B:\\sova\\data\\notes.json).

"add milk to my shopping list" / "add call Marco to my to-do list" / "what's on my list" / "remove milk from my list"
"clear my shopping list" (asks to confirm) / "take a note: ..." / "read my notes" / "search my notes for jazz"
"""
import json
import re
import time

hub = None
DATA_FILE_NAME = "notes.json"
_data_path = None                       # tests can override


def setup(h):
    global hub
    hub = h


def _path():
    return _data_path or hub.data_path(DATA_FILE_NAME)


def _load():
    try:
        with open(_path(), "r", encoding="utf-8") as f:
            d = json.load(f)
    except (OSError, ValueError):
        d = {}
    d.setdefault("lists", {})
    d.setdefault("notes", [])
    return d


def _save(d):
    with open(_path(), "w", encoding="utf-8") as f:
        json.dump(d, f, ensure_ascii=False, indent=1)


def _list_name(raw):
    raw = (raw or "").strip().lower().replace("-", "")
    if raw in ("", "my", "the", "todo", "to", "do", "task", "tasks", "things"):
        return "todo"
    if raw in ("grocery", "groceries", "shopping", "supermarket"):
        return "shopping"
    return raw


ADD_RE = re.compile(r"^(?:please\s+)?(?:add|put)\s+(.+?)\s+(?:to|on|in|into)\s+(?:my\s+|the\s+)?(?:([\w-]+)\s+)?(?:list|to-?do)(?:\s+list)?$")
SHOW_RE = re.compile(r"^(?:what(?:'s| is)? on|read|show|tell me)\s+(?:me\s+)?(?:my\s+|the\s+)?(?:([\w-]+)\s+)?(?:list|to-?do(?:\s+list)?)$")
SHOW2_RE = re.compile(r"^what(?:'s| is| are)\s+(?:on\s+)?(?:my\s+)?(?:to-?do|todo)(?:\s+list)?$")
REMOVE_RE = re.compile(r"^(?:please\s+)?(?:remove|delete|take|cross off|cross out|check off)\s+(.+?)(?:\s+(?:from|off)\s+(?:my\s+|the\s+)?(?:([\w-]+)\s+)?(?:list|to-?do(?:\s+list)?))?$")
CLEAR_RE = re.compile(r"^(?:please\s+)?(?:clear|empty|delete)\s+(?:my\s+|the\s+)?(?:([\w-]+)\s+)?(?:list|to-?do(?:\s+list)?)$")
NOTE_RE = re.compile(r"^(?:please\s+)?(?:take a note|make a note|note down|write down|jot down|new note)\b[,:]?\s*(?:that\s+)?(.*)$")
NOTES_SHOW_RE = re.compile(r"^(?:what are|read|show|list)\s+(?:me\s+)?(?:my\s+)?notes$")
NOTES_SEARCH_RE = re.compile(r"^(?:search|find|look)\s+(?:in\s+|through\s+)?(?:for\s+)?(?:my\s+)?notes?\s+(?:for\s+|about\s+)?(.+)$|^(?:search|find)\s+(.+?)\s+in\s+my\s+notes$")
NOTES_CLEAR_RE = re.compile(r"^(?:delete|clear)\s+(?:all\s+)?(?:my\s+)?notes$")


def _say_items(name, items):
    if not items:
        return f"Your {name} list is empty."
    return f"Your {name} list has {len(items)} item{'s' if len(items) != 1 else ''}: " + ", ".join(items) + "."


def handle(low, ws=None):
    t = low.strip(" .,!?")

    if NOTES_CLEAR_RE.match(t):
        d = _load()
        if not d["notes"]:
            return "You have no notes."
        return hub.confirm("notes_clear", {}, f"I'm about to delete all {len(d['notes'])} notes", _do_clear_notes)

    m = NOTE_RE.match(t)
    if m and m.group(1).strip():
        d = _load()
        d["notes"].append({"t": int(time.time()), "text": m.group(1).strip()})
        _save(d)
        return "Noted."

    if NOTES_SHOW_RE.match(t):
        d = _load()
        if not d["notes"]:
            return "You have no notes yet."
        last = d["notes"][-5:]
        return f"You have {len(d['notes'])} notes. The latest: " + " Next: ".join(n["text"] for n in reversed(last))

    m = NOTES_SEARCH_RE.match(t)
    if m:
        q = (m.group(1) or m.group(2) or "").strip().lower()
        words = [w for w in re.findall(r"[a-z0-9']+", q) if len(w) > 2]
        found = [n["text"] for n in _load()["notes"] if words and all(w in n["text"].lower() for w in words)]
        if not found:
            return f"I found no notes about {q}."
        return f"I found {len(found)}: " + " Next: ".join(found[:3])

    m = CLEAR_RE.match(t)
    if m:
        name = _list_name(m.group(1))
        d = _load()
        if not d["lists"].get(name):
            return f"Your {name} list is already empty."
        return hub.confirm("list_clear", {"name": name}, f"I'm about to clear your {name} list", _do_clear_list)

    m = ADD_RE.match(t)
    if m:
        item = m.group(1).strip()
        name = _list_name(m.group(2))
        d = _load()
        items = d["lists"].setdefault(name, [])
        if item.lower() in [i.lower() for i in items]:
            return f"{item} is already on your {name} list."
        items.append(item)
        _save(d)
        return f"Added {item} to your {name} list."

    m = SHOW_RE.match(t) or SHOW2_RE.match(t)
    if m:
        name = _list_name(m.group(1) if m.groups() else None)
        return _say_items(name, _load()["lists"].get(name, []))

    m = REMOVE_RE.match(t)
    if m and (" list" in t or " to-do" in t or " todo" in t):
        item = m.group(1).strip().lower()
        name = _list_name(m.group(2))
        d = _load()
        items = d["lists"].get(name, [])
        hit = [i for i in items if item in i.lower() or i.lower() in item]
        if not hit:
            return f"I couldn't find {item} on your {name} list."
        d["lists"][name] = [i for i in items if i not in hit]
        _save(d)
        return f"Removed {hit[0]} from your {name} list."
    return None


def _do_clear_list(data):
    d = _load()
    d["lists"][data["name"]] = []
    _save(d)
    return f"Cleared your {data['name']} list."


def _do_clear_notes(_data):
    d = _load()
    d["notes"] = []
    _save(d)
    return "All notes deleted."


def selftest():
    import os
    import tempfile
    global _data_path, hub
    fails = []
    tmp = os.path.join(tempfile.mkdtemp(), "n.json")
    old_path, old_hub = _data_path, hub
    _data_path = tmp

    class FakeHub:
        @staticmethod
        def confirm(kind, data, prompt, ex):
            FakeHub.last = (kind, data, ex)
            return prompt + ". Say confirm, or cancel."
    hub = FakeHub
    try:
        cases = [
            ("add milk to my shopping list", "Added milk to your shopping list."),
            ("add call marco to my to-do list", "Added call marco to your todo list."),
            ("add eggs to my list", "Added eggs to your todo list."),
            ("add milk to my grocery list", "milk is already on your shopping list."),
            ("what's on my shopping list", "Your shopping list has 1 item: milk."),
            ("what's on my list", "Your todo list has 2 items: call marco, eggs."),
            ("remove eggs from my list", "Removed eggs from your todo list."),
            ("take a note: the gig is on friday", "Noted."),
            ("search my notes for gig", "I found 1: the gig is on friday"),
            ("add a drummer to the band", None),          # not a list command
        ]
        for q, want in cases:
            got = handle(q)
            if got != want:
                fails.append(f"notes: {q!r} -> {got!r} (wanted {want!r})")
        if "Say confirm" not in (handle("clear my shopping list") or ""):
            fails.append("notes: clear should ask to confirm")
    finally:
        _data_path, hub = old_path, old_hub
    return fails
