# Sova: a DIY voice assistant on a Raspberry Pi Zero W

Sova is a voice assistant. A Raspberry Pi Zero W listens for a wake word,
and a laptop does the heavy lifting (speech recognition and a local language model).
It controls smart lights, my computer, and answers questions.

> Demo video: coming soon

## Architecture

- **Pi side:** captures audio from an I2S microphone, detects "Hey Sova" locally, records the
  command and sends it to the laptop. Falls back to a cloud mode (Google STT + Gemini) when the
  laptop is offline.
- **Laptop side:** a Flask server transcribes the audio with faster-whisper, handles commands with
  rules first (lights, weather, time, computer control) and uses a small local LLM (Ollama) only
  for conversation.
- **Security:** requests carry a shared secret token, and computer control uses a strict allowlist.

## Hardware

- Raspberry Pi Zero W
- I2S MEMS microphone
- MAX98357A I2S amplifier + speaker
- Meross smart light

## Setup

1. Laptop: install `flask faster-whisper ollama gtts numpy requests`, then run `ollama pull qwen2.5:1.5b`.
2. Create `C:\sova_private\sova_token.txt` containing a random secret.
3. Pi: install the dependencies in a virtualenv and create `sowa_secrets.py` (see `sowa_secrets.example.py`).
4. Run `python sowa_listener.py` on the laptop and `python3 sowa_pi.py` on the Pi.

## Roadmap

- [ ] Better on-device wake word
- [ ] Speaker output
- [ ] Google Calendar integration
- [ ] Physical owl body: servo head that turns toward the voice, round-display eyes, gripper feet

## What I learned

- Latency matters more than model size. Switching Whisper from medium to small cut the response
  time from about 6 s to 2.5 s, and rule-based light commands are faster and more reliable than
  asking a small LLM.
- Voice activity detection triggers on music, so I raised the noise threshold, required a longer
  speech streak and moved to a wake word.
- While the Pi waited for the server, the microphone buffer filled up and the next command was
  missed. Draining the buffer after each reply fixed it.
- The server accepted commands from anyone on the Wi-Fi, so I added a shared token and a firewall
  rule limited to the Pi.
- CUDA libraries, PyAV and pip itself broke at different points. I learned to read the traceback,
  find the failing layer and add safe fallbacks (GPU to CPU).