"""Sova computer control (Windows): windows, keys, scrolling, screenshots, clipboard, folders, typing.

"show the desktop" / "switch window" / "maximize the window" / "snap the window left" / "close this window" (confirm)
"scroll down" / "press enter" / "take a screenshot" / "what's in my clipboard" / "open my downloads folder"
"type hello world" (confirm: it types into whatever window is active) / "empty the recycle bin" (confirm)
"""
import ctypes
import os
import re
import subprocess
import time

hub = None
_win = os.name == "nt"

VK = {"win": 0x5B, "alt": 0x12, "ctrl": 0x11, "shift": 0x10, "d": 0x44, "tab": 0x09, "up": 0x26, "down": 0x28,
      "left": 0x25, "right": 0x27, "f4": 0x73, "enter": 0x0D, "escape": 0x1B, "space": 0x20, "backspace": 0x08,
      "delete": 0x2E, "home": 0x24, "end": 0x23, "pageup": 0x21, "pagedown": 0x22}
KEY_WORDS = {"enter": "enter", "return": "enter", "escape": "escape", "tab": "tab", "space": "space",
             "backspace": "backspace", "delete": "delete", "home": "home", "end": "end", "up": "up", "down": "down",
             "left": "left", "right": "right", "page up": "pageup", "page down": "pagedown"}
FOLDERS = {"downloads": "shell:Downloads", "documents": "shell:Personal", "desktop": "shell:Desktop",
           "pictures": "shell:My Pictures", "music": "shell:My Music", "videos": "shell:My Video"}


def setup(h):
    global hub
    hub = h


def _hotkey(*names):
    if not _win:
        raise RuntimeError("Windows only")
    user32 = ctypes.windll.user32
    codes = [VK[n] for n in names]
    for c in codes:
        user32.keybd_event(c, 0, 0, 0)
    for c in reversed(codes):
        user32.keybd_event(c, 0, 2, 0)
        time.sleep(0.02)


def _scroll(amount):
    if not _win:
        raise RuntimeError("Windows only")
    ctypes.windll.user32.mouse_event(0x0800, 0, 0, amount, 0)


def _powershell(cmd, timeout=20):
    r = subprocess.run(["powershell", "-NoProfile", "-Command", cmd], capture_output=True, text=True,
                       timeout=timeout, creationflags=0x08000000 if _win else 0)
    return (r.stdout or "").strip()


def _sendkeys_escape(text):
    return "".join("{" + ch + "}" if ch in "+^%~(){}[]" else ch for ch in text)


def _type_text(data):
    literal = _sendkeys_escape(data["text"]).replace("'", "''")      # ' inside a PowerShell single-quoted string
    time.sleep(1.5)
    _powershell("Add-Type -AssemblyName System.Windows.Forms; "
                f"[System.Windows.Forms.SendKeys]::SendWait('{literal}')")
    return "Typed it."


def _close_window(_data):
    time.sleep(1)
    _hotkey("alt", "f4")
    return "Closed the window."


def _empty_bin(_data):
    _powershell("Clear-RecycleBin -Force -ErrorAction SilentlyContinue")
    return "Recycle bin emptied."


def _screenshot():
    folder = hub.data_path("screenshots")
    os.makedirs(folder, exist_ok=True)
    path = os.path.join(folder, time.strftime("screen_%Y%m%d_%H%M%S.png"))
    _powershell("Add-Type -AssemblyName System.Windows.Forms,System.Drawing; "
                "$b=[System.Windows.Forms.SystemInformation]::VirtualScreen; "
                "$bmp=New-Object System.Drawing.Bitmap $b.Width,$b.Height; "
                "$g=[System.Drawing.Graphics]::FromImage($bmp); "
                "$g.CopyFromScreen($b.Location,[System.Drawing.Point]::Empty,$b.Size); "
                f"$bmp.Save('{path}'); $g.Dispose(); $bmp.Dispose()", timeout=30)
    return path


def _do(fn, ok):
    try:
        fn()
        return ok
    except Exception as e:
        print(f"[control] failed: {e}")
        return "I couldn't do that."


