import os

# --- CUDA DLLs for GPU Whisper (installed on drive B with pip --target) ---
for _sub in (r"nvidia\cublas\bin", r"nvidia\cudnn\bin"):
    _p = os.path.join(r"B:\cuda_libs", _sub)
    if os.path.isdir(_p):
        os.add_dll_directory(_p)
        os.environ["PATH"] = _p + os.pathsep + os.environ.get("PATH", "")

import sys
import re
import json
import time
import wave
import ctypes
import difflib
import hmac
import datetime
import threading
import subprocess
import webbrowser
import urllib.parse
from collections import deque

import numpy as np
import requests
from flask import Flask, request, jsonify, send_file, Response
from faster_whisper import WhisperModel
import ollama
import sova_code
sova_code.notify = lambda t: speak_on_laptop(t) if SPEAK_ON_LAPTOP else None
import sova_web
import sova_patch

try:
    from gtts import gTTS
except ImportError:
    gTTS = None

try:
    import winsound
except ImportError:
    winsound = None

# =====================================================================
# SETTINGS
# =====================================================================
USE_GPU = True
WHISPER_MODEL_SIZE = r"B:\whisper_models\medium.en"
OLLAMA_MODEL = "qwen2.5:1.5b"
sova_web.MODEL = OLLAMA_MODEL
import sova_memory
sova_memory.install(ollama, OLLAMA_MODEL)
import sova_hub
sova_hub.init(set_pending=lambda k, d: set_pending(k, d),
              notify=lambda t: sova_code.notify(t) if sova_code.notify else None,
              run_text=lambda t: handle_text(t, True)[0], model=OLLAMA_MODEL)

INPUT_WAV = "temp_command.wav"
OUTPUT_WAV = "temp_reply.wav"
OUTPUT_MP3 = "temp_reply.mp3"
LOG_FILE = "sova_actions.log"

# Keep True until the new speaker arrives (then set to False)
MUTE_MODE = True

# Play Sova's voice on the LAPTOP speakers (needs Piper, see PIPER_MODEL). Great for testing the voice.
SPEAK_ON_LAPTOP = True

# Piper voice (local text-to-speech). Download the .onnx and .onnx.json files into this folder.
PIPER_MODEL = r"B:\piper_voices\en_US-ryan-medium.onnx"

# Weather location (Turin). Change if you want another city.
LAT, LON, CITY = 45.07, 7.69, "Turin"

# How long (seconds) Sova waits for "confirm" after asking.
CONFIRM_TIMEOUT = 45

# =====================================================================
# APPS AND SITES
# "open": things to try in order. A path, a command, "something:" (URI) or "url:https://...".
# "exe":  process name used for "close <app>" (None = cannot be closed by voice).
# =====================================================================
APPS = {
    "spotify": {"open": ["spotify:"], "exe": "Spotify.exe"},
    "opera": {"open": [r"%LOCALAPPDATA%\Programs\Opera\opera.exe",
                       r"%LOCALAPPDATA%\Programs\Opera GX\opera.exe", "opera"], "exe": "opera.exe"},
    "chrome": {"open": ["chrome"], "exe": "chrome.exe"},
    "edge": {"open": ["msedge"], "exe": "msedge.exe"},
    "firefox": {"open": ["firefox"], "exe": "firefox.exe"},
    "browser": {"open": ["url:https://www.google.com"], "exe": None},
    "discord": {"open": ["discord:"], "exe": "Discord.exe"},
    "steam": {"open": ["steam:"], "exe": "steam.exe"},
    "whatsapp": {"open": ["whatsapp:"], "exe": "WhatsApp.exe"},
    "code": {"open": ["code"], "exe": "Code.exe"},
    "notepad": {"open": ["notepad"], "exe": "notepad.exe"},
    "calculator": {"open": ["calc"], "exe": "CalculatorApp.exe"},
    "paint": {"open": ["mspaint"], "exe": "mspaint.exe"},
    "terminal": {"open": ["wt"], "exe": "WindowsTerminal.exe"},
    "powershell": {"open": ["powershell"], "exe": None},
    "task manager": {"open": ["taskmgr"], "exe": "Taskmgr.exe"},
    "settings": {"open": ["ms-settings:"], "exe": None},
    "explorer": {"open": ["explorer"], "exe": None},
    "word": {"open": ["winword"], "exe": "WINWORD.EXE"},
    "excel": {"open": ["excel"], "exe": "EXCEL.EXE"},
}

# What you say -> name in APPS above
APP_ALIASES = {
    "vs code": "code", "vscode": "code", "visual studio code": "code", "visual studio": "code",
    "files": "explorer", "file explorer": "explorer", "my computer": "explorer",
    "calc": "calculator", "operah": "opera", "opera browser": "opera", "opera gx": "opera",
    "google chrome": "chrome", "microsoft edge": "edge", "command prompt": "terminal",
    "windows terminal": "terminal", "taskmanager": "task manager", "whats app": "whatsapp",
}

SITES = {
    "youtube": "https://www.youtube.com",
    "gmail": "https://mail.google.com",
    "google": "https://www.google.com",
    "github": "https://github.com",
    "maps": "https://maps.google.com",
    "google maps": "https://maps.google.com",
    "translate": "https://translate.google.com",
    "calendar": "https://calendar.google.com",
    "drive": "https://drive.google.com",
    "linkedin": "https://www.linkedin.com",
    "instagram": "https://www.instagram.com",
    "claude": "https://claude.ai",
}

# =====================================================================
# WORDS
# =====================================================================
app = Flask(__name__)

REQUIRE_TOKEN = True
SOVA_TOKEN = ""
try:
    with open(r"C:\sova_private\sova_token.txt") as f:
        SOVA_TOKEN = f.read().strip()
except Exception:
    print("[Token file missing: C:\\sova_private\\sova_token.txt]")

