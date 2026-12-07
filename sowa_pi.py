import os
import io
import wave
import time
import math
import struct
import queue
import asyncio
import threading
import urllib.parse
import requests
import pyaudio
import webrtcvad
import speech_recognition as sr
from collections import deque
from gtts import gTTS

from meross_iot.http_api import MerossHttpClient
from meross_iot.manager import MerossManager

from sowa_secrets import MEROSS_EMAIL, MEROSS_PASS, GEMINI_KEY

# --- SETTINGS ---
BRAIN_IP = "192.168.1.9"
BRAIN_BASE = f"http://{BRAIN_IP}:5000"

# Keep True until the new speaker arrives (then set to False)
MUTE_MODE = True

FORMAT = pyaudio.paInt16
CHANNELS = 1
RATE = 16000
FRAME_DURATION_MS = 30
CHUNK = int(RATE * FRAME_DURATION_MS / 1000)
vad = webrtcvad.Vad(2)
MIC_GAIN = 5.0
SILENCE_SECONDS = 0.9          # how long to wait after you stop talking
COMMAND_WAIT_SECONDS = 5       # after the wake word, how long to wait for you to start talking
FOLLOW_UP_WAIT_SECONDS = 20    # sohbet sırasında cevap bekleme süresi
WAKE_COOLDOWN_CHUNKS = 5   
MAX_FOLLOW_UPS = 999           # fiilen sınırsız: sohbet sen bitirene ya da sessiz kalana kadar sürer    # skip the tail of the wake word itself
SPEAK_TAIL_SECONDS = 0.5       # Sova konuştuktan sonra mikrofonun ekstra kapalı kalacağı süre (oda yankısı)
last_speak_seconds = 0.0       # brain_process doldurur# skip the tail of the wake word itself
recognizer = sr.Recognizer()

# Wake word (offline, PocketSphinx).
# SMALLER number (1e-40) = more sensitive (more false alarms).
# BIGGER number (1e-5)  = stricter (fewer false alarms, more misses).
KWS_THRESHOLD_HEY = "1e-40"
KWS_THRESHOLD_SOVA = "1e-40"
DICT_PATH = os.path.expanduser("~/sova.dict")
KWS_PATH = os.path.expanduser("~/sova.kws")
WAKE_WORDS = ("sova", "sowa", "so va", "so go", "sofa")

# Security token (same file content as on the laptop)
TOKEN_PATH = os.path.expanduser("~/sova_token.txt")
try:
    with open(TOKEN_PATH) as f:
        SOVA_TOKEN = f.read().strip()
except Exception:
    SOVA_TOKEN = ""
    print(f"[WARNING: token file missing: {TOKEN_PATH}]")

SYSTEM_PROMPT = """Your name is Sova. You are a friendly voice assistant built by Altan (a computer engineering student and drummer).
RULE 1: Always reply in English, in ONE short, casual sentence.
Do not address him by name or as 'man', 'sir' or 'master'.
RULE 3: If the user asks for a light action, add it at the very end: [ACTION:on], [ACTION:off], or [ACTION:color:blue] (red, blue, green, yellow, purple, white)."""

COLOR_MAP = {
    "red": (255, 0, 0), "blue": (0, 0, 255),
    "green": (0, 255, 0), "yellow": (255, 200, 0),
    "purple": (128, 0, 128), "white": (255, 255, 255),
}


# --- AUDIO HELPERS ---
def process_audio_chunk(data, gain=1.0):
    count = len(data) // 2
    if count == 0:
        return 0, data
    shorts = struct.unpack(f"<{count}h", data)
    mean_val = sum(shorts) // count
    centered = [s - mean_val for s in shorts]
    rms = int(math.sqrt(sum(s * s for s in centered) / count))
    boosted = [max(-32768, min(32767, int(s * gain))) for s in centered]
    return rms, struct.pack(f"<{count}h", *boosted)


def calibrate_noise(stream, num_chunks=35):
    print("[Measuring ambient noise...]")
    rms_values = [process_audio_chunk(stream.read(CHUNK, exception_on_overflow=False))[0]
                  for _ in range(num_chunks)]
    avg_noise = sum(rms_values) / len(rms_values)
    threshold = max(int(avg_noise * 2.0), 60)
    print(f"[Calibration done. Noise floor: {int(avg_noise)} | Threshold: {threshold}]")
    return threshold


def play_mp3(file_path):
    if MUTE_MODE:
        print("[Mute mode: audio not played]")
        return
    time.sleep(0.05)
    os.system(f"mpg123 -q {file_path}")
    time.sleep(0.05)


