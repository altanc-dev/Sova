"""Pi watchdog: if the microphone stream stops delivering audio for WATCHDOG_SECONDS, exit so systemd restarts Sova.
Use: in sowa_pi.py add the line  `import sova_pi_watchdog`  right after `import pyaudio`.
Works by timestamping every pyaudio Stream.read(); a background thread checks the age.
"""
import os
import threading
import time

WATCHDOG_SECONDS = 120
_last = {"t": time.time(), "reads": 0}


def _install():
    import pyaudio
    orig = pyaudio.Stream.read

    def read(self, *a, **k):
        data = orig(self, *a, **k)
        _last["t"] = time.time()
        _last["reads"] += 1
        return data
    pyaudio.Stream.read = read


def _loop():
    while True:
        time.sleep(10)
        age = time.time() - _last["t"]
        if _last["reads"] > 0 and age > WATCHDOG_SECONDS:
            print(f"[watchdog] no microphone data for {age:.0f}s, restarting")
            os._exit(3)                       # systemd (Restart=always) brings it back
        if _last["reads"] == 0 and age > WATCHDOG_SECONDS * 3:
            print("[watchdog] microphone never started, restarting")
            os._exit(3)


try:
    _install()
    threading.Thread(target=_loop, daemon=True).start()
except Exception as e:
    print(f"[watchdog] not active: {e}")