WAKE_WORDS = (
    "sova", "sowa", "so go", "so va", "so ya", "so wa",
    "sofa", "soda", "soba", "sober", "sava", "sawa", "sovah", "so,",
)
# Only these are stripped from the start of a sentence before understanding it
STRIP_WAKE = ("sova", "sowa", "so va", "so go", "so ya", "so wa", "sofa", "sovah", "sava", "sawa")

COLOR_ALIASES = {
    "white": ("white", "weight", "wight", "wite", "why"),
    "red": ("red", "read"),
    "blue": ("blue", "blew"),
    "green": ("green",),
    "yellow": ("yellow",),
    "purple": ("purple", "violet"),
}

WEATHER_CODES = {
    0: "clear sky", 1: "mostly clear", 2: "partly cloudy", 3: "overcast",
    45: "foggy", 48: "foggy", 51: "light drizzle", 53: "drizzle", 55: "heavy drizzle",
    61: "light rain", 63: "rain", 65: "heavy rain", 71: "light snow", 73: "snow",
    75: "heavy snow", 80: "rain showers", 81: "rain showers", 82: "heavy showers",
    95: "thunderstorm", 96: "thunderstorm with hail", 99: "thunderstorm with hail",
}

NUM_WORDS = {
    "zero": 0, "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7,
    "eight": 8, "nine": 9, "ten": 10, "eleven": 11, "twelve": 12, "thirteen": 13,
    "fourteen": 14, "fifteen": 15, "sixteen": 16, "seventeen": 17, "eighteen": 18,
    "nineteen": 19, "twenty": 20, "thirty": 30, "forty": 40, "fifty": 50, "sixty": 60,
    "seventy": 70, "eighty": 80, "ninety": 90, "hundred": 100,
}
TENS = {20, 30, 40, 50, 60, 70, 80, 90}
TIME_UNITS = {"second": 1, "seconds": 1, "sec": 1, "secs": 1, "minute": 60, "minutes": 60,
              "min": 60, "mins": 60, "hour": 3600, "hours": 3600}

# Hints that help Whisper hear YOUR words correctly. Keep it short (limit ~220 tokens).
WHISPER_HINT = ("Sova. Hey Sova, turn on the light. Open Spotify, Opera, Chrome, Discord, Steam, Notepad, "
                "VS Code, YouTube. Volume up, volume down, mute, pause, next song. Set a timer. "
                "What's the weather today? What should I wear today? What's the date today? Confirm. Cancel. How are you today?")

WHISPER_HINT += " " + sova_web.vocab_hint() + " " + sova_memory.hint()   # names from sova_vocab.txt help Whisper hear them

PERSONA = ("You are Sova, a warm, witty, friendly voice assistant built by Altan "
           "(a computer engineering student and drummer). Do not address him by name or with words like 'man', 'sir' or 'master'; just talk naturally.. "
           "If you don't know something, say so honestly instead of guessing.")

SYSTEM_PROMPT = PERSONA + "\nReply in plain spoken English, ONE or TWO short sentences, no lists, no markdown, no emojis."

ROUTER_PROMPT = PERSONA + """
You also control his Windows PC. The user's sentence comes from speech recognition and may contain mistakes.
Reply with ONE JSON object and nothing else.

Fields:
"intent": one of "chat", "open_app", "close_app", "web_search", "shell", "power"
"reply": only for "chat": your answer in plain spoken English, one or two short sentences, no lists, no emojis.
"target": for open_app / close_app: the program or website name. For web_search: the search query. For power: "shutdown", "restart" or "sleep".
"command": only for "shell": ONE Windows PowerShell command that does what he asked.
"explain": only for "shell": a short English description of what the command does.

Rules:
- Use "chat" for conversation, questions, jokes, opinions and general knowledge. When unsure, use "chat".
- Use "shell" only when he clearly asks you to DO something on the computer that is not opening or closing a program, searching the web, or power. Examples: creating, listing, moving or deleting files, checking disk space, listing running programs.
- Never claim you did something yourself in a "chat" reply.

Examples:
User: how are you today
{"intent":"chat","reply":"Doing great. How about you?"}
User: what do you think about drums
{"intent":"chat","reply":"Drums are the heartbeat of a band, I love them."}
User: open the browser
{"intent":"open_app","target":"browser"}
User: close spotify
{"intent":"close_app","target":"spotify"}
User: google how to tie a tie
{"intent":"web_search","target":"how to tie a tie"}
User: shut down the computer
{"intent":"power","target":"shutdown"}
User: how much free space is on my C drive
{"intent":"shell","command":"Get-PSDrive C | Select-Object Used,Free","explain":"show the free space on the C drive"}
User: create a folder called test on the desktop
{"intent":"shell","command":"New-Item -ItemType Directory -Path \\"$env:USERPROFILE\\\\Desktop\\\\test\\"","explain":"create a folder called test on the desktop"}
"""

# Commands that are NEVER run, even after "confirm".
BLOCKED_PATTERNS = [
    r"\bformat-volume\b", r"\bformat\s+[a-z]:", r"\bdiskpart\b", r"\bbcdedit\b", r"\bcipher\b.*\s/w",
    r"\breg(\.exe)?\s+(delete|add|import)", r"\bremove-itemproperty\b",
    r"(?=.*remove-item)(?=.*-recurse)(?=.*(\b[a-z]:\\?(\s|$|\*|\"|')|\\windows|system32|\\users\\?(\s|$|\*|\"|')))",
    r"\b(rd|rmdir)\s+/s", r"\bdel\s+/[a-z]*[sfq]", r"\bnet\s+(user|localgroup)",
    r"set-executionpolicy", r"invoke-expression", r"\biex\b", r"-enc(odedcommand)?\b",
    r"downloadstring|downloadfile|invoke-webrequest|invoke-restmethod|\biwr\b|\bcurl\b|\bwget\b|start-bitstransfer",
    r"\bshutdown\b|stop-computer|restart-computer",
    r"sova_private|sova_token|sowa_secrets|credentials\.json|token_calendar|\.ssh|\.env\b|id_rsa",
    r"stop-process[^|;]*(winlogon|csrss|lsass|svchost)",
    r"\bvssadmin\b|\bwbadmin\b|\bsc(\.exe)?\s+(delete|stop)\b|set-mppreference|disable-windowsoptionalfeature",
]

