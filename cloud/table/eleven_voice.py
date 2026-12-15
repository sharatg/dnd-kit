#!/usr/bin/env python3
"""ElevenLabs voice engine for the table: reads the story aloud with a voice from the owner's
ElevenLabs account. Standard library only.

The key is the one saved in the game console. It stays on this computer: browsers talk
only to the display, and the display talks to ElevenLabs.

    python3 eleven_voice.py --voices         list the voices this key can use
    python3 eleven_voice.py --test [VOICE]   say a line into /tmp/eleven-test.wav

Environment: ELEVENLABS_URL (for tests)
"""
from __future__ import annotations

import json
import os
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

BASE = os.environ.get("ELEVENLABS_URL", "https://api.elevenlabs.io").rstrip("/")
RATE = 24000
# Model id -> (label for the console, estimated dollars per 1,000 characters, most characters per call)
MODELS = {
    "eleven_flash_v2_5": ("Flash: fast and cheapest", 0.05, 4000),
    "eleven_turbo_v2_5": ("Turbo: fast, a little richer than Flash", 0.05, 4000),
    "eleven_multilingual_v2": ("Multilingual v2: richer", 0.10, 4000),
    "eleven_v3": ("v3: most expressive, slower", 0.10, 2900),
}
DEFAULT_MODEL = "eleven_flash_v2_5"
DATA = os.path.realpath(os.environ.get("DND_CAMPAIGN_ROOT", os.path.expanduser("~/.claude/dnd")))
RT = os.path.realpath(os.environ.get("DND_RUNTIME_DIR", "").strip() or os.path.join(DATA, ".runtime"))
SPEND = os.path.join(RT, "openai_spend.jsonl")      # one spend log for every paid service, so the caps see it


class VoiceError(Exception):
    """status is the HTTP code for the page: 502 = try again, 422 = skip this line, 503 = not set up."""

    def __init__(self, msg: str, status: int = 502, out_of_credits: bool = False):
        super().__init__(msg)
        self.status = status
        self.out_of_credits = out_of_credits      # the narrator may hand over to OpenAI


def api_key() -> str:
    try:
        with open(os.path.join(RT, "table_secrets.json"), encoding="utf-8") as f:
            return str(json.load(f).get("elevenlabs_api_key", "")).strip()
    except Exception:
        return os.environ.get("ELEVENLABS_API_KEY", "").strip()


def clean_name(n: str) -> str:
    """Voice names travel in comma-separated lists and menus: keep them plain."""
    return " ".join(str(n).replace(",", " ").split())[:60]


def is_id(v: str) -> bool:
    """A voice ID straight from the ElevenLabs voice library (20 letters and digits)."""
    return len(v or "") == 20 and v.isalnum()


_voices = {"at": 0.0, "key": "", "map": {}}
_lock = threading.Lock()


def voices(refresh: bool = False) -> dict:
    """{name: voice_id} for every voice this key can use (premade and the owner's own). Cached 10 minutes."""
    k = api_key()
    if not k:
        return {}
    with _lock:
        if not refresh and _voices["key"] == k and time.time() - _voices["at"] < (600 if _voices["map"] else 60):
            return dict(_voices["map"])
    req = urllib.request.Request(BASE + "/v1/voices", headers={"xi-api-key": k})
    try:
        with urllib.request.urlopen(req, timeout=15) as r:
            data = json.loads(r.read().decode("utf-8"))
    except Exception as e:
        print("elevenlabs: couldn't list voices:", str(e)[:200], file=sys.stderr, flush=True)
        with _lock:
            if _voices["key"] != k:
                _voices.update(at=time.time(), key=k, map={})
            return dict(_voices["map"]) if _voices["key"] == k else {}
    out = {}
    for v in data.get("voices") or []:
        n, i = clean_name(v.get("name", "")), v.get("voice_id", "")
        if n and i and n not in out:
            out[n] = i
    with _lock:
        _voices.update(at=time.time(), key=k, map=out)
    return dict(out)


def default_voice() -> str:
    vs = voices()
    for pick in ("George", "Brian", "Daniel", "Adam"):      # warm storytellers among the premade voices
        if pick in vs:
            return pick
    return sorted(vs)[0] if vs else ""


def record(chars: int, model: str) -> None:
    usd = chars / 1000 * MODELS.get(model, ("", 0.10, 0))[1]
    try:
        os.makedirs(RT, exist_ok=True)
        with open(SPEND, "a", encoding="utf-8") as f:
            f.write(json.dumps({"at": int(time.time()), "kind": "voice", "model": model, "usd": round(usd, 5),
                                "service": "elevenlabs", "chars": chars}) + "\n")
    except OSError:
        pass


def friendly(code: int, body: str) -> VoiceError:
    try:
        d = json.loads(body).get("detail")
        status, msg = (d.get("status", ""), d.get("message", "")) if isinstance(d, dict) else ("", str(d or ""))
    except Exception:
        status, msg = "", body[:200]
    if status == "quota_exceeded":
        return VoiceError("ElevenLabs: the account is out of credits for this month. Add credits, or switch the narrator in the console.", 503, True)
    if code == 401 or status in ("invalid_api_key", "missing_permissions"):
        return VoiceError("ElevenLabs refused the key (" + (status or "401") + "). Check it in the console, and that it may use Text to Speech and Voices.", 503)
    if code == 402:
        return VoiceError("ElevenLabs: this needs a paid plan (" + (msg or status)[:160] + "). Pick one of the standard voices, or upgrade the account.", 503)
    if code == 429:
        return VoiceError("ElevenLabs is busy (too many requests at once). Trying again.", 502)
    if code in (400, 422):
        return VoiceError("ElevenLabs couldn't read this line: " + (msg or status)[:200], 422)
    return VoiceError(f"ElevenLabs error {code}: " + (msg or status or body)[:200], 502)