class MicReader:
    """Reads the microphone in its own thread so no audio is lost while we are busy."""

    def __init__(self, raw_stream):
        self.raw = raw_stream
        self.q = queue.Queue()
        threading.Thread(target=self._pump, daemon=True).start()

    def _pump(self):
        while True:
            try:
                self.q.put(self.raw.read(CHUNK, exception_on_overflow=False))
            except Exception:
                time.sleep(0.01)

    def read(self, num_frames=None, exception_on_overflow=False):
        return self.q.get()

    def get_read_available(self):
        return self.q.qsize() * CHUNK


def drain_stream(stream):
    """Throw away audio that piled up while we were busy (so we don't hear stale sound)."""
    try:
        while stream.get_read_available() >= CHUNK:
            stream.read(CHUNK, exception_on_overflow=False)
    except Exception:
        pass


# --- WAKE WORD (offline, PocketSphinx) ---
class SphinxEngine:
    def __init__(self):
        from pocketsphinx import Decoder
        with open(DICT_PATH, "w") as f:
            f.write("ciao CH AW\nciao(2) CH AA OW\nciao(3) CH AA V\nciao(4) CH AW V\nciao(5) CH AA OW V\nciao(6) CH AA UW V\nciao(7) CH IH AA V\nciao(8) CH IH AA OW V\nsova S OW V AH\nsova(2) S AO V AH\nsova(3) S OW V AA\nsova(4) S AO V AA\n")
        with open(KWS_PATH, "w") as f:
            f.write(f"ciao sova /{KWS_THRESHOLD_HEY}/\n")
        self.decoder = Decoder(dict=DICT_PATH, kws=KWS_PATH, samprate=RATE, loglevel="FATAL")
        self.decoder.start_utt()

    def process(self, pcm):
        self.decoder.process_raw(pcm, False, False)
        if self.decoder.hyp() is not None:
            self.reset()
            return True
        return False

    def reset(self):
        self.decoder.end_utt()
        self.decoder.start_utt()


def create_wake_engine():
    try:
        engine = SphinxEngine()
        print("[Wake word engine ready: 'Ciao Sova']")
        return engine
    except Exception as e:
        print(f"[Wake word engine failed: {e}]")
        print("[Falling back to always-listening mode]")
        return None


def wait_for_wake(stream, engine, rms_threshold):
    """Only feed the wake word engine while someone is actually making speech-like sound.
    The last few chunks before speech started are fed too, so the soft start of 'Sova' isn't lost."""
    engine.reset()
    hang = 0
    active = False
    preroll = deque(maxlen=14)
    n = 0
    total = 0.0
    while True:
        raw = stream.read(CHUNK, exception_on_overflow=False)
        rms, clean = process_audio_chunk(raw, MIC_GAIN)
        preroll.append(clean)
        if rms > rms_threshold and vad.is_speech(clean, RATE):
            hang = 25  # keep listening ~0.75 s after the last speech chunk
        if hang > 0:
            hang -= 1
            if not active:
                print("[Speech-like sound heard]")
                to_feed = list(preroll)
                active = True
            else:
                to_feed = [clean]
            for c in to_feed:
                t = time.time()
                hit = engine.process(c)
                total += time.time() - t
                n += 1
                if hit:
                    print(f"[Decode speed: {total / n * 1000:.1f} ms per 30 ms chunk | "
                          f"backlog: {stream.get_read_available() // CHUNK} chunks]")
                    return
        elif active:
            engine.reset()
            active = False


def record_command(stream, rms_threshold, start_timeout=None):
    """Record one spoken command. Returns list of frames, or None if nobody started talking in time."""
    frames = []
    preroll = deque(maxlen=10)
    speaking = False
    speech_streak = 0
    silent_chunks = 0
    max_rms = 0
    t_start = time.time()
    max_silent_chunks = int(SILENCE_SECONDS * 1000 / FRAME_DURATION_MS)
    max_frames = int(15 * 1000 / FRAME_DURATION_MS)

    while True:
        raw = stream.read(CHUNK, exception_on_overflow=False)
        rms, clean = process_audio_chunk(raw, MIC_GAIN)
        max_rms = max(max_rms, rms)
        is_speech = (rms > rms_threshold) and vad.is_speech(clean, RATE)

        if not speaking:
            preroll.append(clean)
            speech_streak = speech_streak + 1 if is_speech else 0
            if speech_streak >= 5:
                speaking = True
                frames = list(preroll)
                print("[Recording started]")
            elif start_timeout and (time.time() - t_start) > start_timeout:
                print(f"[Heard nothing: loudest {max_rms} vs threshold {rms_threshold}]")
                return None
        else:
            frames.append(clean)
            silent_chunks = 0 if is_speech else silent_chunks + 1
            if silent_chunks >= max_silent_chunks or len(frames) >= max_frames:
                return frames