history = deque(maxlen=8)   # last 4 exchanges
pending = None
pi_action = "none"          # command sent to the Pi (e.g. "shutdown")
PI_OFF_RE = re.compile(r"\b(?:(?:shut\s*down|shutdown|turn\s*off|power\s*off|switch\s*off)\s+(?:the\s+)?(?:pi|pie|pie\s+zero|raspberry(?:\s+pi)?|sova|yourself)|shut\s+(?:yourself|the\s+pi|the\s+pie|raspberry(?:\s+pi)?)\s+down)\b")
chat_followup = False       # sohbet cevabından sonra bir sonraki cümleni beklesin             # an action waiting for "confirm"
pending_lock = threading.Lock()
whisper_model = None
current_device = "cpu"


# =====================================================================
# HELPERS
# =====================================================================
def now_note():
    return datetime.datetime.now().strftime("\nCurrent date and time: %A, %d %B %Y, %H:%M. Use this when asked about the date or time.")

def log_action(kind, detail):
    try:
        with open(LOG_FILE, "a", encoding="utf-8") as f:
            f.write(f"{datetime.datetime.now().isoformat(timespec='seconds')} | {kind} | {detail}\n")
    except Exception:
        pass


def tokens(text):
    return re.findall(r"[a-z']+|\d+", text.lower())


def find_number(words, allow_special=True):
    """First number in a list of words: digits or number words ('fifty', 'twenty five', 'half')."""
    for w in words:
        if w.isdigit():
            return int(w)
    for i, w in enumerate(words):
        if allow_special:
            if w == "half":
                return 50
            if w in ("max", "maximum", "full"):
                return 100
        if w in NUM_WORDS:
            n = NUM_WORDS[w]
            if n == 1 and i + 1 < len(words) and words[i + 1] == "hundred":
                return 100
            if n in TENS and i + 1 < len(words) and words[i + 1] in NUM_WORDS and 0 < NUM_WORDS[words[i + 1]] < 10:
                n += NUM_WORDS[words[i + 1]]
            return n
    return None


def strip_wake(text):
    names = "|".join(re.escape(w) for w in sorted(STRIP_WAKE, key=len, reverse=True))
    return re.sub(rf"^\W*(?:(?:hey|okay|ok|ciao|chao|chow)\W+)?(?:{names})\b\W*", "", text, flags=re.I).strip()


def has_wake_word(text):
    lowered = text.lower().lstrip(" ,.!?-'\"")
    return lowered.startswith(WAKE_WORDS) or "sova" in lowered or "sowa" in lowered


def say_duration(seconds):
    parts = []
    h, rem = divmod(int(seconds), 3600)
    m, s = divmod(rem, 60)
    if h:
        parts.append(f"{h} hour" + ("s" if h != 1 else ""))
    if m:
        parts.append(f"{m} minute" + ("s" if m != 1 else ""))
    if s:
        parts.append(f"{s} second" + ("s" if s != 1 else ""))
    return " and ".join(parts) if parts else "0 seconds"


# =====================================================================
# SPEECH-TO-TEXT (Whisper)
# =====================================================================
def load_whisper(device):
    model = WhisperModel(WHISPER_MODEL_SIZE, device=device, compute_type="int8")
    print(f"Whisper ready on {device} (int8)")
    return model


def load_wav(path):
    with wave.open(path, "rb") as wf:
        channels = wf.getnchannels()
        raw = wf.readframes(wf.getnframes())
    audio = np.frombuffer(raw, dtype=np.int16).astype(np.float32) / 32768.0
    if channels > 1:
        audio = audio.reshape(-1, channels).mean(axis=1)
    return normalize_audio(audio)


def normalize_audio(audio):
    """Remove DC offset and raise quiet recordings (the Pi microphone is quiet)."""
    if audio.size == 0:
        return audio
    audio = audio - float(audio.mean())
    peak = float(np.max(np.abs(audio)))
    if peak < 1e-4:
        return audio
    gain = min(0.9 / peak, 40.0)
    return (audio * gain).astype(np.float32)


def transcribe(audio):
    global whisper_model, current_device

    def run():
        segments, _ = whisper_model.transcribe(
            audio, language="en", beam_size=5, best_of=1, vad_filter=True,
            condition_on_previous_text=False,
            initial_prompt=WHISPER_HINT,
        )
        segs = list(segments)
        keep = [s for s in segs
                if not (s.no_speech_prob > 0.6 and s.avg_logprob < -0.8)   # probably music/noise, not speech
                and s.compression_ratio < 2.4]                              # repeated garbage
        if len(keep) < len(segs):
            print(f"[whisper filter] dropped {len(segs) - len(keep)} non-speech segment(s)")
        return " ".join(s.text for s in keep).strip()

    try:
        return run()
    except RuntimeError as e:
        if current_device == "cuda":
            print(f"[GPU failed at runtime: {e}] -> switching to CPU")
            whisper_model = load_whisper("cpu")
            current_device = "cpu"
            return run()
        raise


# =====================================================================
# TEXT-TO-SPEECH (Piper if available, else gTTS)
# =====================================================================
_piper_voice = None


def make_speech(reply):
    """Returns (file path, mimetype)."""
    global _piper_voice
    try:
        import sova_echo
        sova_echo.remember(reply)          # so Sova does not answer its own voice
    except Exception:
        pass
    if os.path.exists(PIPER_MODEL):
        try:
            if _piper_voice is None:
                try:
                    from piper_tts import PiperVoice
                except ImportError:
                    from piper import PiperVoice
                _piper_voice = PiperVoice.load(PIPER_MODEL)
            with wave.open(OUTPUT_WAV, "wb") as wf:
                if hasattr(_piper_voice, "synthesize_wav"):
                    _piper_voice.synthesize_wav(reply, wf)
                else:
                    _piper_voice.synthesize(reply, wf)
            return os.path.abspath(OUTPUT_WAV), "audio/wav"
        except Exception as e:
            print(f"[Piper failed: {e}] -> trying gTTS")
    if gTTS is None:
        raise RuntimeError("No text-to-speech engine available")
    gTTS(text=reply, lang="en").save(OUTPUT_MP3)
    return os.path.abspath(OUTPUT_MP3), "audio/mpeg"


