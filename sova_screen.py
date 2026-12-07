"""Sova screen: "what's on my screen", "what am I looking at", "read my screen".
Takes a screenshot and asks a small local vision model through Ollama. One-time:  ollama pull moondream
(about 1.7 GB; it runs on the CPU so Whisper keeps the GPU). The answer arrives a bit later: Sova tells you
when it is done. Small vision models are not good at reading lots of small text, expect general descriptions.
"""
import os
import re
import subprocess
import threading
import time

hub = None
SCREEN_MODEL = "moondream"
SCREEN_DIR_NAME = "screens"
MAX_SIDE = 1024
SPOKEN_MAX = 320
job = {"running": False}
lock = threading.Lock()

TRIGGER_RE = re.compile(r"^(?:what(?:'s| is)(?: currently)?\s+(?:on|in)\s+(?:my|the)\s+screen|what (?:do you see|can you see)(?: on (?:my|the) screen)?|"
                        r"what am i (?:looking at|doing)|(?:describe|read|look at|check)\s+(?:my|the)\s+screen|"
                        r"tell me what(?:'s| is) on (?:my|the) screen)$")


def setup(h):
    global hub
    hub = h


def take_screenshot(path):
    """Saves the whole desktop as a PNG; returns the path."""
    ps = ("Add-Type -AssemblyName System.Windows.Forms,System.Drawing; "
          "$b=[System.Windows.Forms.SystemInformation]::VirtualScreen; "
          "$bmp=New-Object System.Drawing.Bitmap $b.Width,$b.Height; "
          "$g=[System.Drawing.Graphics]::FromImage($bmp); $g.CopyFromScreen($b.Location,[System.Drawing.Point]::Empty,$b.Size); "
          f"$bmp.Save('{path}'); $g.Dispose(); $bmp.Dispose()")
    subprocess.run(["powershell", "-NoProfile", "-Command", ps], check=True, timeout=30, creationflags=0x08000000)
    try:
        from PIL import Image
        im = Image.open(path)
        im.thumbnail((MAX_SIDE, MAX_SIDE))
        im.save(path)
    except Exception:
        pass                                   # without Pillow the full image is sent, just slower
    return path


def _shorten(t):
    t = " ".join(t.split())
    if len(t) <= SPOKEN_MAX:
        return t
    cut = t[:SPOKEN_MAX]
    end = max(cut.rfind(". "), cut.rfind("! "), cut.rfind("? "))
    return cut[:end + 1] if end > 60 else cut.rstrip()


def _worker(question):
    t0 = time.time()
    try:
        path = take_screenshot(os.path.join(hub.DATA_DIR, "screen_now.png"))
        import ollama
        r = ollama.chat(model=SCREEN_MODEL,
                        messages=[{"role": "user", "content": question, "images": [path]}],
                        options={"num_gpu": 0, "num_predict": 120, "temperature": 0.2}, keep_alive="1m")
        answer = _shorten(r["message"]["content"])
    except Exception as e:
        print(f"[screen failed]: {e}")
        answer = f"I couldn't look at the screen. Is the vision model installed? Run: ollama pull {SCREEN_MODEL}"
    finally:
        with lock:
            job["running"] = False
    print(f"[SCREEN ({time.time() - t0:.0f}s)] {answer}")
    hub.say(answer, "Sova screen")


def handle(low, ws=None):
    t = low.strip(" .,!?")
    if not TRIGGER_RE.match(t):
        return None
    with lock:
        if job["running"]:
            return "I'm still looking at the screen."
        job["running"] = True
    q = "Describe what is on this computer screen in two short sentences."
    hub.run_in_background(_worker, q)
    return "Okay, looking at your screen."


def selftest():
    fails = []
    for q in ["what's on my screen", "what am i looking at", "describe my screen", "what do you see on my screen"]:
        if not TRIGGER_RE.match(q):
            fails.append(f"screen should trigger: {q}")
    for q in ["what's on my list", "what is the weather", "what's up", "what is this song"]:
        if TRIGGER_RE.match(q):
            fails.append(f"screen should NOT trigger: {q}")
    return fails