def handle(low, ws=None):
    t = low.strip(" .,!?")
    if re.match(r"^(?:show|go to)\s+(?:the\s+|my\s+)?desktop$|^minimi[sz]e\s+(?:all|everything|all\s+(?:the\s+)?windows)$", t):
        return _do(lambda: _hotkey("win", "d"), "Showing the desktop.")
    if re.match(r"^(?:switch|change|next)\s+(?:the\s+)?(?:window|app)s?$|^alt\s*tab$", t):
        return _do(lambda: _hotkey("alt", "tab"), "Switching.")
    if re.match(r"^maximi[sz]e\s+(?:this\s+|the\s+)?window$", t):
        return _do(lambda: _hotkey("win", "up"), "Maximized.")
    if re.match(r"^minimi[sz]e\s+(?:this\s+|the\s+)?window$", t):
        return _do(lambda: (_hotkey("win", "down"), time.sleep(0.2), _hotkey("win", "down")), "Minimized.")
    m = re.match(r"^snap\s+(?:this\s+|the\s+)?window\s+(?:to\s+the\s+)?(left|right)$", t)
    if m:
        return _do(lambda: _hotkey("win", m.group(1)), f"Snapped {m.group(1)}.")
    if re.match(r"^close\s+(?:this\s+|the\s+)?(?:window|app|program)$", t):
        return hub.confirm("close_window", {}, "I'm about to close the active window. Unsaved work could be lost", _close_window)
    m = re.match(r"^scroll\s+(down|up)(?:\s+a\s+(?:lot|bit|little))?$", t)
    if m:
        amount = (-600 if m.group(1) == "down" else 600) * (3 if "a lot" in t else 1)
        return _do(lambda: _scroll(amount), f"Scrolling {m.group(1)}.")
    m = re.match(r"^press\s+(enter|return|escape|tab|space|backspace|delete|home|end|up|down|left|right|page up|page down)(?:\s+key)?$", t)
    if m:
        key = KEY_WORDS[m.group(1)]
        return _do(lambda: _hotkey(key), f"Pressed {m.group(1)}.")
    if re.match(r"^(?:take|grab|capture)\s+(?:a\s+)?screenshot$", t):
        try:
            path = _screenshot()
            return f"Screenshot saved in {os.path.basename(os.path.dirname(path))} folder."
        except Exception as e:
            print(f"[control] screenshot failed: {e}")
            return "I couldn't take the screenshot."
    if re.match(r"^(?:what(?:'s| is)\s+in\s+my\s+clipboard|read\s+(?:my\s+)?clipboard|what\s+did\s+i\s+copy)$", t):
        try:
            text = _powershell("Get-Clipboard -Raw")
        except Exception:
            return "I couldn't read the clipboard."
        if not text:
            return "Your clipboard is empty."
        return "Your clipboard says: " + " ".join(text.split())[:300]
    m = re.match(r"^open\s+(?:my\s+|the\s+)?(downloads|documents|desktop|pictures|music|videos)(?:\s+folder)?$", t)
    if m:
        return _do(lambda: subprocess.Popen(["explorer", FOLDERS[m.group(1)]]), f"Opening {m.group(1)}.")
    m = re.match(r"^type(?:\s+out)?\s+(.+)$", t)
    if m:
        text = m.group(1).strip()
        return hub.confirm("type_text", {"text": text}, f"I'm about to type \"{text[:60]}\" into the active window", _type_text)
    if re.match(r"^empty\s+(?:the\s+|my\s+)?(?:recycle\s+bin|trash)$", t):
        return hub.confirm("empty_bin", {}, "I'm about to empty the recycle bin for good", _empty_bin)
    return None


def selftest():
    global _hotkey, _scroll, hub
    fails = []
    old = (_hotkey, _scroll, hub)
    pressed = []
    _hotkey = lambda *k: pressed.append(k)
    _scroll = lambda a: pressed.append(("scroll", a))

    class FakeHub:
        @staticmethod
        def confirm(kind, data, prompt, ex):
            pressed.append(("confirm", kind))
            return prompt + ". Say confirm, or cancel."
    hub = FakeHub
    try:
        cases = [("show the desktop", ("win", "d")), ("switch window", ("alt", "tab")), ("maximize the window", ("win", "up")),
                 ("snap the window left", ("win", "left")), ("press enter", ("enter",)), ("scroll down", ("scroll", -600)),
                 ("press page down", ("pagedown",)), ("close this window", ("confirm", "close_window")),
                 ("type hello world", ("confirm", "type_text")), ("empty the recycle bin", ("confirm", "empty_bin"))]
        for q, want in cases:
            pressed.clear()
            if not handle(q) or want not in pressed:
                fails.append(f"control {q!r}: {pressed}")
        for q in ["what's the weather", "play some jazz", "typewriter history", "open spotify", "scroll"]:
            if handle(q) is not None:
                fails.append(f"control should NOT handle {q!r}")
        if _sendkeys_escape("a+b(c)") != "a{+}b{(}c{)}":
            fails.append("control sendkeys escape")
    finally:
        _hotkey, _scroll, hub = old
    return fails