def speak_on_laptop(reply):
    try:
        path, mime = make_speech(reply)
        if mime == "audio/wav" and winsound:
            winsound.PlaySound(path, winsound.SND_FILENAME)
        else:
            print("[SPEAK_ON_LAPTOP needs Piper (WAV). Install Piper and the voice file first.]")
    except Exception as e:
        print(f"[Laptop speech failed]: {e}")

def speech_duration(path, mime, reply):
    """How many seconds the spoken reply lasts (exact for WAV, a rough guess for mp3)."""
    if mime == "audio/wav":
        with wave.open(path, "rb") as wf:
            return wf.getnframes() / float(wf.getframerate())
    return 0.5 + 0.4 * len(reply.split())

# =====================================================================
# LIGHTS
# =====================================================================
OFF_WORDS = ("off", "close", "shut", "kill", "dark", "disable")
ON_WORDS = ("on", "open", "enable", "bright")


def rule_based_light(text):
    low = text.lower()
    words = re.findall(r"[a-z]+", low)
    has_target = "light" in low or "lamp" in low
    if has_target:                                   # brightness: "set the light to 40 percent", "dim the light", "full brightness"
        m = re.search(r"(\d{1,3})\s*(?:%|percent|per cent)", low) or re.search(r"(?:brightness|bright|dim)\w*\D{0,12}(\d{1,3})\b", low)
        if m:
            return f"brightness:{max(1, min(100, int(m.group(1))))}"
        if "half" in words and ("bright" in low or "power" in low or "light" in words):
            return "brightness:50"
        if ("full" in words or "maximum" in words or "max" in words) and ("bright" in low or "power" in low):
            return "brightness:100"
        if any(w in words for w in ("dim", "dimmer", "darker", "dimmed")):
            return "brightness:25"
        if any(w in words for w in ("brighter", "brightest")):
            return "brightness:100"
    has_verb = any(w in words for w in ("change", "make", "turn", "set", "switch", "close", "open", "shut"))
    for color, aliases in COLOR_ALIASES.items():
        if any(w in words for w in aliases) and (has_target or has_verb):
            return f"color:{color}"
    if has_target:
        if any(w in words for w in OFF_WORDS):
            return "off"
        if any(w in words for w in ON_WORDS):
            return "on"
    return None


# =====================================================================
# VOLUME AND MEDIA KEYS
# =====================================================================
VK_VOLUME_MUTE, VK_VOLUME_DOWN, VK_VOLUME_UP = 0xAD, 0xAE, 0xAF
VK_MEDIA_NEXT, VK_MEDIA_PREV, VK_MEDIA_PLAY_PAUSE = 0xB0, 0xB1, 0xB3


def press_key(vk, times=1):
    for _ in range(times):
        ctypes.windll.user32.keybd_event(vk, 0, 0, 0)
        ctypes.windll.user32.keybd_event(vk, 0, 2, 0)
        time.sleep(0.01)


