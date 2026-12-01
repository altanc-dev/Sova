import os
import re
import site
import time
import wave
import ctypes
import datetime
import subprocess
import urllib.parse
import hmac
from collections import deque

# --- SETTINGS ---
USE_GPU = False
WHISPER_MODEL_SIZE = "small.en"
OLLAMA_MODEL = "qwen2.5:1.5b"   # try "qwen2.5:3b" later for smarter chat (slower)
INPUT_WAV = "temp_command.wav"
OUTPUT_MP3 = "temp_reply.mp3"

# Keep True until the new speaker arrives (then set to False)
MUTE_MODE = True

# Weather location (Turin). Change if you want another city.
LAT, LON, CITY = 45.07, 7.69, "Turin"

# Apps Sova is allowed to open. Left side = what you say, right side = what runs.
# Edit this list freely. Anything not here can NOT be opened by voice.
APPS = {
    "spotify": "spotify:",
    "chrome": "chrome",
    "browser": "chrome",
    "code": "code",
    "vs code": "code",
    "visual studio code": "code",
    "notepad": "notepad",
    "calculator": "calc",
    "explorer": "explorer",
    "files": "explorer",
}

if USE_GPU:
    for base in site.getsitepackages():
        for sub in (("nvidia", "cublas", "bin"), ("nvidia", "cudnn", "bin")):
            p = os.path.join(base, *sub)
            if os.path.isdir(p):
                os.add_dll_directory(p)
                os.environ["PATH"] = p + os.pathsep + os.environ["PATH"]

import numpy as np
import requests
from flask import Flask, request, jsonify, send_file, Response
from faster_whisper import WhisperModel
import ollama
from gtts import gTTS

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

SYSTEM_PROMPT = """You are Sova, a warm, witty, friendly voice assistant built by Altan (a computer engineering student and drummer).
Reply in plain spoken English, ONE or TWO short sentences, no lists, no markdown, no emojis.
Call him 'Altan' or 'man', never 'sir' or 'master'.
If you don't know something, say so honestly instead of guessing."""

history = deque(maxlen=8)   # last 4 exchanges


# --- WHISPER ---
def load_whisper(device):
    model = WhisperModel(WHISPER_MODEL_SIZE, device=device, compute_type="int8")
    print(f"Whisper ready on {device} (int8)")
    return model


print("Loading Whisper model...")
current_device = "cpu"
if USE_GPU:
    try:
        whisper_model = load_whisper("cuda")
        current_device = "cuda"
    except Exception as e:
        print(f"Whisper cuda failed: {e}")
        whisper_model = load_whisper("cpu")
else:
    whisper_model = load_whisper("cpu")

try:
    ollama.chat(model=OLLAMA_MODEL, messages=[{"role": "user", "content": "hi"}], keep_alive=-1)
    print(f"Ollama ({OLLAMA_MODEL}) loaded and pinned!")
except Exception as e:
    print(f"Ollama preload warning: {e}")


def load_wav(path):
    with wave.open(path, "rb") as wf:
        channels = wf.getnchannels()
        raw = wf.readframes(wf.getnframes())
    audio = np.frombuffer(raw, dtype=np.int16).astype(np.float32) / 32768.0
    if channels > 1:
        audio = audio.reshape(-1, channels).mean(axis=1)
    return audio


def transcribe(audio):
    global whisper_model, current_device

    def run():
        segments, _ = whisper_model.transcribe(
            audio, language="en", beam_size=1, best_of=1, vad_filter=True,
            condition_on_previous_text=False,
            initial_prompt="Sova, turn the light on.",
        )
        return " ".join(s.text for s in segments).strip()

    try:
        return run()
    except RuntimeError as e:
        if current_device == "cuda":
            print(f"[GPU failed at runtime: {e}] -> switching to CPU")
            whisper_model = load_whisper("cpu")
            current_device = "cpu"
            return run()
        raise


def has_wake_word(text):
    lowered = text.lower().lstrip(" ,.!?-'\"")
    return lowered.startswith(WAKE_WORDS) or "sova" in lowered or "sowa" in lowered


# --- INTENT: LIGHTS ---
OFF_WORDS = ("off", "close", "shut", "kill", "dark", "disable")
ON_WORDS = ("on", "open", "enable", "bright")


def rule_based_light(text):
    low = text.lower()
    words = re.findall(r"[a-z]+", low)
    has_target = "light" in low or "lamp" in low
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


# --- INTENT: COMPUTER (whitelist only) ---
VK_VOLUME_MUTE, VK_VOLUME_DOWN, VK_VOLUME_UP = 0xAD, 0xAE, 0xAF


def press_key(vk, times=1):
    for _ in range(times):
        ctypes.windll.user32.keybd_event(vk, 0, 0, 0)
        ctypes.windll.user32.keybd_event(vk, 0, 2, 0)
        time.sleep(0.02)


