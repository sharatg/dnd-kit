#!/usr/bin/env python3
"""qwen_tts_server.py: Qwen3-TTS speech server with the same interface as xtts_server.py.

The display can switch between XTTS and Qwen3-TTS by changing one URL (port 5002 vs 5003).

    cd ~/Dev/qwen3-tts && ./venv/bin/python qwen_tts_server.py

Runs on faster-qwen3-tts (CUDA graphs): about 3x faster than real time on an RTX 4070
with the 1.7B model. Needs transformers 5.15.x in the venv.

Environment:
  QWEN_TTS_MODEL      model folder or Hugging Face id. Default: ./Qwen3-TTS-12Hz-1.7B-Base
  QWEN_TTS_REFS       folder of reference clips: <name>.wav plus <name>.txt (its exact transcript).
                      Default: ./refs. Best results: 5-15 s of clean speech.
  QWEN_TTS_VOICES     extra folder of samples without transcripts (e.g. the XTTS voice_samples);
                      these clone from the voice timbre only (slightly lower quality). Optional.
  QWEN_TTS_PORT       port. Default: 5003
  QWEN_TTS_DEFAULT    default voice name.
  QWEN_TTS_LANG       language. Default: English

Routes (same as xtts_server.py):
  GET  /health  -> {"ok": true, "device": "cuda", "voices": [...], "default": "..."}
  GET  /voices  -> {"voices": [...], "default": "..."}
  POST /tts     {"text": "...", "voice": "Louis"} -> audio/wav (16-bit mono, 24 kHz)
"""
from __future__ import annotations

import io
import os
import re
import threading
import time
import wave
from pathlib import Path

import numpy as np
from flask import Flask, Response, jsonify, request

HERE = Path(__file__).resolve().parent
MODEL = os.environ.get("QWEN_TTS_MODEL", str(HERE / "Qwen3-TTS-12Hz-1.7B-Base"))
REFS = Path(os.environ.get("QWEN_TTS_REFS", HERE / "refs")).expanduser()
EXTRA = os.environ.get("QWEN_TTS_VOICES", "")
PORT = int(os.environ.get("QWEN_TTS_PORT", "5003"))
LANG = os.environ.get("QWEN_TTS_LANG", "English")
OUT_RATE = 24000          # what the display's player expects
MAX_CHARS = 1200

app = Flask(__name__)
_lock = threading.Lock()
_model = None
_voices: dict[str, dict] = {}      # Name -> {"audio": path, "text": transcript or None}
_prompts: dict[str, object] = {}   # Name -> cached voice-clone prompt
_default = ""


def _name(path: Path) -> str:
    return re.sub(r"[^A-Za-z]", "", path.stem).capitalize() or "Voice"


def _scan() -> None:
    global _default
    found: dict[str, dict] = {}
    if EXTRA and Path(EXTRA).expanduser().is_dir():
        for f in sorted(Path(EXTRA).expanduser().iterdir()):
            if f.suffix.lower() in (".wav", ".mp3", ".flac", ".ogg", ".m4a"):
                found[_name(f)] = {"audio": str(f), "text": None}
    if REFS.is_dir():                       # transcribed clips win over timbre-only samples
        for f in sorted(REFS.iterdir()):
            if f.suffix.lower() in (".wav", ".mp3", ".flac"):
                txt = f.with_suffix(".txt")
                found[_name(f)] = {"audio": str(f), "text": txt.read_text().strip() if txt.exists() else None}
    if found != _voices:
        _voices.clear()
        _voices.update(found)
        _prompts.clear()
    want = os.environ.get("QWEN_TTS_DEFAULT", "")
    _default = want if want in _voices else (next(iter(_voices)) if _voices else "")


def _load():
    global _model
    if _model is None:
        import torch
        from faster_qwen3_tts import FasterQwen3TTS
        t0 = time.time()
        _model = FasterQwen3TTS.from_pretrained(MODEL, device="cuda", dtype=torch.bfloat16,
                                                attn_implementation="sdpa", max_seq_len=2048)
        v = _voices.get(_default)
        if v:      # first call captures the CUDA graphs; do it now, not on the first story line
            _model.generate_voice_clone(text="Ready.", language=LANG, ref_audio=v["audio"],
                                        ref_text=v["text"] or "", xvec_only=v["text"] is None)
        print(f"Qwen3-TTS (faster) loaded from {MODEL} in {time.time() - t0:.1f}s", flush=True)
    return _model


def _generate(text: str, voice: str):
    v = _voices[voice]
    return _load().generate_voice_clone(text=text, language=LANG, ref_audio=v["audio"],
                                        ref_text=v["text"] or "", xvec_only=v["text"] is None)


def _to_wav(samples, rate: int) -> bytes:
    a = np.asarray(samples, dtype=np.float32).reshape(-1)
    if rate != OUT_RATE and len(a):
        n = int(round(len(a) * OUT_RATE / rate))
        a = np.interp(np.linspace(0, len(a) - 1, n), np.arange(len(a)), a).astype(np.float32)
    pcm = (np.clip(a, -1.0, 1.0) * 32767).astype("<i2").tobytes()
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(OUT_RATE)
        w.writeframes(pcm)
    return buf.getvalue()


def _device() -> str:
    try:
        import torch
        return "cuda" if torch.cuda.is_available() else "cpu"
    except Exception:
        return "unknown"


@app.get("/health")
def health():
    return jsonify(ok=True, device=_device(), voices=list(_voices), default=_default,
                   engine="qwen3-tts", model=Path(MODEL).name, lang=LANG)


@app.get("/voices")
def voices():
    _scan()
    return jsonify(voices=list(_voices), default=_default)


@app.post("/tts")
def tts():
    data = request.get_json(silent=True) or {}
    text = (data.get("text") or "").strip()[:MAX_CHARS]
    voice = re.sub(r"[^A-Za-z]", "", data.get("voice") or "").capitalize() or _default
    if not text:
        return "empty text", 400
    if voice not in _voices:
        voice = _default
        if not voice:
            return "no voices configured; put <name>.wav and <name>.txt in the refs folder", 503
    try:
        with _lock:
            t0 = time.time()
            wavs, sr = _generate(text, voice)
            print(f"synth {len(text)} chars as {voice} in {time.time() - t0:.1f}s", flush=True)
        wav = _to_wav(wavs[0], sr)
    except Exception as e:  # noqa: BLE001 - report upstream failure to the display
        return f"synthesis failed: {e}", 502
    return Response(wav, mimetype="audio/wav", headers={"X-Audio-Voice": voice, "Cache-Control": "no-store"})


if __name__ == "__main__":
    _scan()
    print(f"refs: {REFS}  voices: {list(_voices) or '(none)'}  default: {_default or '(none)'}", flush=True)
    _load()                    # load up front so the first line isn't slow
    print(f"Qwen3-TTS speech server on http://0.0.0.0:{PORT}", flush=True)
    app.run(host="0.0.0.0", port=PORT, debug=False, threaded=True)