def set_volume(percent):
    percent = max(0, min(100, percent))
    press_key(VK_VOLUME_DOWN, 50)          # every key press is 2%
    press_key(VK_VOLUME_UP, percent // 2)


def volume_command(words, ws):
    if not (ws & {"volume", "mute", "unmute"}):
        return None
    if ws & {"mute", "unmute"}:
        press_key(VK_VOLUME_MUTE)
        return "Toggled mute."
    n = find_number(words)
    if ws & {"up", "louder", "increase", "raise"}:
        press_key(VK_VOLUME_UP, max(1, n // 2) if n else 5)
        return "Volume up."
    if ws & {"down", "lower", "decrease", "quieter", "reduce"}:
        press_key(VK_VOLUME_DOWN, max(1, n // 2) if n else 5)
        return "Volume down."
    if n is not None:
        set_volume(n)
        return f"Volume set to {max(0, min(100, n))} percent."
    return None


def media_command(words, ws):
    filler = {"play", "the", "music", "song", "it", "some", "please", "a", "my"}
    if ws & {"pause", "resume"} or (ws & {"stop", "off"} and ws & {"music", "song", "spotify"}):
        press_key(VK_MEDIA_PLAY_PAUSE)
        return "Resuming." if "resume" in ws else "Paused."
    if "play" in ws and ws <= filler | {"sova", "hey"}:
        press_key(VK_MEDIA_PLAY_PAUSE)
        return "Playing."
    if "skip" in ws or ("next" in ws and ws & {"song", "track", "music"}):
        press_key(VK_MEDIA_NEXT)
        return "Next song."
    if ("previous" in ws or "last" in ws or "back" in ws) and ws & {"song", "track"}:
        press_key(VK_MEDIA_PREV)
        return "Previous song."
    return None

def music_play_command(low, ws):
    # only real commands: the sentence has to START with "play" ("she started to play guitar" is not a command)
    if not re.match(r"^(?:(?:uh|um|so|okay|ok|please|hey|can you|could you|just)\s+)*play\b", low):
        return None
    return _music_play_command(low, ws)


def _music_play_command(low, ws):
    m = re.search(r"\bplay\s+(?:the\s+song\s+|the\s+track\s+|some\s+)?(.+?)(?:\s+on\s+(?:spotify|youtube(?:\s+music)?))?$", low)
    if not m:
        return None
    query = m.group(1).strip(" .,!?")
    if query in ("", "music", "the music", "it", "some music", "something"):
        return None
    video_id = None
    try:
        res = subprocess.run([sys.executable, "-m", "yt_dlp", f"ytsearch1:{query}", "--get-id", "--no-warnings"],
                             capture_output=True, text=True, timeout=20)
        lines = res.stdout.strip().splitlines()
        video_id = lines[0] if lines else None
    except Exception as e:
        print(f"[yt-dlp search failed]: {e}")
    if video_id:
        webbrowser.open(f"https://music.youtube.com/watch?v={video_id}")
        log_action("music_play", f"{query} -> {video_id}")
        return f"Playing {query} on YouTube Music."
    webbrowser.open("https://music.youtube.com/search?q=" + urllib.parse.quote_plus(query))
    log_action("music_search", query)
    return f"Searching {query} on YouTube Music."

# =====================================================================
# TIMER
# =====================================================================
def on_timer_done(label):
    print(f"\n[TIMER DONE]: {label}")
    log_action("timer_done", label)
    if winsound:
        try:
            for _ in range(3):
                winsound.Beep(1000, 300)
                time.sleep(0.15)
        except Exception:
            pass
    if SPEAK_ON_LAPTOP:
        speak_on_laptop(f"Your {label} timer is done.")


def timer_command(words, ws):
    if not (ws & {"timer", "remind", "countdown"}):
        return None
    total = 0
    if "half" in ws and ws & {"hour"} and not any(w.isdigit() for w in words):
        total = 1800
    else:
        for i, w in enumerate(words):
            if w in TIME_UNITS:
                prev = words[max(0, i - 3):i]
                n = find_number(prev, allow_special=False)
                if n is None and prev and prev[-1] in ("a", "an"):
                    n = 1
                if n is not None:
                    total += n * TIME_UNITS[w]
    if total <= 0:
        return "How long should the timer be?"
    label = say_duration(total)
    t = threading.Timer(total, on_timer_done, args=(label,))
    t.daemon = True
    t.start()
    log_action("timer", label)
    return f"Timer set for {label}."


# =====================================================================
# TIME
# =====================================================================
def time_command(low):
    now = datetime.datetime.now()
    if "what time" in low or "the time" in low or "time is it" in low:
        return f"It's {now.strftime('%H:%M')}."
    if any(p in low for p in ("what day", "today's date", "what date", "the date", "date today")):
        return f"It's {now.strftime('%A, %B %d')}."
    return None


# =====================================================================
# WEATHER (rule-based, no LLM, so it is fast and doesn't make things up)
# =====================================================================
WEATHER_WORDS = {"weather", "temperature", "rain", "raining", "rainy", "umbrella", "wear", "dress",
                 "jacket", "coat", "cold", "hot", "forecast", "outside", "snow", "outfit", "clothes", "sweater"}


def fetch_weather():
    url = "https://api.open-meteo.com/v1/forecast"
    params = {
        "latitude": LAT, "longitude": LON, "timezone": "Europe/Rome", "forecast_days": 1,
        "current": "temperature_2m,apparent_temperature,weather_code,wind_speed_10m",
        "daily": "temperature_2m_max,temperature_2m_min,precipitation_probability_max",
    }
    try:
        d = requests.get(url, params=params, timeout=6).json()
        cur, day = d["current"], d["daily"]
        return {
            "now": round(cur["temperature_2m"]),
            "feels": round(cur["apparent_temperature"]),
            "sky": WEATHER_CODES.get(cur["weather_code"], "unclear"),
            "wind": round(cur["wind_speed_10m"]),
            "high": round(day["temperature_2m_max"][0]),
            "low": round(day["temperature_2m_min"][0]),
            "rain": day["precipitation_probability_max"][0] or 0,
        }
    except Exception as e:
        print(f"[Weather error]: {e}")
        return None


def clothing_advice(w):
    t = w["feels"]
    if t <= 0:
        base = "Dress very warm: a heavy coat, scarf, hat and gloves."
    elif t <= 7:
        base = "It's cold, so wear a warm coat, and a scarf helps."
    elif t <= 13:
        base = "Wear a jacket and long sleeves."
    elif t <= 19:
        base = "A light jacket or a sweater should be enough."
    elif t <= 25:
        base = "T-shirt weather, maybe a light layer for the evening."
    else:
        base = "Go light, it's hot. Stay hydrated."
    extras = []
    if w["rain"] >= 40:
        extras.append(f"Take an umbrella, the rain chance is {w['rain']} percent.")
    if w["wind"] >= 30:
        extras.append("It's windy, so a windproof layer helps.")
    return " ".join([f"It feels like {t} degrees.", base] + extras)


def weather_reply(ws):
    w = fetch_weather()
    if not w:
        return "I couldn't reach the weather service right now."
    if ws & {"umbrella", "rain", "raining", "rainy"}:
        if w["rain"] >= 40:
            return f"Yes, take an umbrella, the rain chance is {w['rain']} percent."
        return f"No need for an umbrella, the rain chance is only {w['rain']} percent."
    if ws & {"wear", "dress", "jacket", "coat", "cold", "hot", "outfit", "clothes", "sweater"}:
        return clothing_advice(w)
    return (f"In {CITY} it's {w['now']} degrees, feels like {w['feels']}, {w['sky']}. "
            f"Today between {w['low']} and {w['high']}, rain chance {w['rain']} percent.")


# =====================================================================
# APPS, SITES, SEARCH
# =====================================================================
def match_app(name):
    """Return the key in APPS for a spoken name, or None."""
    name = name.lower().strip(" .,!?")
    if not name:
        return None
    if name in APPS:
        return name
    if name in APP_ALIASES:
        return APP_ALIASES[name]
    for n in sorted(list(APPS) + list(APP_ALIASES), key=len, reverse=True):
        if re.search(rf"\b{re.escape(n)}\b", name):
            return APP_ALIASES.get(n, n)
    close = difflib.get_close_matches(name, list(APPS) + list(APP_ALIASES), n=1, cutoff=0.75)
    if close:
        return APP_ALIASES.get(close[0], close[0])
    return None


def match_site(name):
    name = name.lower().strip(" .,!?")
    if name in SITES:
        return name
    for n in sorted(SITES, key=len, reverse=True):
        if re.search(rf"\b{re.escape(n)}\b", name):
            return n
    return None


def launch_candidates(cands):
    for c in cands:
        try:
            if c.startswith("url:"):
                webbrowser.open(c[4:])
                return True
            c = os.path.expandvars(c)
            if c.endswith(":"):
                os.startfile(c)
                return True
            if os.path.isabs(c):
                if os.path.exists(c):
                    subprocess.Popen([c])
                    return True
                continue
            subprocess.Popen(f'start "" "{c}"', shell=True)
            return True
        except Exception as e:
            print(f"[Open attempt failed for {c}]: {e}")
    return False


def open_target(target):
    key = match_app(target)
    if key and key in APPS:
        ok = launch_candidates(APPS[key]["open"])
        log_action("open_app", key)
        return f"Opening {key}." if ok else f"I couldn't open {key}."
    site = match_site(target)
    if site:
        webbrowser.open(SITES[site])
        log_action("open_site", site)
        return f"Opening {site}."
    clean = target.replace('"', "").strip()
    if not clean:
        return None
    set_pending("start_generic", {"target": clean})
    return f"I don't have {clean} in my app list. Say confirm and I'll try to open it anyway, or cancel."


def do_search(query):
    query = query.strip(" .,!?")
    if not query:
        return None
    webbrowser.open("https://www.google.com/search?q=" + urllib.parse.quote_plus(query))
    log_action("search", query)
    return f"Searching for {query}."


def open_command(low, ws):
    if not (ws & {"open", "launch", "start", "run"} or "go to" in low):
        return None
    m = re.search(r"(?:open|launch|start|run|go to)\s+(?:up\s+|the\s+|my\s+)*(.+)$", low)
    if not m:
        return None
    target = re.sub(r"\b(please|for me|now)\b", "", m.group(1)).strip(" .,!?")
    if match_app(target) or match_site(target):
        return open_target(target)
    junk = {"this", "that", "it", "them", "something", "anything", "up", "the", ""}
    if ws & {"open", "launch"} and target not in junk and len(target.split()) <= 4:
        return open_target(target)      # unknown name: Sova asks "confirm?" before trying
    return None                         # let the LLM figure out what was meant


def search_command(low, ws):
    if ws & {"open", "launch", "go"}:
        return None
    m = re.search(r"\b(?:search the web for|search google for|search online for|search for|look up|google)\s+(.+)$", low)
    if m:
        return do_search(m.group(1))
    return None


# =====================================================================
# CONFIRMATION FLOW (risky actions wait for "confirm")
# =====================================================================
def set_pending(kind, data):
    global pending
    with pending_lock:
        pending = {"kind": kind, "data": data, "expires": time.time() + CONFIRM_TIMEOUT}


def is_confirm(words, ws):
    """'confirm' is often misheard ('con firm', 'can form'), so be a little forgiving.
    This is only ever checked while something is waiting for confirmation."""
    ratio = lambda a: difflib.SequenceMatcher(None, a, "confirm").ratio()
    if any(ratio(w) >= 0.75 for w in words):
        return True
    if 1 < len(words) <= 3 and ratio("".join(words)) >= 0.70:
        return True
    if ws & {"yes", "yeah", "yep", "proceed"}:
        return True
    low = " ".join(words)
    return "do it" in low or "go ahead" in low


def is_cancel(words, ws):
    if ws & {"cancel", "no", "nope", "abort", "nevermind"}:
        return True
    low = " ".join(words)
    return "never mind" in low or "forget it" in low or "don't" in words


def is_blocked(command):
    return any(re.search(p, command, re.I | re.S) for p in BLOCKED_PATTERNS)


def run_powershell(command):
    if is_blocked(command):
        return "I won't run that one, it's on my blocked list."
    try:
        res = subprocess.run(["powershell", "-NoProfile", "-Command", command],
                             capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=30)
    except subprocess.TimeoutExpired:
        return "That took too long, so I stopped it."
    except Exception as e:
        print(f"[PowerShell error]: {e}")
        return "I couldn't run that."
    out = (res.stdout or "").strip()
    err = (res.stderr or "").strip()
    print(f"[PowerShell output]\n{out}\n{err}")
    if res.returncode != 0 or (err and not out):
        return "That command failed. Check the console for details."
    if not out:
        return "Done."
    lines = [l for l in out.splitlines() if l.strip()]
    if len(lines) > 3 or len(out) > 160:
        return f"Done. It printed {len(lines)} lines, I left them in the console."
    return " ".join(out.split())


def execute_pending(p):
    kind, data = p["kind"], p["data"]
    hooked = sova_hub.execute_pending(kind, data)
    if hooked:
        return hooked
    log_action("confirmed", f"{kind} {json.dumps(data)}")
    if kind == "close_app":
        res = subprocess.run(["taskkill", "/IM", data["exe"]], capture_output=True, text=True)
        if res.returncode == 0:
            return f"Closing {data['name']}."
        return f"{data['name'].capitalize()} doesn't seem to be running."
    if kind == "power":
        what = data["what"]
        if what == "shutdown":
            subprocess.Popen(["shutdown", "/s", "/t", "20"])
            return "Shutting down in 20 seconds. Say cancel shutdown to stop it."
        if what == "restart":
            subprocess.Popen(["shutdown", "/r", "/t", "20"])
            return "Restarting in 20 seconds. Say cancel shutdown to stop it."
        if what == "sleep":
            subprocess.Popen(["rundll32.exe", "powrprof.dll,SetSuspendState", "0,1,0"])
            return "Going to sleep."
    if kind == "shell":
        return run_powershell(data["command"])
    if kind == "start_generic":
        subprocess.Popen(f'start "" "{data["target"]}"', shell=True)
        return f"Trying to open {data['target']}."
    if kind == "pi_off":
        global pi_action
        pi_action = "shutdown"
        return "Okay, shutting the Pi down. Wait until its green light stops blinking, then you can cut the power."    
    return "I lost track of what I was doing."


def pending_response(words, ws):
    """If something is waiting for confirmation, handle 'confirm' / 'cancel'. Returns a reply or None."""
    global pending
    with pending_lock:
        p = pending
        if p and time.time() > p["expires"]:
            pending = None
            p = None
    if not p:
        return None
    if is_confirm(words, ws):
        with pending_lock:
            pending = None
        return execute_pending(p)
    if is_cancel(words, ws):
        with pending_lock:
            pending = None
        log_action("cancelled", p["kind"])
        return "Okay, cancelled."
    return None


def propose_close(target):
    key = match_app(target)
    if not key or key not in APPS or not APPS[key]["exe"]:
        return None
    set_pending("close_app", {"name": key, "exe": APPS[key]["exe"]})
    return f"I'm about to close {key}. Unsaved work could be lost. Say confirm, or cancel."


def propose_power(what):
    what = (what or "").lower()
    if what in ("shut down", "shutdown", "turn off", "power off"):
        what = "shutdown"
    if what in ("reboot",):
        what = "restart"
    if what not in ("shutdown", "restart", "sleep"):
        return None
    words = {"shutdown": "shut the computer down", "restart": "restart the computer", "sleep": "put the computer to sleep"}
    set_pending("power", {"what": what})
    return f"I'm about to {words[what]}. Say confirm, or cancel."


def propose_shell(command, explain):
    command = (command or "").strip()
    if not command:
        return None
    if is_blocked(command):
        log_action("blocked", command)
        print(f"[BLOCKED command]: {command}")
        return "I won't run that one, it's on my blocked list."
    set_pending("shell", {"command": command})
    print(f"\n[CONFIRM NEEDED] PowerShell command:\n    {command}\n")
    return f"I'd run a PowerShell command to {explain or 'do that'}. Say confirm to run it, or cancel."


def power_command(low, ws):
    pc = ws & {"computer", "pc", "laptop", "windows", "system"}
    if ("cancel" in ws or "abort" in ws) and (("shut" in ws and "down" in ws) or "shutdown" in ws or "restart" in ws):
        subprocess.Popen(["shutdown", "/a"])
        return "Okay, I cancelled the shutdown."
    if not pc:
        return None
    if ("shut" in ws and "down" in ws) or "shutdown" in ws:
        return propose_power("shutdown")
    if ws & {"restart", "reboot"}:
        return propose_power("restart")
    if ws & {"sleep", "hibernate"}:
        return propose_power("sleep")
    return None


def lock_command(ws):
    if "lock" in ws and ws & {"computer", "pc", "laptop", "screen"}:
        ctypes.windll.user32.LockWorkStation()
        return "Locking the computer."
    return None


def close_command(low, ws):
    if ws & {"close", "quit", "exit", "kill"}:
        m = re.search(r"(?:close|quit|exit|kill)\s+(?:the\s+|my\s+)*(.+)$", low)
        if m:
            return propose_close(m.group(1))
    return None


# =====================================================================
# LLM ROUTER AND CHAT
# =====================================================================
def chat_reply(text):
    history.append({"role": "user", "content": text})
    try:
        r = ollama.chat(
            model=OLLAMA_MODEL,
            messages=[{"role": "system", "content": SYSTEM_PROMPT + now_note()}, *history],
            options={"num_predict": 70, "temperature": 0.5},
            keep_alive=-1,
        )
        reply = r["message"]["content"].strip()
    except Exception as e:
        print(f"[Ollama error]: {e}")
        history.pop()
        return "My brain is offline right now. Is Ollama running?"
    history.append({"role": "assistant", "content": reply})
    return reply


def route_with_llm(text):
    try:
        r = ollama.chat(
            model=OLLAMA_MODEL,
            messages=[{"role": "system", "content": ROUTER_PROMPT + now_note()}, *history, {"role": "user", "content": text}],
            format="json",
            options={"temperature": 0.2, "num_predict": 200},
            keep_alive=-1,
        )
        data = json.loads(r["message"]["content"])
        return data if isinstance(data, dict) else {"intent": "chat"}
    except Exception as e:
        print(f"[Router error]: {e}")
        return {"intent": "chat", "_error": True}


def dispatch_router(text, data):
    global chat_followup
    intent = str(data.get("intent", "chat")).lower()
    target = str(data.get("target") or "").strip()
    print(f"[router] {json.dumps(data, ensure_ascii=False)[:300]}")
    reply = None
    if intent == "open_app" and target:
        reply = open_target(target)
    elif intent == "close_app" and target:
        reply = propose_close(target)
    elif intent == "web_search" and target:
        reply = do_search(target)
    elif intent == "power":
        reply = propose_power(target)
    elif intent == "shell":
        reply = propose_shell(data.get("command"), data.get("explain"))
    if reply:
        return reply
    chat = str(data.get("reply") or "").strip()
    if intent == "chat" and chat:
        history.append({"role": "user", "content": text})
        history.append({"role": "assistant", "content": chat})
        chat_followup = True
        return chat
    chat_followup = True
    return chat_reply(text)


# =====================================================================
# THE BRAIN: one sentence in, (reply, light action) out
# =====================================================================
def handle_text(text, woken):
    global chat_followup, pi_action
    chat_followup = False
    if not text:
        return "", "none"
    if len(text.split()) > 25:
        print("[ignored: too long to be a command (probably music or TV)]")
        return "", "none"
    if not woken and not has_wake_word(text):
        print(f"[ignored, no wake word]: {text}")
        return "", "none"

    clean = strip_wake(text)
    if not clean:
        return "Yes, I'm here.", "none"
    low = clean.lower()
    if "say confirm" in low or "i'm about to" in low or "i'd run a powershell" in low:
        print("[ignored: that was Sova's own voice]")
        return "", "none"
    words = tokens(clean)
    ws = set(words)

    # 1. Waiting for confirmation?
    reply = pending_response(words, ws)
    if reply:
        act, pi_action = pi_action, "none"
        return reply, act

    # 2. Shutdown abort, lights
    reply = power_command(low, ws) if ("cancel" in ws or "abort" in ws) else None
    if reply:
        return reply, "none"
    light = rule_based_light(clean)
    if light:
        text_reply = (f"Light is {light.split(':')[1]} now." if light.startswith("color:")
                      else f"Lights {light}.")
        return text_reply, light
    if PI_OFF_RE.search(low):
        set_pending("pi_off", {})
        return "I'm about to shut down the Raspberry Pi. Say confirm, or cancel.", "none"
    # 3. Fast rules (no LLM needed)
    reply = sova_patch.handle(low) or sova_memory.handle(low, ws) or sova_hub.handle(low, ws, words) or sova_code.handle(low, ws, words) or (volume_command(words, ws)) or (volume_command(words, ws) or media_command(words, ws) or music_play_command(low, ws)
        or timer_command(words, ws) or time_command(low))
    if not reply and ws & WEATHER_WORDS:
        reply = weather_reply(ws) 
        chat_followup = True
    if not reply:
        reply = lock_command(ws) or power_command(low, ws) or close_command(low, ws) \
                or open_command(low, ws) or search_command(low, ws)
    if not reply:
        reply = sova_web.handle(low, ws)
        if reply:
            history.append({"role": "user", "content": clean})
            history.append({"role": "assistant", "content": reply})
            chat_followup = True
    if reply:
        return reply, "none"

    # 4. Let the LLM understand everything else
    return dispatch_router(clean, route_with_llm(clean)), "none"


# =====================================================================
# SERVER
# =====================================================================
@app.route("/ping", methods=["GET"])
def ping():
    return "pong", 200


@app.route("/process_audio", methods=["POST"])
def process_audio():
    t0 = time.time()
    if REQUIRE_TOKEN:
        sent = request.headers.get("X-Sova-Token", "")
        if not SOVA_TOKEN or not hmac.compare_digest(sent, SOVA_TOKEN):
            print(f"[REJECTED request from {request.remote_addr}: bad or missing token]")
            return jsonify({"error": "unauthorized"}), 401
    if "audio" not in request.files:
        return jsonify({"error": "no audio"}), 400

    request.files["audio"].save(INPUT_WAV)
    text = transcribe(load_wav(INPUT_WAV))
    print(f"\n[Altan ({time.time() - t0:.2f}s)]: {text}")

    woken = request.form.get("woken") == "1"
    try:
        import sova_echo
        _echo = sova_echo.is_echo(text)
    except Exception:
        _echo = False
    if _echo:
        print(f"[ignored, my own voice]: {text}")
        reply, action = "", "none"
    else:
        reply, action = handle_text(text, woken)
    sova_memory.observe(text, reply)
    print(f"[Sova ({time.time() - t0:.2f}s)]: {reply} -> action: [{action}]")
    if reply:
        log_action("heard", f"{text} => {reply}")

    speech_path, speech_mime, speak_seconds = None, None, 0.0
    if reply and (SPEAK_ON_LAPTOP or not MUTE_MODE):
        try:
            speech_path, speech_mime = make_speech(reply)
            speak_seconds = speech_duration(speech_path, speech_mime, reply)
        except Exception as e:
            print(f"[Speech failed]: {e}")
    if SPEAK_ON_LAPTOP and speech_path and speech_mime == "audio/wav" and winsound:
        threading.Thread(target=winsound.PlaySound, args=(speech_path, winsound.SND_FILENAME), daemon=True).start()

    if MUTE_MODE or not reply or not speech_path:
        resp = Response(b"MUTE" if reply else b"", status=200, mimetype="text/plain")
    else:
        resp = send_file(speech_path, mimetype=speech_mime)
    resp.headers["X-Sowa-Speak-Seconds"] = f"{speak_seconds:.2f}"
    with pending_lock:
        waiting = pending is not None
    HARD_END = {"thanks", "thank", "thx", "bye", "goodbye", "enough", "cheers", "later", "nevermind"}
    SOFT_END = {"okay", "ok", "cool", "great", "nice", "perfect", "alright"}
    PHRASE_END = ("that's all", "that is all", "that's it", "see you", "good night", "never mind", "no more", "i'm good")
    w_text, low_text = tokens(text), text.lower()
    ends = (set(w_text) & HARD_END) or any(p in low_text for p in PHRASE_END) or (len(w_text) <= 4 and set(w_text) & SOFT_END)
    if chat_followup and not ends:
        waiting = True
    resp.headers["X-Sowa-Followup"] = "1" if waiting else "0"
    resp.headers["X-Sowa-Action"] = action
    resp.headers["X-Sowa-Reply"] = urllib.parse.quote(reply)
    return resp

def init_models():
    global whisper_model, current_device
    print("Loading Whisper model...")
    if USE_GPU:
        try:
            whisper_model = load_whisper("cuda")
            current_device = "cuda"
        except Exception as e:
            print(f"Whisper cuda failed: {e}")
            whisper_model = load_whisper("cpu")
    else:
        whisper_model = load_whisper("cpu")

    try:  # warm-up so the first real command isn't slow
        segs, _ = whisper_model.transcribe(np.zeros(16000, dtype=np.float32), language="en")
        list(segs)
    except Exception as e:
        print(f"[Whisper warm-up warning]: {e}")

    try:
        ollama.chat(model=OLLAMA_MODEL, messages=[{"role": "user", "content": "hi"}], keep_alive=-1)
        print(f"Ollama ({OLLAMA_MODEL}) loaded and pinned!")
    except Exception as e:
        print(f"Ollama preload warning: {e}")


if __name__ == "__main__":
    init_models()
    print(f"=== SOVA BRAIN READY ({OLLAMA_MODEL} | Whisper {current_device} | Mute: {MUTE_MODE}) ===")
    app.run(host="0.0.0.0", port=5000, threaded=True)