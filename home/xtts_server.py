#!/usr/bin/env python3
"""xtts_server.py — tiny HTTP speech server for the D&D display companion.

Drop this file into a folder whose Python environment has Coqui TTS (XTTS-v2)
and start it on the garage PC. The patched display companion asks it for audio
instead of Google's Gemini voices.

    XTTS_VOICES_DIR=voice_samples python3 xtts_server.py

Environment:
  XTTS_VOICES_DIR   folder of voice samples; each <Name>.wav/.mp3/.flac becomes a
                    cloned voice called <Name> (letters only, e.g. MyVoice.wav → "MyVoice").
                    Default: ./voice_samples
  XTTS_DEFAULT_VOICE  voice name to use when the request names none. Default: first sample.
  XTTS_PRESETS      "1" to also expose XTTS's built-in preset speakers (slower menu). Default: 0
  XTTS_LANG         language code for synthesis. Default: en
  XTTS_PORT         port. Default: 5002
  XTTS_MOCK         "1" to skip the model and return a test tone (for wiring tests).

Routes:
  GET  /health   → {"ok": true, "device": "cuda", "voices": [...], "default": "MyVoice"}
  GET  /voices   → {"voices": [...], "default": "MyVoice"}
  POST /tts      {"text": "...", "voice": "MyVoice"} → audio/wav (16-bit mono, 24 kHz)

The display's tts.py (patched) strips the WAV header and streams the PCM to the
browser exactly as it does for Gemini, so caching, speaker buttons and Auto
Narrate all keep working.
"""
from __future__ import annotations

import io
import math
import os
import re
import struct
import threading
import time
import wave
from pathlib import Path

from flask import Flask, Response, jsonify, request

VOICES_DIR = Path(os.environ.get("XTTS_VOICES_DIR", "voice_samples")).expanduser()
LANG = os.environ.get("XTTS_LANG", "en")
PORT = int(os.environ.get("XTTS_PORT", "5002"))
MOCK = os.environ.get("XTTS_MOCK", "0") == "1"
PRESETS = os.environ.get("XTTS_PRESETS", "0") == "1"
MAX_CHARS = 2000
SAMPLE_RATE = 24000  # XTTS-v2 native output rate; matches the display's player

app = Flask(__name__)
_lock = threading.Lock()          # one synthesis at a time on the GPU
_tts = None
_voices: dict[str, str | None] = {}   # name → sample path (None = preset speaker)
_default_voice = ""


def _voice_name(path: Path) -> str:
    """'my dm voice.wav' → 'Mydmvoice'. Letters only: the display only accepts [A-Za-z]+."""
    name = re.sub(r"[^A-Za-z]", "", path.stem)
    return (name[:1].upper() + name[1:]) if name else "Voice"


def _scan_voices() -> None:
    global _default_voice
    _voices.clear()
    if VOICES_DIR.is_dir():
        for f in sorted(VOICES_DIR.iterdir()):
            if f.suffix.lower() in (".wav", ".mp3", ".flac", ".ogg", ".m4a"):
                _voices[_voice_name(f)] = str(f)
    if PRESETS and _tts is not None:
        for s in (getattr(_tts, "speakers", None) or []):
            _voices.setdefault(re.sub(r"[^A-Za-z]", "", s), None) if False else None
            _voices[re.sub(r"[^A-Za-z]", "", s) or "Preset"] = None
    env_default = re.sub(r"[^A-Za-z]", "", os.environ.get("XTTS_DEFAULT_VOICE", ""))
    if env_default and env_default in _voices:
        _default_voice = env_default
    elif _voices:
        _default_voice = next(iter(_voices))
    else:
        _default_voice = ""


def _load_model():
    global _tts
    if MOCK or _tts is not None:
        return
    import torch
    from TTS.api import TTS  # coqui TTS
    device = "cuda" if torch.cuda.is_available() else "cpu"
    print(f"Loading XTTS-v2 on {device} …", flush=True)
    _tts = TTS("tts_models/multilingual/multi-dataset/xtts_v2").to(device)
    print("XTTS-v2 ready.", flush=True)
    if device == "cpu":
        print("WARNING: no GPU — cloned-voice synthesis will take 30–90 s per block.", flush=True)


def _device() -> str:
    if MOCK:
        return "mock"
    try:
        import torch
        return "cuda" if torch.cuda.is_available() else "cpu"
    except Exception:
        return "unknown"


def _to_wav(samples, rate: int) -> bytes:
    """List/array of floats in [-1, 1] → 16-bit mono WAV bytes."""
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        frames = bytearray()
        for s in samples:
            v = max(-1.0, min(1.0, float(s)))
            frames += struct.pack("<h", int(v * 32767))
        w.writeframes(bytes(frames))
    return buf.getvalue()


def _mock_tone(text: str) -> bytes:
    """A short two-note chime whose length scales with the text — tests the pipeline."""
    seconds = min(6.0, 0.6 + len(text) / 60.0)
    n = int(SAMPLE_RATE * seconds)
    out = []
    for i in range(n):
        t = i / SAMPLE_RATE
        f = 440.0 if (i // (SAMPLE_RATE // 2)) % 2 == 0 else 554.0
        env = min(1.0, t * 8) * min(1.0, (seconds - t) * 8)
        out.append(0.3 * env * math.sin(2 * math.pi * f * t))
    return _to_wav(out, SAMPLE_RATE)


def _synthesize(text: str, voice: str) -> bytes:
    if MOCK:
        return _mock_tone(text)
    _load_model()
    sample = _voices.get(voice)
    rate = getattr(getattr(_tts, "synthesizer", None), "output_sample_rate", SAMPLE_RATE)
    with _lock:
        t0 = time.time()
        if sample:
            wav = _tts.tts(text=text, speaker_wav=sample, language=LANG)
        else:
            wav = _tts.tts(text=text, speaker=voice, language=LANG)
        print(f"synth {len(text)} chars as {voice} in {time.time() - t0:.1f}s", flush=True)
    return _to_wav(wav, rate)


@app.get("/health")
def health():
    return jsonify(ok=True, device=_device(), voices=list(_voices), default=_default_voice,
                   mock=MOCK, lang=LANG)


@app.get("/voices")
def voices():
    _scan_voices()  # pick up newly dropped samples without a restart
    return jsonify(voices=list(_voices), default=_default_voice)


@app.post("/tts")
def tts():
    data = request.get_json(silent=True) or {}
    text = (data.get("text") or "").strip()
    voice = re.sub(r"[^A-Za-z]", "", data.get("voice") or "") or _default_voice
    if not text:
        return "empty text", 400
    if voice not in _voices and not MOCK:
        voice = _default_voice
        if not voice:
            return "no voices configured — put a <Name>.wav in XTTS_VOICES_DIR", 503
    text = text[:MAX_CHARS]
    try:
        wav = _synthesize(text, voice)
    except Exception as e:  # noqa: BLE001 — report upstream failure to the display
        return f"synthesis failed: {e}", 502
    return Response(wav, mimetype="audio/wav",
                    headers={"X-Audio-Voice": voice, "Cache-Control": "no-store"})


if __name__ == "__main__":
    _scan_voices()
    print(f"voices dir: {VOICES_DIR.resolve()}  voices: {list(_voices) or '(none)'}  default: {_default_voice or '(none)'}")
    if not MOCK:
        _load_model()      # load up front so the first narration block is not slow
        _scan_voices()     # presets need the model
    print(f"XTTS speech server on http://0.0.0.0:{PORT}  (mock={MOCK})", flush=True)
    app.run(host="0.0.0.0", port=PORT, debug=False, threaded=True)
