"""Echo guard: Sova must not answer its own voice (the laptop speaker is heard by the Pi microphone).
Every sentence Sova speaks is remembered for ECHO_SECONDS; a transcript that matches one is ignored."""
import difflib
import re
import time

ECHO_SECONDS = 25
_spoken = []          # [(expires, [words])]


def _words(t):
    return re.findall(r"[a-z0-9']+", t.lower())


def remember(text, now=None):
    now = now or time.time()
    w = _words(text)
    if w:
        _spoken[:] = [(e, x) for e, x in _spoken if e > now] + [(now + ECHO_SECONDS + 0.4 * len(w), w)]


def is_echo(heard, now=None):
    now = now or time.time()
    h = _words(heard)
    if len(h) < 2:
        return False
    for exp, w in _spoken:
        if exp < now:
            continue
        if difflib.SequenceMatcher(None, h, w).ratio() >= 0.6:
            return True
        if len(h) >= 3 and set(h) <= set(w):
            return True
    return False


def selftest():
    fails = []
    _spoken.clear()
    remember("Your one minute timer is done.", now=1000)
    if not is_echo("Your one minute timer is done.", now=1008):
        fails.append("echo exact")
    if not is_echo("one minute timer is done", now=1008):
        fails.append("echo partial")
    if is_echo("Your one minute timer is done.", now=1100):
        fails.append("echo should expire")
    if is_echo("remind me tomorrow at 5 to study", now=1008) or is_echo("timer", now=1008) or is_echo("set a timer for five minutes", now=1008):
        fails.append("echo false positive")
    _spoken.clear()
    return fails