def computer_command(text):
    """Return a spoken reply if a whitelisted computer command was run, else None."""
    low = text.lower()
    words = re.findall(r"[a-z]+", low)

    if "volume" in words or "mute" in words or "unmute" in words:
        if "mute" in words or "unmute" in words:
            press_key(VK_VOLUME_MUTE)
            return "Toggled mute."
        if "up" in words or "louder" in words or "increase" in words:
            press_key(VK_VOLUME_UP, 5)
            return "Volume up."
        if "down" in words or "lower" in words or "decrease" in words:
            press_key(VK_VOLUME_DOWN, 5)
            return "Volume down."

    if "lock" in words and ("computer" in words or "pc" in words or "laptop" in words or "screen" in words):
        ctypes.windll.user32.LockWorkStation()
        return "Locking the computer."

    if "open" in words or "launch" in words or "start" in words:
        # longest names first so "visual studio code" wins over "code"
        for name in sorted(APPS, key=len, reverse=True):
            if re.search(rf"\b{re.escape(name)}\b", low):
                cmd = APPS[name]
                try:
                    if cmd.endswith(":"):
                        os.startfile(cmd)
                    else:
                        subprocess.Popen(cmd, shell=True)
                    return f"Opening {name}."
                except Exception as e:
                    print(f"[Open failed]: {e}")
                    return f"I couldn't open {name}."
        return "I'm not allowed to open that one yet."
    return None


# --- INTENT: TIME ---
def time_command(text):
    low = text.lower()
    now = datetime.datetime.now()
    if "what time" in low or "the time" in low:
        return f"It's {now.strftime('%H:%M')}."
    if "what day" in low or "today's date" in low or "what date" in low:
        return f"It's {now.strftime('%A, %B %d')}."
    return None


# --- INTENT: WEATHER ---
WEATHER_WORDS = ("weather", "temperature", "rain", "raining", "umbrella", "wear", "dress", "jacket",
                 "coat", "cold", "hot", "forecast", "outside", "snow")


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
            "rain": day["precipitation_probability_max"][0],
        }
    except Exception as e:
        print(f"[Weather error]: {e}")
        return None


def weather_reply(text):
    w = fetch_weather()
    if not w:
        return "I couldn't reach the weather service right now."
    facts = (
        f"City: {CITY}. Now {w['now']}C (feels like {w['feels']}C), {w['sky']}, wind {w['wind']} km/h. "
        f"Today low {w['low']}C, high {w['high']}C, rain chance {w['rain']}%."
    )
    r = ollama.chat(
        model=OLLAMA_MODEL,
        messages=[
            {"role": "system", "content": SYSTEM_PROMPT},
            {"role": "user", "content": f"Weather data: {facts}\nQuestion: {text}\n"
                                        "Answer using only this data. If it fits the question, say what to wear "
                                        "(and mention an umbrella only if rain chance is above 40%)."},
        ],
        options={"num_predict": 70, "temperature": 0.3},
        keep_alive=-1,
    )
    return r["message"]["content"].strip()


# --- CHAT ---
def chat_reply(text):
    history.append({"role": "user", "content": text})
    r = ollama.chat(
        model=OLLAMA_MODEL,
        messages=[{"role": "system", "content": SYSTEM_PROMPT}, *history],
        options={"num_predict": 70, "temperature": 0.5},
        keep_alive=-1,
    )
    reply = r["message"]["content"].strip()
    history.append({"role": "assistant", "content": reply})
    return reply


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
    if text and not woken and not has_wake_word(text):
        print(f"[ignored, no wake word]: {text}")
        text = ""

    action, reply = "none", ""
    if text:
        low_words = set(re.findall(r"[a-z]+", text.lower()))
        light = rule_based_light(text)
        if light:
            action = light
            reply = (f"Light is {light.split(':')[1]} now, Altan." if light.startswith("color:")
                     else f"Lights {light}, man.")
        else:
            reply = computer_command(text) or time_command(text)
            if not reply:
                if low_words & set(WEATHER_WORDS):
                    reply = weather_reply(text)
                else:
                    reply = chat_reply(text)

    print(f"[Sova ({time.time() - t0:.2f}s)]: {reply} -> action: [{action}]")

    if MUTE_MODE or not reply:
        resp = Response(b"MUTE" if reply else b"", status=200, mimetype="text/plain")
    else:
        gTTS(text=reply, lang="en").save(OUTPUT_MP3)
        resp = send_file(OUTPUT_MP3, mimetype="audio/mpeg")
    resp.headers["X-Sowa-Action"] = action
    resp.headers["X-Sowa-Reply"] = urllib.parse.quote(reply)
    return resp


if __name__ == "__main__":
    print(f"=== SOVA BRAIN READY ({OLLAMA_MODEL} | Whisper {current_device} | Mute: {MUTE_MODE}) ===")
    app.run(host="0.0.0.0", port=5000, threaded=True)