# --- MEROSS (one persistent connection, runs in a background thread) ---
meross_loop = asyncio.new_event_loop()
threading.Thread(target=meross_loop.run_forever, daemon=True).start()
meross_state = {"manager": None, "client": None, "dev": None}


async def meross_connect():
    client = await MerossHttpClient.async_from_user_password(
        email=MEROSS_EMAIL, password=MEROSS_PASS, api_base_url="https://iotx-eu.meross.com"
    )
    manager = MerossManager(http_client=client)
    await manager.async_init()
    await manager.async_device_discovery()
    plugs = manager.find_devices(device_name="Cozy") or manager.find_devices()
    if not plugs:
        raise RuntimeError("No Meross device found")
    dev = plugs[0]
    await dev.async_update()
    meross_state.update(manager=manager, client=client, dev=dev)
    print("[Meross connected]")


def meross_reset():
    try:
        if meross_state["manager"]:
            meross_state["manager"].close()
    except Exception:
        pass
    meross_state.update(manager=None, client=None, dev=None)


async def meross_control(action, color=None, level=None):
    for attempt in range(2):
        try:
            if meross_state["dev"] is None:
                await meross_connect()
            dev = meross_state["dev"]
            if action == "on":
                await dev.async_turn_on(channel=0)
            elif action == "off":
                await dev.async_turn_off(channel=0)
            elif action == "brightness" and level:
                await dev.async_set_light_color(channel=0, luminance=int(level), on_off=True)
            elif action == "color" and color:
                await dev.async_set_light_color(
                    channel=0, rgb=COLOR_MAP.get(color.lower(), (255, 255, 255)), on_off=True
                )
            return
        except Exception as e:
            print(f"[Meross error (attempt {attempt + 1})]: {e}")
            meross_reset()


def fire_light_action(action):
    """Run the light command in the background so the mic loop keeps listening."""
    parts = action.split(":")
    if parts[0] == "brightness" and len(parts) > 1 and parts[1].isdigit():
        coro = meross_control("brightness", level=parts[1])
    elif parts[0] == "color" and len(parts) > 1:
        coro = meross_control("color", parts[1])
    else:
        coro = meross_control(parts[0])
    asyncio.run_coroutine_threadsafe(coro, meross_loop)


# --- BRAIN / CLOUD ---
def brain_online():
    try:
        r = requests.get(f"{BRAIN_BASE}/ping", timeout=1.2)
        return r.status_code == 200
    except Exception:
        return False


def parse_reply(reply):
    action = "none"
    start = reply.find("[ACTION:")
    if start != -1:
        end = reply.find("]", start)
        if end != -1:
            action = reply[start + 8:end].strip().lower()
            reply = (reply[:start] + reply[end + 1:]).strip()
    return reply, action


def standalone_cloud_process(wav_buffer, woken):
    print("[Brain offline -> standalone cloud mode]")
    if not GEMINI_KEY:
        print("[Cloud] No Gemini key set, skipping.")
        return None, "none"
    try:
        with sr.AudioFile(wav_buffer) as source:
            audio_data = recognizer.record(source)
            text = recognizer.recognize_google(audio_data, language="en-US")
            print(f"[Altan (cloud)]: {text}")
    except Exception:
        return None, "none"

    if not woken and not any(w in text.lower() for w in WAKE_WORDS):
        print("[No wake word heard, ignoring]")
        return None, "none"

    url = "https://generativelanguage.googleapis.com/v1beta/models/gemini-2.5-flash:generateContent"
    payload = {
        "system_instruction": {"parts": [{"text": SYSTEM_PROMPT}]},
        "contents": [{"role": "user", "parts": [{"text": text}]}],
        "generationConfig": {"temperature": 0.7},
    }
    try:
        r = requests.post(url, json=payload, timeout=45,
                          headers={"x-goog-api-key": GEMINI_KEY})
        if r.status_code != 200:
            print(f"[Cloud API error]: {r.status_code} {r.text[:200]}")
            return None, "none"
        reply = r.json()["candidates"][0]["content"]["parts"][0]["text"].strip()
    except Exception as e:
        print(f"[Cloud connection error]: {e}")
        return None, "none"

    reply, action = parse_reply(reply)
    print(f"[Sova cloud]: {reply} | action: {action}")
    if MUTE_MODE:
        return None, action

    gTTS(text=reply or "Okay.", lang="en").save("/tmp/reply.mp3")
    return "/tmp/reply.mp3", action