def speak(text: str, voice: str = "", model: str = "", timeout: float = 60) -> bytes:
    """24 kHz 16-bit mono PCM of exactly this text. Raises VoiceError."""
    text = " ".join((text or "").split())
    if not text:
        raise VoiceError("nothing to say", 422)
    k = api_key()
    if not k:
        raise VoiceError("No ElevenLabs key saved. Add it in the console, under Pictures and voices.", 503)
    model = model if model in MODELS else DEFAULT_MODEL
    text = text[:MODELS[model][2]]
    vs = voices()
    vid = vs.get(voice) or (voice if is_id(voice) else "") or vs.get(default_voice()) or ""
    if not vid:
        raise VoiceError("ElevenLabs has no voices for this key (or couldn't be reached).", 503)
    body = {"text": text, "model_id": model}
    if model != "eleven_v3":
        body["voice_settings"] = {"stability": 0.45, "similarity_boost": 0.8, "style": 0.25, "use_speaker_boost": True}
    timed = _speak_timed(text, vid, body, k, timeout)   # the same audio with the time of every character
    if timed:
        record(len(text), model)
        return timed
    url = BASE + "/v1/text-to-speech/" + urllib.parse.quote(vid) + "?output_format=pcm_24000"
    req = urllib.request.Request(url, data=json.dumps(body).encode("utf-8"), method="POST",
                                 headers={"xi-api-key": k, "Content-Type": "application/json", "Accept": "audio/pcm"})
    for attempt in range(2):
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r:
                pcm = r.read()
            break
        except urllib.error.HTTPError as e:
            err = friendly(e.code, e.read().decode("utf-8", "replace")[:600])
            if e.code == 429 and attempt == 0:
                time.sleep(1.5)
                continue
            raise err
        except (OSError, ValueError) as e:
            if attempt == 0:
                continue
            raise VoiceError("ElevenLabs unreachable: " + str(e)[:200])
    if len(pcm) < 1000:
        raise VoiceError("ElevenLabs returned no audio", 422)
    if len(pcm) % 2:
        pcm = pcm[:-1]
    record(len(text), model)
    return pcm


_TIMES: dict = {}                                     # spoken text -> (characters, start time of each in seconds)


def _speak_timed(text: str, vid: str, body: dict, key: str, timeout: float) -> bytes:
    """The clip from the with-timestamps endpoint, remembering when each character is spoken, so the battle map can
    land an effect on a word. Any problem returns b"" and the caller makes the clip the plain way."""
    try:
        url = BASE + "/v1/text-to-speech/" + urllib.parse.quote(vid) + "/with-timestamps?output_format=pcm_24000"
        req = urllib.request.Request(url, data=json.dumps(body).encode("utf-8"), method="POST",
                                     headers={"xi-api-key": key, "Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=timeout) as r:
            j = json.loads(r.read().decode("utf-8"))
        import base64
        pcm = base64.b64decode(j["audio_base64"])
        al = j.get("alignment") or j.get("normalized_alignment") or {}
        chars, starts = al.get("characters") or [], al.get("character_start_times_seconds") or []
        if len(pcm) < 1000:
            return b""
        if chars and len(chars) == len(starts):
            if len(_TIMES) > 300:
                _TIMES.clear()
            _TIMES[text] = ("".join(chars).lower(), [float(x) for x in starts])
        return pcm[:-1] if len(pcm) % 2 else pcm
    except Exception:
        return b""


def word_time(text: str, word: str):
    """Seconds into the clip of `text` at which `word` starts, or None when this clip has no timings."""
    t = _TIMES.get(" ".join((text or "").split()))
    if not t:
        return None
    i = t[0].find((word or "").lower())
    return t[1][i] if 0 <= i < len(t[1]) else None


def _load_env_file(path: str = ".env") -> None:
    """For trying it out on this computer: take ELEVENLABS_API_KEY from a .env file, without showing it."""
    try:
        for line in open(path, encoding="utf-8"):
            k, _, v = line.strip().partition("=")
            if k.strip() == "ELEVENLABS_API_KEY" and v.strip() and not os.environ.get(k.strip()):
                os.environ["ELEVENLABS_API_KEY"] = v.strip().strip('"').strip("'")
    except OSError:
        pass


if __name__ == "__main__":
    _load_env_file()
    if "--voices" in sys.argv:
        for n, i in sorted(voices(True).items()):
            print(f"{n:30} {i}")
    elif "--test" in sys.argv:
        rest = [a for a in sys.argv[1:] if not a.startswith("--")]
        opt = {a.split("=", 1)[0]: a.split("=", 1)[1] for a in sys.argv[1:] if a.startswith("--") and "=" in a}
        text = open(opt["--text-file"], encoding="utf-8").read() if "--text-file" in opt else \
            "The well breathes cold up into the sunrise. Everyone looks to you. Erectus, do you go first?"
        pcm = speak(text, rest[0] if rest else "", opt.get("--model", ""))
        out = opt.get("--out", "/tmp/eleven-test.wav")
        import wave
        with wave.open(out, "wb") as w:
            w.setnchannels(1); w.setsampwidth(2); w.setframerate(RATE); w.writeframes(pcm)
        print(f"{len(pcm) / RATE / 2:.1f} s of audio in {out} ({len(text)} characters)")
    else:
        print(__doc__)