def wav_buffer_from_frames(frames):
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(CHANNELS)
        wf.setsampwidth(2)
        wf.setframerate(RATE)
        wf.writeframes(b"".join(frames))
    buf.seek(0)
    return buf


def brain_process(wav_buf, woken):
    global last_speak_seconds
    last_speak_seconds = 0.0
    try:
        r = requests.post(
            f"{BRAIN_BASE}/process_audio",
            files={"audio": ("command.wav", wav_buf, "audio/wav")},
            data={"woken": "1" if woken else "0"},
            headers={"X-Sova-Token": SOVA_TOKEN},
            timeout=60,
        )
    except Exception as e:
        print(f"[Brain error]: {e}")
        return None, "none", False
    if r.status_code == 401:
        print("[Brain rejected the token (401). Check ~/sova_token.txt]")
        return None, "none", False
    if r.status_code != 200:
        print(f"[Brain HTTP {r.status_code}]")
        return None, "none", False

    action = r.headers.get("X-Sowa-Action", "none")
    follow_up = r.headers.get("X-Sowa-Followup", "0") == "1"
    try:
        last_speak_seconds = float(r.headers.get("X-Sowa-Speak-Seconds", "0") or 0)
    except ValueError:
        last_speak_seconds = 0.0
    reply = urllib.parse.unquote(r.headers.get("X-Sowa-Reply", ""))
    print(f"[Sova]: {reply} | action: {action}" + (" | waiting for your answer" if follow_up else ""))

    if MUTE_MODE or not r.content:
        return None, action, follow_up
    with open("/tmp/reply.mp3", "wb") as f:
        f.write(r.content)
    return "/tmp/reply.mp3", action, follow_up


# --- MAIN ---
def main():
    # Connect to Meross in the background while the mic calibrates
    asyncio.run_coroutine_threadsafe(meross_control("noop"), meross_loop)

    pa = pyaudio.PyAudio()
    raw_stream = pa.open(format=FORMAT, channels=CHANNELS, rate=RATE,
                         input=True, frames_per_buffer=CHUNK)
    stream = MicReader(raw_stream)
    for _ in range(10):
        stream.read(CHUNK, exception_on_overflow=False)
    rms_threshold = calibrate_noise(stream)

    engine = create_wake_engine()
    min_frames = int(0.4 * 1000 / FRAME_DURATION_MS)

    print(f"=== SOVA PI READY (Mute: {MUTE_MODE}) ===")

    follow_up = False
    follow_count = 0
    while True:
        wait_seconds = COMMAND_WAIT_SECONDS
        if follow_up and follow_count < MAX_FOLLOW_UPS:
            wait_seconds = FOLLOW_UP_WAIT_SECONDS
            follow_count += 1
            print("[Listening for your answer (no wake word needed)...]")
            woken = True
            follow_up = False
        elif engine:
            follow_up = False
            follow_count = 0
            print("[Waiting for wake word...]")
            wait_for_wake(stream, engine, rms_threshold)
            print("[Wake word detected]")
            for _ in range(WAKE_COOLDOWN_CHUNKS):
                stream.read(CHUNK, exception_on_overflow=False)
            woken = True
        else:
            print("[Listening...]")
            woken = False

        frames = None
        for _attempt in range(2):
            frames = record_command(stream, rms_threshold,
                                    wait_seconds if woken else None)
            if frames is None:
                print("[No command heard]")
                break
            if len(frames) >= min_frames:
                break
            frames = None  # too short (probably the tail of the wake word), try once more

        if not frames:
            drain_stream(stream)
            continue

        t_rec_end = time.time()
        wav_buf = wav_buffer_from_frames(frames)

        t1 = time.time()
        online = brain_online()
        t_ping = time.time() - t1

        t2 = time.time()
        if online:
            mp3, action, follow_up = brain_process(wav_buf, woken)
        else:
            mp3, action = standalone_cloud_process(wav_buf, woken)
            follow_up = False
        t_proc = time.time() - t2

        if action and action not in ("none", "shutdown"):
            fire_light_action(action)
        if action == "shutdown":
            print("[Sova] shutting down the Pi")
            time.sleep(last_speak_seconds + 1)
            os.system("sudo shutdown now")
        if mp3:
            play_mp3(mp3)

        print(f"[Timing] ping {t_ping:.2f}s | processing {t_proc:.2f}s | "
              f"total since you stopped talking {time.time() - t_rec_end:.2f}s")
        if last_speak_seconds > 0:
            wait = SPEAK_TAIL_SECONDS if mp3 else last_speak_seconds + SPEAK_TAIL_SECONDS
            print(f"[Sova is speaking: mic off for {wait:.1f}s]")
            time.sleep(wait)
        drain_stream(stream)


if __name__ == "__main__":
    main()