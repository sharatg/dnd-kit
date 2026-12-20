#!/usr/bin/env python3
"""patch_display.py — reapplyable mods for the claude-dnd display companion.

Adds these to the installed `dm` plugin's display (always rebuilt from the
stock .orig files, so re-running after editing this kit is safe):
  1. A local speech backend: when DND_TTS_BACKEND=xtts (env or config file), the
     narrator audio comes from xtts_server.py (your cloned voice) instead of Gemini.
     Voice names in the page's dropdown come from the server.
  2. Hold-to-talk 🎤 on the Move tab: hold, speak, let go; sent after a 3 s
     countdown. Needs HTTPS on the LAN: start the display with --lan --tls
     (TLS mode also serves plain HTTP on :5080 for the TV).
  3. A "What can I do?" panel on the Roll tab (skills, attacks, spells, moves,
     saves from the character sheet), plus fixes: ?char= links really send as
     that character, auto-narration queue, TV scrolling, readable tabs, etc.

Usage:
  python3 patch_display.py                 # apply (idempotent; keeps .orig backups)
  python3 patch_display.py --check         # report patched / unpatched, change nothing
  python3 patch_display.py --revert        # restore the .orig files
  python3 patch_display.py --configure http://192.168.0.50:5002 [--voice MyVoice]
                                           # write ~/.config/claude-dnd/tts-backend.json

Run it again after `/plugin update dm` — an update overwrites the plugin files.
"""
from __future__ import annotations

import argparse
import glob
import json
import os
import shutil
import sys
from pathlib import Path

MARK = "DND-MODS"
CONF = Path.home() / ".config" / "claude-dnd" / "tts-backend.json"


def display_dir() -> Path:
    env = os.environ.get("DND_DISPLAY_DIR")
    if env:
        return Path(env)
    hits = sorted(glob.glob(str(Path.home() / ".claude/plugins/cache/neural-initiative/dm/*/skills/dnd/display")))
    if not hits:
        sys.exit("display dir not found — is the dm plugin installed? (or set DND_DISPLAY_DIR)")
    return Path(hits[-1])  # highest version


# ── Patch 1: tts.py — append a backend override block ───────────────────────
TTS_APPEND = f'''

# ── {MARK}: local XTTS backend (added by patch_display.py) ──────────────────
# Active when DND_TTS_BACKEND=xtts (env) or ~/.config/claude-dnd/tts-backend.json
# has {{"backend": "xtts", "url": "http://host:5002"}}. Everything above stays as
# the Gemini path; this block redefines the public names the server imports.
def _mods_conf() -> dict:
    conf = {{}}
    try:
        p = Path.home() / ".config" / "claude-dnd" / "tts-backend.json"
        if p.exists():
            conf = json.loads(p.read_text(encoding="utf-8")) or {{}}
    except Exception:
        conf = {{}}
    for k, env in (("backend", "DND_TTS_BACKEND"), ("url", "DND_TTS_URL"), ("voice", "DND_TTS_VOICE")):
        v = os.environ.get(env)
        if v and v.strip():
            conf[k] = v.strip()
    return conf


_MODS = _mods_conf()
if _MODS.get("backend", "").lower() == "xtts":
    XTTS_URL = _MODS.get("url", "http://localhost:5002").rstrip("/")
    XTTS_MODEL = "xtts-v2"
    DEFAULT_TIMEOUT = 180.0   # cloned-voice synthesis can take a while on a slow GPU

    def _xtts_voices() -> tuple[frozenset, str]:
        try:
            with urllib.request.urlopen(f"{{XTTS_URL}}/voices", timeout=5) as r:
                d = json.loads(r.read().decode("utf-8"))
            names = [v for v in d.get("voices", []) if v.isalpha()]
            default = d.get("default") or (names[0] if names else "")
            if names:
                return frozenset(names), default
        except Exception:
            pass
        fallback = _MODS.get("voice") or "Narrator"
        return frozenset({{fallback}}), fallback

    VALID_VOICES, DEFAULT_VOICE = _xtts_voices()
    if _MODS.get("voice") in VALID_VOICES:
        DEFAULT_VOICE = _MODS["voice"]

    def key_source() -> str:                      # noqa: F811
        return f"xtts:{{XTTS_URL}}"

    def _wav_to_pcm24k(wav: bytes) -> bytes:
        import io, wave as _wave
        with _wave.open(io.BytesIO(wav), "rb") as w:
            ch, width, rate = w.getnchannels(), w.getsampwidth(), w.getframerate()
            frames = w.readframes(w.getnframes())
        if width != 2:
            raise TtsError(f"xtts: expected 16-bit audio, got {{width * 8}}-bit")
        if ch == 2:   # downmix by taking the left channel
            frames = b"".join(frames[i:i + 2] for i in range(0, len(frames), 4))
        if rate != 24000:
            # crude nearest-sample resample; XTTS is 24 kHz natively so this rarely runs
            import array
            src = array.array("h", frames)
            n = int(len(src) * 24000 / rate)
            frames = array.array("h", (src[min(len(src) - 1, int(i * rate / 24000))] for i in range(n))).tobytes()
        return frames

    def synthesize_strict(text: str, voice: str = DEFAULT_VOICE, timeout: float = DEFAULT_TIMEOUT,  # noqa: F811
                          use_cache: bool = True) -> bytes:
        text = (text or "").strip()
        if not text:
            raise TtsError("empty text")
        if len(text) > MAX_TEXT_CHARS:
            text = text[:MAX_TEXT_CHARS]
        if voice not in VALID_VOICES:
            voice = DEFAULT_VOICE
        key_hash = cache_key(voice, text, model=XTTS_MODEL)
        cached = cache_get(key_hash) if use_cache else None
        if cached is not None:
            return cached
        req = urllib.request.Request(f"{{XTTS_URL}}/tts", data=json.dumps({{"text": text, "voice": voice}}).encode("utf-8"),
                                     headers={{"Content-Type": "application/json"}}, method="POST")
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                raw = resp.read()
        except urllib.error.HTTPError as e:
            raise TtsError(f"xtts http {{e.code}}: {{e.read()[:200].decode('utf-8', 'replace')}}") from e
        except urllib.error.URLError as e:
            raise TtsError(f"xtts unreachable at {{XTTS_URL}}: {{e.reason}}") from e
        pcm = _wav_to_pcm24k(raw)
        if not pcm:
            raise TtsError("xtts: empty audio")
        cache_put(key_hash, pcm)
        return pcm

    def synthesize(text: str, voice: str = DEFAULT_VOICE):   # noqa: F811
        try:
            return synthesize_strict(text, voice)
        except TtsError:
            return None

# Voice engine: "local" (everything above) or "openai" (openai_voice.py). Switched live from
# the console, so the public names look the engine up on every use.
_LOCAL_VOICES, _LOCAL_DEFAULT = VALID_VOICES, DEFAULT_VOICE
_local_strict, _local_key_source = synthesize_strict, key_source
_ENGINE_FILE = Path.home() / ".config" / "claude-dnd" / "voice-engine.json"
try:
    import openai_voice as _oai
except Exception as _e:
    _oai = None
    print("  (OpenAI voice unavailable:", _e, ")")
try:
    import eleven_voice as _el
except Exception as _e:
    _el = None
    print("  (ElevenLabs voice unavailable:", _e, ")")


def _load_engine() -> dict:
    try:
        d = json.loads(_ENGINE_FILE.read_text(encoding="utf-8"))
        return {{"engine": d.get("engine", "local"), "openai_voice": d.get("openai_voice", ""),
                "eleven_voice": d.get("eleven_voice", ""), "eleven_model": d.get("eleven_model", "")}}
    except Exception:
        return {{"engine": os.environ.get("DND_VOICE_ENGINE", "local"), "openai_voice": "", "eleven_voice": "", "eleven_model": ""}}


_ENGINE = _load_engine()


def engine() -> str:
    if _ENGINE["engine"] == "openai" and _oai is not None:
        return "openai"
    if _ENGINE["engine"] == "elevenlabs" and _el is not None:
        return "elevenlabs"
    return "local"


def has_local() -> bool:
    """Is a voice server on this machine (or the Gemini key) set up at all?"""
    return _MODS.get("backend", "").lower() == "xtts" or _local_key_source() != "unset"


def set_engine(name: str, openai_voice: str = "", eleven_voice: str = "", eleven_model: str = "") -> None:
    global _LOCAL_VOICES, _LOCAL_DEFAULT
    if name in ("local", "openai", "elevenlabs"):
        _ENGINE["engine"] = name
    if _oai is not None and openai_voice in _oai.VOICES:
        _ENGINE["openai_voice"] = openai_voice
    if _el is not None and eleven_voice:
        _ENGINE["eleven_voice"] = eleven_voice
    if _el is not None and eleven_model in _el.MODELS:
        _ENGINE["eleven_model"] = eleven_model
    if name == "local" and "_xtts_voices" in globals():
        v, d = _xtts_voices()                       # the server may have started since we did
        if len(v) > 1 or v != _LOCAL_VOICES:
            _LOCAL_VOICES = v
            if _LOCAL_DEFAULT not in v:
                _LOCAL_DEFAULT = d
    try:
        _ENGINE_FILE.parent.mkdir(parents=True, exist_ok=True)
        _ENGINE_FILE.write_text(json.dumps(_ENGINE) + "\\n", encoding="utf-8")
    except OSError:
        pass


def voices_now() -> frozenset:
    if engine() == "openai":
        return frozenset(_oai.VOICES)
    if engine() == "elevenlabs":
        return frozenset(_el.voices())
    return _LOCAL_VOICES


def default_now() -> str:
    if engine() == "openai":
        return _ENGINE["openai_voice"] or _oai.DEFAULT_VOICE
    if engine() == "elevenlabs":
        v = _ENGINE["eleven_voice"]
        return v if v in _el.voices() else _el.default_voice()
    return _LOCAL_DEFAULT


class _LiveVoices:
    def __contains__(self, v): return v in voices_now()
    def __iter__(self): return iter(sorted(voices_now()))
    def __len__(self): return len(voices_now())


VALID_VOICES = _LiveVoices()


def __getattr__(name):
    if name == "DEFAULT_VOICE":
        return default_now()
    raise AttributeError(name)


def key_source() -> str:                          # noqa: F811
    if engine() == "openai":
        return "openai" if _oai.api_key() else "unset"
    if engine() == "elevenlabs":
        return "elevenlabs" if _el.api_key() else "unset"
    return _local_key_source()


def synthesize_strict(text: str, voice: str = "", timeout: float = DEFAULT_TIMEOUT, use_cache: bool = True) -> bytes:  # noqa: F811
    voice = voice if voice in voices_now() else default_now()
    eng = engine()
    if eng == "local":
        return _local_strict(text, voice, timeout, use_cache)
    text = (text or "").strip()[:MAX_TEXT_CHARS]
    if not text:
        raise TtsError("empty text")
    if eng == "elevenlabs" and fallback_now():
        return _openai_stand_in(text, use_cache)
    mod = _oai if eng == "openai" else _el
    model = _oai.VOICE_MODEL if eng == "openai" else (_ENGINE["eleven_model"] or _el.DEFAULT_MODEL)
    k = cache_key(voice, text, model=model)
    hit = cache_get(k) if use_cache else None
    if hit is not None:
        return hit
    try:
        pcm = _oai.speak(text, voice) if eng == "openai" else _el.speak(text, voice, model, timeout=max(timeout, 60))
    except mod.VoiceError as e:
        if eng == "elevenlabs" and getattr(e, "out_of_credits", False) and _openai_ready():
            _FALLBACK["until"] = _time.time() + FALLBACK_SECS
            print("  (narrator: ElevenLabs is out of credits; OpenAI reads the story for now)")
            return _openai_stand_in(text, use_cache)
        err = TtsError(str(e))
        err.status = e.status
        raise err from e
    cache_put(k, pcm)
    return pcm


# ElevenLabs out of credits: OpenAI reads instead, and ElevenLabs is tried again after a while
# (credits may have been added). Only for running out, never for a bad key or a refused line.
import time as _time
FALLBACK_SECS = float(os.environ.get("DND_VOICE_FALLBACK_SECS") or 1800)
_FALLBACK = {{"until": 0.0}}


def _openai_ready() -> bool:
    return _oai is not None and bool(_oai.api_key())


def fallback_now() -> bool:
    """Is OpenAI standing in for ElevenLabs right now?"""
    return engine() == "elevenlabs" and _FALLBACK["until"] > _time.time() and _openai_ready()


def _openai_stand_in(text: str, use_cache: bool) -> bytes:
    voice = _ENGINE["openai_voice"] if _ENGINE["openai_voice"] in _oai.VOICES else _oai.DEFAULT_VOICE
    k = cache_key(voice, text, model=_oai.VOICE_MODEL)
    hit = cache_get(k) if use_cache else None
    if hit is not None:
        return hit
    try:
        pcm = _oai.speak(text, voice)
    except _oai.VoiceError as e:
        err = TtsError("ElevenLabs is out of credits, and OpenAI couldn't stand in: " + str(e))
        err.status = e.status
        raise err from e
    cache_put(k, pcm)
    return pcm


def synthesize(text: str, voice: str = ""):       # noqa: F811
    try:
        return synthesize_strict(text, voice)
    except TtsError:
        return None


del DEFAULT_VOICE          # now answered by __getattr__
# ── end {MARK} ───────────────────────────────────────────────────────────────
'''

# the line can't be spoken (422) is different from try-again (502)
APP_TTSERR_OLD = '''        return f"TTS upstream: {e}", 502'''
APP_TTSERR_NEW = f'''        return f"TTS upstream: {{e}}", getattr(e, "status", 502)   # {MARK}-ENGINE'''

# New campaign: players join under their own names before their hero exists, and must be able
# to talk to the DM even after somebody else's hero has been made.
APP_CHAROK_OLD = '''    if known and name not in known and name != "Everybody":'''
APP_CHAROK_NEW = f'''    if known and name not in known and name != "Everybody" \\
            and name not in getattr(app, "dnd_player_names", lambda: ())():   # {MARK}-PLAYERS'''

# The stock cert server publishes the whole runtime folder, including the OpenAI key, the TLS
# private key and the console token. Serve a folder holding only the certificate.
CERTSRV_OLD = '''  python3 -m http.server 8080 --directory "$RT" > /dev/null 2>&1 &'''
CERTSRV_NEW = f'''  mkdir -p "$RT/public-cert" && cp "$RT/cert.pem" "$RT/public-cert/cert.pem"   # {MARK}-CERTONLY
  python3 -m http.server 8080 --directory "$RT/public-cert" > /dev/null 2>&1 &'''

# ── Patch 2: dnd-display-app.py — pass the voice list to the template ───────
APP_OLD = '''        narrator_voice=_read_narrator_voice(),
        tts_available=(_tts is not None),
    )'''
APP_NEW = f'''        narrator_voice=_read_narrator_voice(),
        tts_available=(_tts is not None),
        tts_voices=(",".join(sorted(_tts.VALID_VOICES)) if _tts is not None else ""),  # {MARK}
    )'''

# ── Patch 3: index.html — voice list from server + mic button ───────────────
HTML_META_OLD = '''<meta name="tts-available" content="{{ '1' if tts_available else '0' }}">'''
HTML_META_NEW = HTML_META_OLD + f'''
<meta name="tts-voices" content="{{{{ tts_voices }}}}"><!-- {MARK} -->'''

HTML_VOICES_OLD = '''const _TTS_VOICES_MALE   = ['Charon', 'Enceladus', 'Fenrir', 'Umbriel'];
const _TTS_VOICES_FEMALE = ['Aoede', 'Gacrux', 'Kore', 'Vindemiatrix', 'Zephyr'];'''
HTML_VOICES_NEW = f'''// {MARK}: the server tells us which voices exist (Gemini's nine, or your XTTS clones).
const _TTS_SERVER_VOICES = ((document.querySelector('meta[name="tts-voices"]') || {{}}).getAttribute
  ? (document.querySelector('meta[name="tts-voices"]').getAttribute('content') || '') : '').split(',').filter(Boolean);
const _TTS_GEMINI_SET = new Set(['Charon','Enceladus','Fenrir','Umbriel','Aoede','Gacrux','Kore','Vindemiatrix','Zephyr']);
const _TTS_IS_CUSTOM = _TTS_SERVER_VOICES.length > 0 && !_TTS_SERVER_VOICES.every(v => _TTS_GEMINI_SET.has(v));
const _TTS_VOICES_MALE   = _TTS_IS_CUSTOM ? _TTS_SERVER_VOICES : ['Charon', 'Enceladus', 'Fenrir', 'Umbriel'];
const _TTS_VOICES_FEMALE = _TTS_IS_CUSTOM ? [] : ['Aoede', 'Gacrux', 'Kore', 'Vindemiatrix', 'Zephyr'];'''

HTML_GROUPS_OLD = '''  _addGroup('Male',   _TTS_VOICES_MALE);
  _addGroup('Female', _TTS_VOICES_FEMALE);'''
HTML_GROUPS_NEW = f'''  _addGroup(_TTS_IS_CUSTOM ? 'Narrator voices' : 'Male', _TTS_VOICES_MALE);   // {MARK}
  if (_TTS_VOICES_FEMALE.length) _addGroup('Female', _TTS_VOICES_FEMALE);'''

HTML_MIC_BTN_OLD = '''      <button id="stage-btn">Stage</button>'''
HTML_MIC_BTN_NEW = '''      <button id="mic-btn" type="button" title="Hold to talk" aria-label="Hold to talk" style="display:none">🎤 Hold to talk</button><!-- @MARK@ -->
      <button id="stage-btn">Stage</button>'''.replace('@MARK@', MARK)

HTML_MIC_JS_OLD = '''_stageBtn.addEventListener('click', _stageAction);
_skipTurnBtn.addEventListener('click', () => _skipTurn(_selectedChar));'''
HTML_MIC_JS_NEW = HTML_MIC_JS_OLD + r'''

// ── @MARK@-PTT: hold-to-talk microphone (Web Speech API) ───────────────────
// Hold 🎤, say what your hero does, let go. The words appear in the box and
// are sent to the DM after a 3-second countdown (tap the box to edit instead).
// Browsers only give a page the mic over https (start the display with
// --lan --tls). On plain http the button still shows, and tapping it opens
// the keyboard so the iPad's own dictation key (🎤 on the keyboard) works.
(function _pttInit() {
  const btn = document.getElementById('mic-btn');
  if (!btn) return;
  const Rec = window.SpeechRecognition || window.webkitSpeechRecognition;
  const secure = window.isSecureContext || ['localhost', '127.0.0.1'].includes(location.hostname);
  const canListen = !!(Rec && secure);
  const footer = document.getElementById('input-footer');
  const tip = document.createElement('div');
  tip.id = 'ptt-tip';
  tip.setAttribute('data-tab-section', 'move');
  if (footer && footer.parentNode) footer.parentNode.insertBefore(tip, footer.nextSibling);
  let tipTimer = null;
  function showTip(msg, ms) {
    tip.textContent = msg;
    tip.classList.add('show');
    clearTimeout(tipTimer);
    if (ms) tipTimer = setTimeout(() => tip.classList.remove('show'), ms);
  }
  function hideTip() { clearTimeout(tipTimer); tip.classList.remove('show'); }
  btn.style.display = '';
  btn.classList.add('ptt-btn');

  if (!canListen) {
    btn.textContent = '🎤 Talk';
    btn.title = 'Opens the keyboard: use its 🎤 key to talk';
    btn.addEventListener('click', () => {
      _inputText.focus();
      showTip(secure
        ? 'Tap the 🎤 on the keyboard and talk, then tap Stage.'
        : 'Tap the 🎤 on the keyboard and talk, then tap Stage. (Hold-to-talk needs the https:// link.)', 9000);
    });
    return;
  }

  const LABEL = { idle: '🎤 Hold to talk', listening: '🔴 Listening… let go when done',
                  thinking: '… one moment', sending: '📨 Sending…' };
  function setUI(state) {
    btn.dataset.state = state;
    btn.textContent = LABEL[state] || LABEL.idle;
  }
  setUI('idle');

  let rec = null, holding = false, base = '', finalText = '', interim = '';
  let finished = true, stopGuard = null, sendTimer = null, holdCap = null;

  function render() {
    _inputText.value = (base + finalText + interim).replace(/\s+/g, ' ').trimStart().slice(0, 500);
    _inputText.dispatchEvent(new Event('input', { bubbles: true }));
  }
  function cancelSend(msg) {
    if (!sendTimer) return;
    clearInterval(sendTimer); sendTimer = null;
    setUI('idle');
    showTip(msg || 'Fix the words if you like, then tap Stage.', 6000);
  }
  function startRec() {
    rec = new Rec();
    rec.lang = document.documentElement.lang || navigator.language || 'en-US';
    rec.interimResults = true;
    rec.continuous = true;
    rec.maxAlternatives = 1;
    rec.onresult = e => {
      interim = '';
      for (let i = e.resultIndex; i < e.results.length; i++) {
        const r = e.results[i];
        if (r.isFinal) finalText += r[0].transcript + ' ';
        else interim += r[0].transcript;
      }
      render();
    };
    rec.onerror = e => {
      if (e.error === 'not-allowed' || e.error === 'service-not-allowed') {
        holding = false;
        showTip('The microphone is blocked. On the iPad: Settings → Safari → Microphone → Allow.', 10000);
      } else if (e.error !== 'aborted' && e.error !== 'no-speech') {
        console.warn('ptt:', e.error);
      }
    };
    rec.onend = () => {
      if (interim) { finalText += interim + ' '; interim = ''; }
      rec = null;
      if (holding) { try { startRec(); } catch (_) { holding = false; finish(); } }  // iPad stops on pauses
      else finish();
    };
    rec.start();
  }
  function press(e) {
    if (e.button !== undefined && e.button !== 0) return;
    e.preventDefault();
    if (sendTimer) { cancelSend('Okay, not sent. Hold to talk again, or tap Stage.'); }
    if (holding) return;
    holding = true; finished = false;
    finalText = ''; interim = '';
    base = _inputText.value.trim() ? _inputText.value.trim() + ' ' : '';
    hideTip();
    setUI('listening');
    if (navigator.vibrate) navigator.vibrate(15);
    try { if (btn.setPointerCapture && e.pointerId !== undefined) btn.setPointerCapture(e.pointerId); } catch (_) {}
    clearTimeout(holdCap);
    holdCap = setTimeout(release, 60000);          // a minute is plenty
    if (!rec) {
      try { startRec(); }
      catch (err) { holding = false; finished = true; setUI('idle'); console.warn('ptt start failed', err); }
    }
  }
  function release() {
    if (!holding) return;
    holding = false;
    clearTimeout(holdCap);
    setUI('thinking');
    if (rec) {
      try { rec.stop(); } catch (_) {}
      clearTimeout(stopGuard);
      stopGuard = setTimeout(() => { if (!finished) { try { rec && rec.abort(); } catch (_) {} rec = null; finish(); } }, 2500);
    } else finish();
  }
  function finish() {
    if (finished) return;
    finished = true;
    clearTimeout(stopGuard);
    render();
    if (!finalText.trim()) {
      setUI('idle');
      showTip("I didn't hear anything. Keep holding the button the whole time you talk.", 6000);
      return;
    }
    let n = 3;
    setUI('sending');
    showTip(`Sending to the DM in ${n}… tap the words to change them.`);
    sendTimer = setInterval(() => {
      n -= 1;
      if (n > 0) { showTip(`Sending to the DM in ${n}… tap the words to change them.`); return; }
      clearInterval(sendTimer); sendTimer = null;
      setUI('idle'); hideTip();
      _stageAction();
    }, 1000);
  }

  btn.addEventListener('pointerdown', press);
  window.addEventListener('pointerup', release);
  window.addEventListener('pointercancel', release);
  btn.addEventListener('contextmenu', e => e.preventDefault());
  btn.addEventListener('click', e => e.preventDefault());
  _inputText.addEventListener('pointerdown', () => cancelSend());
  _inputText.addEventListener('keydown', () => cancelSend());
})();'''.replace('@MARK@', MARK)

HTML_PTT_CSS_OLD = '''  #input-footer { display: flex; align-items: center; gap: 10px; justify-content: flex-end; }'''
HTML_PTT_CSS_NEW = HTML_PTT_CSS_OLD + '''
  /* @MARK@-PTT: hold-to-talk button */
  #mic-btn.ptt-btn {
    font-family: inherit; font-size: 15px; font-weight: 700;
    padding: 10px 16px; border-radius: 12px; cursor: pointer; white-space: nowrap;
    color: #1c1408; background: #e2b955; border: 2px solid #c9a24a;
    touch-action: none; -webkit-user-select: none; user-select: none; -webkit-touch-callout: none;
  }
  body.input-only #mic-btn.ptt-btn { flex: 1; min-height: 58px; font-size: 19px; }
  #mic-btn.ptt-btn[data-state="listening"] {
    color: #fff; background: #c0392b; border-color: #ff8a7a;
    animation: pttPulse 1s ease-in-out infinite;
  }
  #mic-btn.ptt-btn[data-state="thinking"], #mic-btn.ptt-btn[data-state="sending"] {
    color: #fff; background: #2e7d4f; border-color: #8fd6a8;
  }
  @keyframes pttPulse { 0%,100% { box-shadow: 0 0 0 0 rgba(255,120,100,.0); } 50% { box-shadow: 0 0 0 7px rgba(255,120,100,.45); } }
  #ptt-tip { display: none; margin: 6px 12px 10px; padding: 9px 12px; border-radius: 10px;
    background: #2a1f12; color: #f1dfae; border: 1px solid #c9a24a; font-size: 15px; line-height: 1.35; }
  #ptt-tip.show { display: block; }'''.replace('@MARK@', MARK)

# ── Patch 4: index.html — auto-narrate plays blocks one at a time ───────────
# Stock auto-narrate starts every new block as soon as it lands. With a slow
# local voice (XTTS takes seconds per block) the fetches overlap and two clips
# play at once. Queue them instead: each block waits for the previous one to
# finish. Replayed history (dimmed blocks on reconnect) is never auto-read.
HTML_AUTOQ_CALL_OLD = '''    setTimeout(() => _ttsPlayBlock(playBtn, blockEl), 0);'''
HTML_AUTOQ_CALL_NEW = f'''    setTimeout(() => _ttsEnqueueAuto(playBtn, blockEl), 0);   // {MARK}-QUEUE'''

HTML_AUTOQ_FN_OLD = '''function _addTtsBar(blockEl) {'''
HTML_AUTOQ_FN_NEW = f'''// {MARK}-QUEUE: serialise auto-narration so clips never overlap.
const _ttsAutoQueue = [];
let _ttsAutoBusy = false;
function _ttsIsIdle() {{
  return !_ttsActiveSource && !_ttsUtterance && !_ttsActivePlayBtn
    && !(_TTS_HAS_BROWSER && (speechSynthesis.speaking || speechSynthesis.pending));
}}
function _ttsWaitIdle(maxMs) {{
  return new Promise(resolve => {{
    const t0 = Date.now();
    const iv = setInterval(() => {{
      if (_ttsIsIdle() || Date.now() - t0 > maxMs) {{ clearInterval(iv); resolve(); }}
    }}, 200);
  }});
}}
function _ttsEnqueueAuto(btn, blockEl) {{
  if (blockEl.style.opacity) return;          // replayed history: don't read it aloud
  _ttsAutoQueue.push([btn, blockEl]);
  _ttsAutoPump();
}}
async function _ttsAutoPump() {{
  if (_ttsAutoBusy) return;
  _ttsAutoBusy = true;
  try {{
    while (_ttsAutoQueue.length) {{
      await _ttsWaitIdle(5 * 60 * 1000);      // let a manual play or the previous clip finish
      if (!_ttsAutoNarrate) {{ _ttsAutoQueue.length = 0; break; }}
      const [btn, el] = _ttsAutoQueue.shift();
      try {{ await _ttsPlayStreamed(btn, el); }} catch (_) {{}}
      await _ttsWaitIdle(5 * 60 * 1000);
    }}
  }} finally {{
    _ttsAutoBusy = false;
  }}
}}

function _addTtsBar(blockEl) {{'''

# ── Patch 5: index.html — DM narration actually gets its 🔊 bar ─────────────
# Stock bug: a narration block only gets its TTS bar (and auto-narrate) from
# flushNewBlock(), which runs off an idle timer that fires 3.6 s after the last
# chunk — but the typewriter is still typing then (36 ms/char), so the check
# fails and nothing re-arms it. The next block (player/NPC) then drops the
# narration via _flushForBlock() without a bar. Result: narration is never
# read aloud; only short NPC lines are. Fix both paths.
HTML_TYPE_END_OLD = '''function typeNextChar() {
  if (charQueue.length === 0) {
    isTyping = false;
    return;
  }'''
HTML_TYPE_END_NEW = f'''function typeNextChar() {{
  if (charQueue.length === 0) {{
    isTyping = false;
    // {MARK}-NARRATE: typing just finished — close the block once no more text
    // arrives, so it gets its TTS bar (handleIncomingText clears this timer).
    clearTimeout(idleTimer);
    idleTimer = setTimeout(() => {{
      if (!isTyping && charQueue.length === 0) flushNewBlock();
    }}, IDLE_GAP);
    return;
  }}'''

HTML_FLUSH_FOR_OLD = '''function _flushForBlock() {
  instantFlush();  // finish any in-progress typewriter before inserting
  if (currentCursor) {
    currentCursor.classList.remove('typing-cursor');
    currentCursor = null;
  }
  currentEl = null;'''
HTML_FLUSH_FOR_NEW = f'''function _flushForBlock() {{
  instantFlush();  // finish any in-progress typewriter before inserting
  if (currentCursor) {{
    currentCursor.classList.remove('typing-cursor');
    currentCursor = null;
  }}
  // {MARK}-NARRATE: don't drop a narration block without its TTS bar.
  if (currentEl && (currentEl.textContent || '').trim()) {{
    _addBlockBadge(currentEl);
    _addTtsBar(currentEl);
  }}
  currentEl = null;'''

# ── Patch 6: index.html — remember Type Speed; ?speed=instant for TVs ───────
# The typewriter adds one character per 36 ms timer tick. TV browsers (Samsung
# Frame) throttle timers, so live narration stalls after a character or two.
# "Instant" skips the timers, but stock forgets it on every reload. Persist it
# per browser and accept ?speed=normal|fast|instant in the URL.
HTML_SPEED_OLD = '''document.getElementById('speed-row').addEventListener('click', () => {
  _speedIdx = (_speedIdx + 1) % _speedSteps.length;
  const step = _speedSteps[_speedIdx];
  charDelay = step.ms;
  _speedLabel.textContent = step.label;
});'''
HTML_SPEED_NEW = f'''document.getElementById('speed-row').addEventListener('click', () => {{
  _speedIdx = (_speedIdx + 1) % _speedSteps.length;
  const step = _speedSteps[_speedIdx];
  charDelay = step.ms;
  _speedLabel.textContent = step.label;
  try {{ localStorage.setItem('dnd_type_speed', step.label.toLowerCase()); }} catch (_) {{}}   // {MARK}-SPEED
}});
// {MARK}-SPEED: restore the saved speed, or take ?speed= from the URL.
(function _restoreSpeed() {{
  let want = (new URLSearchParams(location.search).get('speed') || '').toLowerCase();
  try {{
    if (want) localStorage.setItem('dnd_type_speed', want);
    else want = localStorage.getItem('dnd_type_speed') || '';
  }} catch (_) {{}}
  // Default to Instant: TV browsers throttle the typewriter's timers.
  const i = _speedSteps.findIndex(s => s.label.toLowerCase() === (want || 'instant'));
  if (i < 0) return;
  _speedIdx = i;
  charDelay = _speedSteps[i].ms;
  if (_speedLabel) _speedLabel.textContent = _speedSteps[i].label;
}})();'''

# ── Patch 7: index.html — in Instant mode, close a finished block at once ───
# send.py posts each narration as one complete chunk ending in a newline. With
# Instant speed the text is already on screen, so close the block right away
# (TTS bar + auto-narrate) instead of waiting on an idle timer the TV throttles.
HTML_INSTANT_DONE_OLD = '''  startTyping();
}

function scrollToBottom() {'''
HTML_INSTANT_DONE_NEW = f'''  startTyping();
  // {MARK}-INSTANT: complete chunk + no typewriter → finish the block now.
  if (charDelay === 0 && /\\n\\s*$/.test(text) && !isTyping && charQueue.length === 0) {{
    clearTimeout(idleTimer);
    flushNewBlock();
  }}
}}

function scrollToBottom() {{'''

# ── Patch 8: index.html — speak a block sentence-by-sentence ────────────────
# XTTS makes ~50 chars of speech per second, so a long narration meant 15-20 s
# of silence before anything played. Split the block into sentence groups,
# play the first as soon as it is ready and synthesise the next while the
# current one plays (synthesis is ~3x faster than playback, so no gaps).
HTML_STREAM_CLICK_OLD = '''playBtn.addEventListener('click', e => { e.stopPropagation(); _ttsPlayBlock(playBtn, blockEl); });'''
HTML_STREAM_CLICK_NEW = f'''playBtn.addEventListener('click', e => {{ e.stopPropagation(); _ttsPlayStreamed(playBtn, blockEl); }});   // {MARK}-STREAM'''

HTML_STREAM_FN_OLD = '''function _ttsSaveVoice(voice) {'''
HTML_STREAM_FN_NEW = f'''// {MARK}-STREAM: sentence-group playback with one-ahead prefetch.
function _ttsSplitForStream(text) {{
  const sentences = text.match(/[^.!?…]+(?:[.!?…]+["'”’)\\]]*|$)\\s*/g) || [text];
  const parts = [];
  let cur = '';
  for (const s of sentences) {{
    const limit = parts.length === 0 ? 140 : 300;   // short first piece = fast start
    if (cur && (cur + s).length > limit) {{ parts.push(cur.trim()); cur = ''; }}
    cur += s;
  }}
  if (cur.trim()) parts.push(cur.trim());
  return parts.filter(Boolean);
}}

async function _ttsFetchPcm(text) {{
  for (let attempt = 0; attempt < 6; attempt++) {{
    const resp = await fetch('/tts', {{
      method: 'POST', headers: _authHeaders(),
      body: JSON.stringify({{ text, voice: _ttsVoice }}),
    }});
    if (resp.status === 429) {{ await new Promise(r => setTimeout(r, 4000)); continue; }}
    if (!resp.ok) throw new Error('TTS ' + resp.status);
    const pcm = await resp.arrayBuffer();
    if (!pcm.byteLength) throw new Error('TTS empty');
    return pcm;
  }}
  throw new Error('TTS 429');
}}

async function _ttsPlayStreamed(btn, blockEl) {{
  if (btn.classList.contains('tts-playing') || btn.classList.contains('tts-loading')) {{ _ttsStopActive(); return; }}
  _ttsStopActive();
  const text = _ttsExtractText(blockEl);
  if (!text) return;
  if (!_ttsServerOk && _TTS_HAS_BROWSER) {{ _ttsBrowserSpeak(btn, text); return; }}

  const ctx = _getTtsCtx();
  if (ctx.state !== 'running') {{ try {{ await ctx.resume(); }} catch (_) {{}} }}

  const parts = _ttsSplitForStream(text);
  btn.innerHTML = _SVG_SPIN;
  btn.classList.add('tts-loading');
  btn.setAttribute('aria-label', 'Loading…');
  _ttsActivePlayBtn = btn;
  const still = () => _ttsActivePlayBtn === btn;      // false once stopped / replaced

  let next = _ttsFetchPcm(parts[0]);
  for (let i = 0; i < parts.length; i++) {{
    let pcm;
    try {{
      pcm = await next;
    }} catch (err) {{
      if (!still()) return;
      if (err.message === 'TTS 503') _ttsServerOk = false;
      if (_TTS_HAS_BROWSER) {{ _ttsBrowserSpeak(btn, parts.slice(i).join(' ')); return; }}
      break;
    }}
    if (!still()) return;
    next = (i + 1 < parts.length) ? _ttsFetchPcm(parts[i + 1]) : null;
    if (next) next.catch(() => {{}});                    // handled when awaited

    if (ctx.state === 'suspended') {{ try {{ await ctx.resume(); }} catch (_) {{}} }}
    const int16 = new Int16Array(pcm);
    const buf = ctx.createBuffer(1, int16.length, 24000);
    const ch = buf.getChannelData(0);
    for (let j = 0; j < int16.length; j++) ch[j] = int16[j] / 32768.0;
    const source = ctx.createBufferSource();
    source.buffer = buf;
    source.connect(ctx.destination);
    btn.innerHTML = _SVG_STOP;
    btn.classList.remove('tts-loading');
    btn.classList.add('tts-playing');
    btn.setAttribute('aria-label', 'Stop narration');
    _ttsActiveSource = source;
    await new Promise(resolve => {{ source.onended = resolve; source.start(0); }});
    if (!still()) return;
    if (_ttsActiveSource === source) _ttsActiveSource = null;
  }}
  if (still()) {{
    btn.innerHTML = _SVG_SPEAKER;
    btn.classList.remove('tts-playing', 'tts-loading');
    btn.setAttribute('aria-label', 'Listen to narration');
    _ttsActivePlayBtn = null;
    _ttsActiveSource = null;
  }}
}}

function _ttsSaveVoice(voice) {{'''

# ── Patch 9: dice — only rolls the DM asked for, one per character ──────────
# Stock accepts free rolls from the dice pad at any time and posts each one to
# the feed, so a kid can spam the table with rolls. Accept a roll only when it
# answers an open DM request that names that character (or "any", once each).
APP_ANYROLL_OLD = '''_dice_pending_lock = threading.Lock()
'''
APP_ANYROLL_NEW = f'''_dice_pending_lock = threading.Lock()
_DNDMODS_ANY_ROLLS: dict = {{}}   # {MARK}-DICEGATE: "any" request_id -> {{"t": ts, "rolled": set()}}
'''

APP_ANYREG_OLD = '''    request_id = secrets.token_hex(6)
'''
APP_ANYREG_NEW = f'''    request_id = secrets.token_hex(6)
    if any(c.lower() == "any" for c in chars):          # {MARK}-DICEGATE
        with _dice_pending_lock:
            for _k in [k for k, v in _DNDMODS_ANY_ROLLS.items() if _time.time() - v["t"] > 900]:
                _DNDMODS_ANY_ROLLS.pop(_k, None)
            _DNDMODS_ANY_ROLLS[request_id] = {{"t": _time.time(), "rolled": set()}}
'''

APP_GATE_OLD = '''    req_id    = str(data.get("request_id", "")).strip()[:24]
'''
APP_GATE_NEW = f'''    req_id    = str(data.get("request_id", "")).strip()[:24]

    # {MARK}-DICEGATE: only accept a roll the DM asked for (one per character).
    _gate_ok = False
    if req_id:
        with _dice_pending_lock:
            _pe = _dice_pending.get(req_id)
            if _pe is not None and any(c.lower() == character.lower() for c in _pe["chars"]):
                _gate_ok = True
            else:
                _ar = _DNDMODS_ANY_ROLLS.get(req_id)
                if (_ar is not None and _time.time() - _ar["t"] < 900
                        and character.lower() not in _ar["rolled"]):
                    _ar["rolled"].add(character.lower())
                    _gate_ok = True
    if not _gate_ok:
        return jsonify({{"error": "no roll requested"}}), 409
'''

HTML_DICE_RES_OLD = '''      if (res.ok) result = await res.json();'''
HTML_DICE_RES_NEW = f'''      if (res.ok) result = await res.json();
      else if (res.status === 409) _dndNoRollAsked = true;   // {MARK}-DICEGATE'''
HTML_DICE_MSG_OLD = '''      document.getElementById('dp-result-line').textContent = 'roll failed';'''
HTML_DICE_MSG_NEW = f'''      document.getElementById('dp-result-line').textContent =
        _dndNoRollAsked ? 'Wait for the DM to ask for a roll' : 'roll failed';   // {MARK}-DICEGATE
      _dndNoRollAsked = false;'''
HTML_DICE_VAR_OLD = '''    const spinPromise = spin(faces);'''
HTML_DICE_VAR_NEW = f'''    const spinPromise = spin(faces);
    let _dndNoRollAsked = false;   // {MARK}-DICEGATE'''

# ── Patch 10: index.html — the story keeps following on a TV ────────────────
# #text-scroll has scroll-behavior:smooth, so the page's own scroll-to-bottom
# animates through positions >80px from the bottom; the scroll listener reads
# that as "the reader scrolled up", stops following and shows the New pill.
# Only real user scrolling (wheel / touch / keys) may pause following now.
HTML_SCROLL_OLD = '''textScroll.addEventListener('scroll', () => {
  const distFromBottom = textScroll.scrollHeight - textScroll.scrollTop - textScroll.clientHeight;
  userScrolledUp = distFromBottom > 80;
  // Back near the bottom — the reader has caught up, so retire the pill.
  if (!userScrolledUp) _hideNewPill();
});'''
HTML_SCROLL_NEW = f'''// {MARK}-SCROLL: only a real user scroll (not our own smooth scroll) pauses following.
let _dndUserScrollAt = 0;
['wheel', 'touchmove'].forEach(ev =>
  textScroll.addEventListener(ev, () => {{ _dndUserScrollAt = Date.now(); }}, {{ passive: true }}));
textScroll.addEventListener('mousedown', () => {{ _dndUserScrollAt = Date.now(); }});   // scrollbar drag
window.addEventListener('keydown', e => {{
  if (['ArrowUp', 'ArrowDown', 'PageUp', 'PageDown', 'Home', 'End', ' '].includes(e.key)) _dndUserScrollAt = Date.now();
}});
textScroll.addEventListener('scroll', () => {{
  const distFromBottom = textScroll.scrollHeight - textScroll.scrollTop - textScroll.clientHeight;
  if (distFromBottom <= 80) {{ userScrolledUp = false; _hideNewPill(); return; }}
  if (Date.now() - _dndUserScrollAt < 1500) userScrolledUp = true;
}});'''

# ── Patch 11: index.html — readable Move / Roll / Sheet tabs on the iPads ───
# The tab bar was styled for a dark page; on a light-mode iPad (Vellum skin)
# the labels are pale tan on beige and the Roll tab is effectively invisible.
# Solid dark bar, bright labels, icons, and a pulsing Roll tab when the DM asks.
HTML_TABS_OLD = '''  body.input-only .dp-tab:active { background: rgba(180,140,60,0.18); }'''
HTML_TABS_NEW = f'''  body.input-only .dp-tab:active {{ background: rgba(180,140,60,0.18); }}
  /* {MARK}-TABS */
  :root:not([data-skin="editorial"]) body.input-only #dp-tabs {{
    background: #2a1f12;
    border-bottom: 2px solid #c9a24a;
  }}
  :root:not([data-skin="editorial"]) body.input-only .dp-tab {{
    color: #f1dfae;
    font-size: 18px;
    opacity: 1;
  }}
  :root:not([data-skin="editorial"]) body.input-only .dp-tab.active {{
    color: #1c1408;
    background: #e2b955;
    border-bottom-color: #e2b955;
  }}
  body.input-only .dp-tab[data-tab="move"]::before      {{ content: '✏️ '; }}
  body.input-only .dp-tab[data-tab="roll"]::before      {{ content: '🎲 '; }}
  body.input-only .dp-tab[data-tab="character"]::before {{ content: '📜 '; }}
  body.input-only .dp-tab.has-request {{ animation: dndRollPulse 1.1s ease-in-out infinite; }}
  @keyframes dndRollPulse {{
    0%, 100% {{ box-shadow: inset 0 0 0 0 rgba(255,217,138,0); }}
    50%      {{ box-shadow: inset 0 0 0 3px rgba(255,217,138,0.95); }}
  }}'''

# ── Patch 12: index.html — "What can I do?" panel on the Roll tab ──────────
# Reads the character's own sheet (GET /character/<name>, the same file the
# Sheet tab shows) and lists skills, saving throws, attacks, spells and special
# moves as big tappable chips with the bonus and a one-line kid explanation.
# Tapping one and "Tell the DM" pre-fills the Move box ("I try Athletics: ").
# When the DM asks for a roll, the matching skill lights up.
HTML_SKILLS_HTML_OLD = '''      <div class="dp-row">
        <button id="dp-roll">Roll</button>
      </div>
    </div>'''
HTML_SKILLS_HTML_NEW = '''      <div class="dp-row">
        <button id="dp-roll">Roll</button>
      </div>
      <div id="sk-panel"><!-- @MARK@-SKILLS -->
        <div id="sk-head">What can I do? <span id="sk-who"></span></div>
        <div id="sk-detail"></div>
        <div id="sk-body"><div class="sk-empty">Loading your skills…</div></div>
      </div>
    </div>'''.replace('@MARK@', MARK)

HTML_SKILLS_CSS_OLD = '''  #dice-pad { display: none; }'''
HTML_SKILLS_CSS_NEW = HTML_SKILLS_CSS_OLD + '''
  /* @MARK@-SKILLS */
  #sk-panel { margin-top: 8px; padding: 12px; border-radius: 12px; background: #1d1610;
    border: 1px solid #6b5530; color: #f1dfae; font-family: inherit; text-align: left; }
  #sk-head { font-size: 18px; font-weight: 700; color: #e2b955; margin-bottom: 8px; }
  #sk-who { font-size: 14px; font-weight: 400; color: #bfa67a; }
  #sk-panel h4 { margin: 14px 0 6px; font-size: 13px; letter-spacing: 1.5px; text-transform: uppercase; color: #c9a24a; }
  #sk-panel .sk-grid { display: grid; grid-template-columns: repeat(auto-fill, minmax(150px, 1fr)); gap: 8px; }
  #sk-panel .sk-chip { display: flex; justify-content: space-between; align-items: center; gap: 6px;
    padding: 10px 11px; border-radius: 10px; background: #2a1f12; color: #f1dfae;
    border: 1px solid #6b5530; font-size: 15px; text-align: left; cursor: pointer; min-height: 44px; }
  #sk-panel .sk-chip .sk-b { font-weight: 800; font-size: 17px; color: #fff; white-space: nowrap; }
  #sk-panel .sk-chip.prof { border: 2px solid #e2b955; }
  #sk-panel .sk-chip.prof .sk-n::after { content: ' ★'; color: #e2b955; }
  #sk-panel .sk-chip.sel { background: #4a3818; }
  #sk-panel .sk-chip.asked { background: #e2b955; color: #1c1408; animation: dndRollPulse 1.1s ease-in-out infinite; }
  #sk-panel .sk-chip.asked .sk-b { color: #1c1408; }
  #sk-panel .sk-wide { grid-column: 1 / -1; }
  #sk-detail { display: none; padding: 10px 12px; margin-bottom: 6px; border-radius: 10px;
    background: #f1dfae; color: #1c1408; font-size: 16px; line-height: 1.4; }
  #sk-detail.show { display: block; }
  #sk-detail b { font-size: 18px; }
  #sk-detail button { margin-top: 8px; padding: 9px 14px; border-radius: 9px; font-size: 16px; font-weight: 700;
    background: #2a1f12; color: #f1dfae; border: 1px solid #2a1f12; cursor: pointer; }
  #sk-panel .sk-empty, #sk-panel .sk-note { font-size: 14px; color: #bfa67a; }'''.replace('@MARK@', MARK)

HTML_SKILLS_JS_OLD = '''  window._onDiceRequestCancelled = _onDiceRequestCancelled;
}
</script>'''
HTML_SKILLS_JS_NEW = '''  window._onDiceRequestCancelled = _onDiceRequestCancelled;
}

// ── @MARK@-SKILLS: "What can I do?" panel on the Roll tab ─────────────────
(function _skillsInit() {
  const panel = document.getElementById('sk-panel');
  if (!panel) return;
  const bodyEl = document.getElementById('sk-body');
  const detail = document.getElementById('sk-detail');
  const whoEl  = document.getElementById('sk-who');

  const SKILL_HELP = {
    'acrobatics': 'Flips, balancing, tumbling, wriggling out of a grab.',
    'animal handling': 'Calm an animal down or get it to do what you want.',
    'arcana': 'Know things about magic, spells and magical creatures.',
    'athletics': 'Climb, jump, swim, push, lift or wrestle.',
    'deception': 'Fool someone or tell a fib they believe.',
    'history': 'Remember facts about the past: famous people, places, wars.',
    'insight': 'Tell if someone is lying, or how they really feel.',
    'intimidation': 'Scare someone into doing what you want.',
    'investigation': 'Search for clues and figure out a puzzle.',
    'medicine': 'Help someone who is hurt or sick.',
    'nature': 'Know about plants, animals and the weather.',
    'perception': 'Notice things: spot, hear or smell what is hidden.',
    'performance': 'Sing, dance, act or tell a great story.',
    'persuasion': 'Talk someone into helping you, nicely.',
    'religion': 'Know about gods, temples, spirits and monsters of the dead.',
    'sleight of hand': 'Sneaky hand tricks: pickpocket, hide something small.',
    'stealth': 'Sneak quietly and hide.',
    'survival': 'Follow tracks, find your way, find food in the wild.',
  };
  const SAVE_HELP = {
    STR: 'Strength save: not get pushed, pulled or squished.',
    DEX: 'Dexterity save: dodge out of the way of traps and fire.',
    CON: 'Constitution save: tough it out against poison, cold and sickness.',
    INT: 'Intelligence save: see through tricks on your mind.',
    WIS: 'Wisdom save: not get scared, charmed or confused.',
    CHA: 'Charisma save: stay yourself against spirits and curses.',
  };
  const esc = s => String(s).replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;').replace(/"/g, '&quot;');
  const plain = s => String(s || '').replace(/\\*\\*?/g, '').replace(/_/g, ' ').trim();
  const bonusNum = s => { const m = /([+-]?)\\s*(\\d+)/.exec(String(s).replace(/[−–]/g, '-')); return m ? (m[1] === '-' ? -1 : 1) * parseInt(m[2], 10) : 0; };

  function whoAmI() {
    const qp = new URLSearchParams(location.search);
    const n = (qp.get('char') || qp.get('character') || '').trim();
    if (n) return n;
    const dn = document.getElementById('dp-name');
    return ((dn && dn.value) || localStorage.getItem('dnd_player_name') || '').trim();
  }

  // Split the sheet into "## Section" → lines.
  function sections(md) {
    const out = {};
    let cur = '_top';
    for (const line of md.replace(/\\r\\n/g, '\\n').split('\\n')) {
      const m = /^##\\s+(.+?)\\s*$/.exec(line);
      if (m) { cur = m[1].toLowerCase(); out[cur] = []; continue; }
      (out[cur] = out[cur] || []).push(line);
    }
    return out;
  }
  function find(secs, word) {
    const k = Object.keys(secs).find(k => k.includes(word));
    return k ? secs[k] : [];
  }
  function tableRows(lines) {
    const rows = [];
    let header = null;
    for (const l of lines) {
      if (!l.includes('|')) { if (header && rows.length) break; continue; }
      const cells = l.replace(/^\\s*\\|/, '').replace(/\\|\\s*$/, '').split('|').map(c => c.trim());
      if (cells.every(c => /^:?-{2,}:?$/.test(c) || c === '')) continue;
      if (!header) { header = cells; continue; }
      rows.push(cells);
    }
    return { header: header || [], rows };
  }

  function parse(md) {
    const secs = sections(md);
    const data = { skills: [], saves: [], attacks: [], spells: [], moves: [] };

    for (const r of tableRows(find(secs, 'skills')).rows) {
      if (r.length < 3) continue;
      const name = plain(r[0]);
      if (!name) continue;
      const note = /\\(([^)]*)\\)/.exec(r[2]);
      data.skills.push({ name, ability: plain(r[1]), bonus: bonusNum(r[2]),
                         prof: /✓|yes|x/i.test(r[3] || ''), note: note ? note[1] : '' });
    }
    const st = tableRows(find(secs, 'saving throw'));
    if (st.rows.length) {
      st.header.forEach((h, i) => {
        const v = st.rows[0][i] || '';
        data.saves.push({ name: plain(h).toUpperCase(), bonus: bonusNum(v), prof: v.includes('*') });
      });
    }
    for (const r of tableRows(find(secs, 'attacks')).rows) {
      if (r.length < 3 || !plain(r[0])) continue;
      data.attacks.push({ name: plain(r[0]), bonus: plain(r[1]), dmg: plain(r[2]),
                          type: plain(r[3] || ''), notes: plain(r[4] || '') });
    }
    for (const l of find(secs, 'spells')) {
      const m = /^\\s*\\*\\*([^*]+?):?\\*\\*:?\\s*(.+)$/.exec(l);
      if (!m) continue;
      const group = plain(m[1]).replace(/\\s*\\(.*\\)\\s*/, '');
      m[2].split(',').map(plain).filter(Boolean).forEach(s => data.spells.push({ name: s, group }));
    }
    const MOVE_RE = /bonus action|reaction|on a hit|add the die|additional action|regain|superiority|summon/i;
    for (const l of find(secs, 'features')) {
      const m = /^\\s*-\\s+\\*\\*([^*]+?)\\*\\*:?\\s*(.*)$/.exec(l);
      if (!m) continue;
      const name = plain(m[1]).replace(/:$/, '');
      const text = plain(m[2]).replace(/^[:—–-]\\s*/, '');
      if (!MOVE_RE.test(text) || /archetype|fighting style|racial/i.test(name)) continue;
      data.moves.push({ name, text });
    }
    return data;
  }

  const sign = n => (n >= 0 ? '+' : '−') + Math.abs(n);
  let current = null, loadedFor = '', loadedAt = 0, selKey = '';

  function chip(key, label, bonusTxt, prof, wide) {
    return `<button type="button" class="sk-chip${prof ? ' prof' : ''}${wide ? ' sk-wide' : ''}" data-key="${esc(key)}">`
         + `<span class="sk-n">${esc(label)}</span><span class="sk-b">${esc(bonusTxt)}</span></button>`;
  }
  function render(d) {
    const skills = d.skills.slice().sort((a, b) => b.bonus - a.bonus || a.name.localeCompare(b.name));
    let h = '';
    if (skills.length) {
      h += '<h4>Skills: roll d20 + the number</h4><div class="sk-grid">'
        + skills.map(s => chip('skill:' + s.name, s.name, sign(s.bonus), s.prof)).join('') + '</div>'
        + '<div class="sk-note">★ = you trained in it. Bigger number = better at it.</div>';
    }
    if (d.attacks.length) {
      h += '<h4>Attacks</h4><div class="sk-grid">'
        + d.attacks.map(a => chip('attack:' + a.name, a.name, a.bonus, false)).join('') + '</div>';
    }
    if (d.spells.length) {
      h += '<h4>Spells</h4><div class="sk-grid">'
        + d.spells.map(s => chip('spell:' + s.name, s.name, s.group.replace(/level/i, 'lvl'), false)).join('') + '</div>';
    }
    if (d.moves.length) {
      h += '<h4>Special moves</h4><div class="sk-grid">'
        + d.moves.map(m => chip('move:' + m.name, m.name, '', false, m.name.length > 18)).join('') + '</div>';
    }
    if (d.saves.length) {
      h += '<h4>Saving throws (the DM asks for these)</h4><div class="sk-grid">'
        + d.saves.map(s => chip('save:' + s.name, s.name, sign(s.bonus), s.prof)).join('') + '</div>';
    }
    bodyEl.innerHTML = h || '<div class="sk-empty">No skills found on this character sheet.</div>';
    bodyEl.querySelectorAll('.sk-chip').forEach(b => b.addEventListener('click', () => select(b.dataset.key)));
    if (selKey) select(selKey, true);
    markAsked();
  }

  function select(key, quiet) {
    if (!current) return;
    selKey = key;
    bodyEl.querySelectorAll('.sk-chip').forEach(b => b.classList.toggle('sel', b.dataset.key === key));
    const [kind, ...rest] = key.split(':');
    const name = rest.join(':');
    let html = '', say = '';
    if (kind === 'skill') {
      const s = current.skills.find(x => x.name === name); if (!s) return;
      html = `<b>${esc(s.name)} ${sign(s.bonus)}</b>${s.prof ? ' ★' : ''}<br>${esc(SKILL_HELP[s.name.toLowerCase()] || '')}`
           + (s.note ? `<br><i>${esc(s.note)}</i>` : '')
           + `<br><small>Roll a d20 and add ${s.bonus}. (Uses ${esc(s.ability)}.)</small>`;
      say = `I try to use ${s.name}: `;
    } else if (kind === 'attack') {
      const a = current.attacks.find(x => x.name === name); if (!a) return;
      html = `<b>${esc(a.name)}</b><br>To hit: d20 ${esc(a.bonus)} · Damage: ${esc(a.dmg)} ${esc(a.type)}`
           + (a.notes ? `<br><i>${esc(a.notes)}</i>` : '');
      say = `I attack with my ${a.name.replace(/\\s*\\(.*\\)/, '')}: `;
    } else if (kind === 'spell') {
      html = `<b>${esc(name)}</b><br>A spell you know. Tell the DM who or what you aim it at.`;
      say = `I cast ${name} at `;
    } else if (kind === 'move') {
      const m = current.moves.find(x => x.name === name); if (!m) return;
      html = `<b>${esc(m.name)}</b><br>${esc(m.text)}`;
      say = `I use ${m.name}: `;
    } else if (kind === 'save') {
      const s = current.saves.find(x => x.name === name); if (!s) return;
      html = `<b>${esc(s.name)} save ${sign(s.bonus)}</b>${s.prof ? ' ★' : ''}<br>${esc(SAVE_HELP[s.name] || '')}`
           + '<br><small>The DM asks for saves when something happens to you.</small>';
    }
    if (say && typeof _setActiveTab === 'function' && typeof _inputText !== 'undefined') {
      html += `<br><button type="button" id="sk-say">✏️ Tell the DM I do this</button>`;
    }
    detail.innerHTML = html;
    detail.classList.add('show');
    const sayBtn = document.getElementById('sk-say');
    if (sayBtn) sayBtn.addEventListener('click', () => {
      _setActiveTab('move');
      _inputText.value = say;
      _inputText.dispatchEvent(new Event('input', { bubbles: true }));
      _inputText.focus();
      try { _inputText.setSelectionRange(say.length, say.length); } catch (_) {}
    });
    if (!quiet) detail.scrollIntoView({ block: 'nearest', behavior: 'smooth' });
  }

  // Light up the skill (or save) the DM just asked for.
  function markAsked() {
    const boundEl = document.getElementById('dp-bound');
    const req = boundEl && boundEl.querySelector('.req');
    const label = ((req && req.textContent) || '').toLowerCase();
    let hit = null;
    bodyEl.querySelectorAll('.sk-chip').forEach(b => {
      const [kind, ...rest] = b.dataset.key.split(':');
      const n = rest.join(':').toLowerCase();
      const on = !!label && (kind === 'skill' || kind === 'attack' || kind === 'spell') && label.includes(n);
      b.classList.toggle('asked', on);
      if (on && !hit) hit = b.dataset.key;
    });
    if (hit && hit !== selKey) select(hit, true);
  }

  async function load(force) {
    const who = whoAmI();
    whoEl.textContent = who ? `(${who})` : '';
    if (!who) { bodyEl.innerHTML = '<div class="sk-empty">Pick your character to see your skills.</div>'; return; }
    if (!force && who === loadedFor && Date.now() - loadedAt < 20000) return;
    try {
      const res = await fetch(`/character/${encodeURIComponent(who)}`, { headers: _authHeaders() });
      if (!res.ok) { bodyEl.innerHTML = `<div class="sk-empty">Could not load ${esc(who)}'s sheet (${res.status}).</div>`; return; }
      if (who !== loadedFor) selKey = '';
      current = parse(await res.text());
      loadedFor = who; loadedAt = Date.now();
      render(current);
    } catch (e) {
      bodyEl.innerHTML = `<div class="sk-empty">Network error: ${esc(e.message || e)}</div>`;
    }
  }

  document.querySelectorAll('.dp-tab[data-tab="roll"]').forEach(t => t.addEventListener('click', () => load(false)));
  const dt = document.getElementById('dice-drawer-tab') || document.querySelector('[data-open-dice]');
  if (dt) dt.addEventListener('click', () => load(false));
  const boundEl = document.getElementById('dp-bound');
  if (boundEl && window.MutationObserver) {
    new MutationObserver(() => { load(false).then(markAsked); })
      .observe(boundEl, { childList: true, subtree: true, characterData: true });
  }
  setTimeout(() => load(true), 1200);
  window._dndSkillsReload = () => load(true);
  window._dndSkillsParse = parse;   // handy for debugging in the console
})();
</script>'''.replace('@MARK@', MARK)


# ── Patch 13: index.html — a ?char= link really speaks as that character ───
# Stock bug: ?char=Isamu binds the Roll and Sheet tabs, but the Move tab's
# _selectedChar stays "Everybody" unless the kid taps their own name, so their
# actions reached the DM as "[Everybody]: …". Bind it from the URL and show
# only that character's tab on a bound iPad.
HTML_CHARBIND_VAR_OLD = """let _selectedChar     = 'Everybody';"""
HTML_CHARBIND_VAR_NEW = """// @MARK@-CHARBIND: a ?char= link speaks as that character, never "Everybody".
const _dndBoundChar = (() => {
  const qp = new URLSearchParams(location.search);
  return (qp.get('char') || qp.get('character') || '').trim();
})();
let _selectedChar     = _dndBoundChar || 'Everybody';""".replace('@MARK@', MARK)
HTML_CHARBIND_TABS_OLD = """  const names = ['Everybody', ...(players || []).map(p => p.name).filter(Boolean)];"""
HTML_CHARBIND_TABS_NEW = """  let names = ['Everybody', ...(players || []).map(p => p.name).filter(Boolean)];
  if (_dndBoundChar) {                                   // @MARK@-CHARBIND
    const hit = names.find(n => n.toLowerCase() === _dndBoundChar.toLowerCase());
    _selectedChar = hit || _dndBoundChar;               // match the DM's spelling
    names = [_selectedChar];
  }""".replace('@MARK@', MARK)
HTML_SPELLCSS_OLD = """  #sk-panel .sk-wide { grid-column: 1 / -1; }"""
HTML_SPELLCSS_NEW = HTML_SPELLCSS_OLD + """
  #sk-panel .sk-chip[data-key^="spell:"] .sk-b { font-size: 12px; font-weight: 600; color: #bfa67a; }"""

# ── Patch 14: dnd-display-app.py — TLS mode also serves plain HTTP on :5080 ─
# Hold-to-talk needs https on the iPads (--lan --tls), but a self-signed cert
# can't easily be installed on a smart-TV browser (Samsung Frame). In TLS mode,
# serve the same app over plain HTTP on port 5080 too, so the TV keeps
# http://<pc>:5080 while the iPads use https://<pc>:5001. DND_HTTP_TOO=0 disables.
APP_HTTPTOO_OLD = """    app.run(host=host, port=5001, threaded=True, debug=False, ssl_context=ssl_ctx)"""
APP_HTTPTOO_NEW = """    if ssl_ctx and os.environ.get("DND_HTTP_TOO", "1") != "0":   # @MARK@-HTTPTOO
        try:
            from werkzeug.serving import make_server as _mk_plain
            _plain_srv = _mk_plain(host, 5080, app, threaded=True)
            threading.Thread(target=_plain_srv.serve_forever, daemon=True).start()
            print("  Plain HTTP for the TV: http://<this-pc>:5080  (iPads use https on :5001)")
        except OSError as _e:
            print(f"  (plain HTTP on :5080 not started: {_e})")
    app.run(host=host, port=5001, threaded=True, debug=False, ssl_context=ssl_ctx)""".replace('@MARK@', MARK)

# ── Patch 15: index.html — sideways tablet layout for a player's iPad ──────
# On a ?char= link with a screen at least 700 px wide (any iPad, either way
# round), the player page becomes two columns:
#   left 25%  — that hero's own card (HP, AC, Inspiration, conditions, slots,
#               turn order in combat) and tabs: Skills · Bag · World · Sheet
#   right 75% — the story as it appears on the TV, with the talk/type box below
# The dice only appear as a popup when the DM asks for a roll, and close
# themselves after the roll. ?layout=phone keeps the old phone layout;
# ?layout=tablet forces this one.
HTML_TABLET_CSS_OLD = """  #ptt-tip.show { display: block; }"""
HTML_TABLET_CSS_NEW = HTML_TABLET_CSS_OLD + """
  /* @MARK@-TABLET */
  body.dnd-tablet #input-panel { display: none !important; }
  #tb-root { display: none; }
  body.dnd-tablet #tb-root {
    position: fixed; inset: 0; z-index: 50; display: grid;
    grid-template-columns: minmax(250px, 25%) 1fr;
    padding: env(safe-area-inset-top) env(safe-area-inset-right) env(safe-area-inset-bottom) env(safe-area-inset-left);
    background: #f4ead2; color: #1c1408; box-sizing: border-box;
  }
  #tb-left { display: flex; flex-direction: column; min-height: 0; background: #1d1610; color: #f1dfae;
    border-right: 2px solid #c9a24a; }
  #tb-left #sidebar { position: static !important; opacity: 1 !important; transform: none !important;
    display: block !important; width: auto !important; max-height: 46vh; overflow-y: auto;
    background: transparent !important; border: none !important; padding: 10px 10px 4px !important; flex: 0 0 auto; }
  #tb-left #sidebar .sb-player { margin: 0 0 8px !important; }
  #tb-tabs { display: flex; gap: 4px; padding: 6px 8px; border-top: 1px solid #6b5530; border-bottom: 1px solid #6b5530; flex: 0 0 auto; }
  #tb-tabs button { flex: 1; padding: 9px 2px; border-radius: 8px; border: 1px solid #6b5530;
    background: #2a1f12; color: #f1dfae; font-size: 14px; font-weight: 700; cursor: pointer; }
  #tb-tabs button.active { background: #e2b955; color: #1c1408; border-color: #e2b955; }
  #tb-panes { flex: 1 1 auto; overflow-y: auto; min-height: 0; padding: 8px; -webkit-overflow-scrolling: touch; }
  #tb-panes > .tb-pane { display: none; }
  #tb-panes > .tb-pane.active { display: block; }
  #tb-panes #sk-panel { margin-top: 0; }
  #tb-panes #sk-panel .sk-grid { grid-template-columns: 1fr; }
  #tb-panes #character-pane { display: block !important; color: #f1dfae; font-size: 14px; }
  #tb-panes #character-pane table { font-size: 12px; }
  #tb-world #sb-factions, #tb-world #sb-quests { position: static !important; zoom: 1.35; }
  #tb-left #sidebar .sb-player { zoom: 1.4; }
  #tb-left #sidebar #sb-turn-section { zoom: 1.3; }
  #tb-left #sidebar .sb-features { font-size: 11px; }
  #tb-left #sidebar .sb-features span { color: #9fd49f !important; }
  #tb-left #sidebar .sb-slot-level { font-size: 9px; color: #c9a6f0; }
  #tb-left #sidebar .sb-slot-pip { width: 9px; height: 9px; }
  #tb-panes, #tb-left #sidebar { scrollbar-color: #6b5530 #1d1610; }
  #tb-compose #phone-status { color: #1c1408 !important; background: #e2d3ad !important; opacity: 1 !important;
    font-size: 15px; border-radius: 8px; padding: 6px 10px; }
  #tb-compose #stage-btn { min-height: 58px; padding: 0 20px; font-size: 15px !important; border-radius: 12px;
    color: #f1dfae !important; background: #2a1f12 !important; }
  .tb-bag h4 { margin: 12px 0 6px; font-size: 13px; letter-spacing: 1.5px; text-transform: uppercase; color: #c9a24a; }
  .tb-bag ul { margin: 0; padding-left: 18px; }
  .tb-bag li { margin: 4px 0; font-size: 15px; line-height: 1.35; }
  .tb-bag .tb-coins { font-size: 17px; font-weight: 700; color: #e2b955; margin: 4px 0 8px; }
  .tb-empty { color: #bfa67a; font-size: 14px; padding: 8px 2px; }

  #tb-right { display: flex; flex-direction: column; min-width: 0; min-height: 0; }
  body.dnd-tablet #tb-right #text-scroll {
    display: block !important; position: static !important; inset: auto !important;
    flex: 1 1 auto; min-height: 0; overflow-y: auto; padding: 22px 28px 18px !important;
    font-size: 21px; line-height: 1.55; z-index: auto;
  }
  #tb-compose { flex: 0 0 auto; border-top: 2px solid #c9a24a; background: #ece0c2; padding: 8px 12px 10px; }
  #tb-compose #player-input-text { display: block !important; width: 100%; box-sizing: border-box;
    min-height: 64px; max-height: 22vh; font-size: 18px; margin: 4px 0 8px; }
  #tb-compose #input-footer { display: flex !important; padding: 0 !important; }
  #tb-compose #phone-status, #tb-compose #staged-queue, #tb-compose #waiting-indicator { display: block; }
  #tb-compose #phone-status:empty { display: none; }

  #tb-roll-modal { display: none; position: fixed; inset: 0; z-index: 200;
    background: rgba(10, 6, 2, .72); align-items: center; justify-content: center; }
  #tb-roll-modal.show { display: flex; }
  #tb-roll-box { position: relative; width: min(560px, 92vw); max-height: 92vh; overflow-y: auto;
    border-radius: 18px; border: 3px solid #e2b955; background: #1d1610; box-shadow: 0 20px 60px rgba(0,0,0,.6); }
  #tb-roll-title { padding: 14px 52px 4px 18px; font-size: 22px; font-weight: 800; color: #e2b955; }
  #tb-roll-close { position: absolute; top: 8px; right: 10px; width: 40px; height: 40px; border-radius: 20px;
    border: 1px solid #6b5530; background: #2a1f12; color: #f1dfae; font-size: 20px; cursor: pointer; }
  #tb-roll-box #dice-pad { display: flex !important; flex-direction: column; gap: 10px;
    padding: 8px 16px 18px !important; border: none !important; background: transparent !important; }
  #tb-roll-box #dp-roll { min-height: 64px; font-size: 24px !important; }
  #tb-roll-again { display: none; position: fixed; right: 18px; bottom: 150px; z-index: 120;
    padding: 14px 22px; border-radius: 30px; border: 3px solid #fff; background: #c0392b; color: #fff;
    font-size: 20px; font-weight: 800; box-shadow: 0 8px 24px rgba(0,0,0,.4); cursor: pointer;
    animation: pttPulse 1s ease-in-out infinite; }
  #tb-roll-again.show { display: block; }""".replace('@MARK@', MARK)

HTML_TABLET_JS_OLD = """  window._dndSkillsParse = parse;   // handy for debugging in the console
})();
</script>"""
HTML_TABLET_JS_NEW = """  window._dndSkillsParse = parse;   // handy for debugging in the console
})();

// ── @MARK@-TABLET: sideways two-column layout for a player's iPad ─────────
(function _tabletInit() {
  const qp = new URLSearchParams(location.search);
  const me = (qp.get('char') || qp.get('character') || '').trim();
  const want = (qp.get('layout') || '').toLowerCase();
  if (!me || want === 'phone') return;
  if (want !== 'tablet' && Math.max(window.innerWidth, window.innerHeight) < 700) return;
  if (!document.body.classList.contains('input-only')) return;
  const $ = id => document.getElementById(id);
  const esc = s => String(s).replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;');

  document.body.classList.add('dnd-tablet');
  const root = document.createElement('div');
  root.id = 'tb-root';
  root.innerHTML = `
    <aside id="tb-left">
      <div id="tb-card"></div>
      <div id="tb-tabs">
        <button type="button" data-p="skills" class="active">⚔️ Skills</button>
        <button type="button" data-p="bag">🎒 Bag</button>
        <button type="button" data-p="world">🗺️ World</button>
        <button type="button" data-p="sheet">📜 Sheet</button>
      </div>
      <div id="tb-panes">
        <div class="tb-pane active" id="tb-skills"></div>
        <div class="tb-pane tb-bag" id="tb-bag"><div class="tb-empty">Loading your bag…</div></div>
        <div class="tb-pane" id="tb-world"></div>
        <div class="tb-pane" id="tb-sheet"></div>
      </div>
    </aside>
    <main id="tb-right"><div id="tb-compose"></div></main>`;
  document.body.appendChild(root);

  // Left: this hero's live card (the TV sidebar, showing only them + turn order).
  const sidebar = $('sidebar');
  if (sidebar) {
    $('tb-card').appendChild(sidebar);
    const st = document.createElement('style');
    st.textContent = `#tb-left #sidebar .sb-player:not([data-player-name="${CSS.escape(me)}"]):not([data-player-name="${CSS.escape(me).toLowerCase()}"]) { display: none !important; }`;
    document.head.appendChild(st);
  }
  const world = $('tb-world');
  ['sb-quests', 'sb-factions'].forEach(id => { const el = $(id); if (el) world.appendChild(el); });
  const worldNote = document.createElement('div');
  worldNote.id = 'tb-world-note';
  worldNote.className = 'tb-empty';
  worldNote.textContent = 'Quests and who likes you show up here when the DM updates them.';
  world.appendChild(worldNote);
  const sk = $('sk-panel'); if (sk) $('tb-skills').appendChild(sk);
  const cp = $('character-pane'); if (cp) $('tb-sheet').appendChild(cp);

  // Right: the story, then the talk/type box.
  const right = $('tb-right'), compose = $('tb-compose');
  const story = $('text-scroll'); if (story) right.insertBefore(story, compose);
  ['phone-status', 'staged-queue', 'waiting-indicator', 'player-input-text', 'input-footer', 'ptt-tip']
    .forEach(id => { const el = $(id); if (el) compose.appendChild(el); });
  const pill = $('new-content-pill'); if (pill) right.appendChild(pill);
  if (_inputText) _inputText.rows = 2;
  setTimeout(() => { if (story) story.scrollTop = story.scrollHeight; }, 400);

  // Tabs.
  function showPane(p) {
    root.querySelectorAll('#tb-tabs button').forEach(b => b.classList.toggle('active', b.dataset.p === p));
    root.querySelectorAll('.tb-pane').forEach(el => el.classList.toggle('active', el.id === 'tb-' + p));
    if (p === 'skills' && window._dndSkillsReload) window._dndSkillsReload();
    if (p === 'bag') loadBag();
    if (p === 'world') {
      const shown = ['sb-quests', 'sb-factions'].some(id => { const el = $(id); return el && el.style.display !== 'none'; });
      $('tb-world-note').style.display = shown ? 'none' : '';
    }
    if (p === 'sheet' && typeof _loadCharacterSheet === 'function') _loadCharacterSheet();
  }
  root.querySelectorAll('#tb-tabs button').forEach(b => b.addEventListener('click', () => showPane(b.dataset.p)));

  // Bag: read "## Equipment & Inventory" from the character's own sheet.
  async function loadBag() {
    const el = $('tb-bag');
    try {
      const res = await fetch(`/character/${encodeURIComponent(me)}`, { headers: _authHeaders() });
      if (!res.ok) { el.innerHTML = `<div class="tb-empty">Could not load the bag (${res.status}).</div>`; return; }
      const md = (await res.text()).replace(/\\r\\n/g, '\\n');
      const m = /^##\\s+(?:Equipment|Inventory)[^\\n]*\\n([\\s\\S]*?)(?=^##\\s|(?![\\s\\S]))/m.exec(md);
      if (!m) { el.innerHTML = '<div class="tb-empty">No inventory on this sheet yet.</div>'; return; }
      let html = '', open = false, coins = '';
      for (const raw of m[1].split('\\n')) {
        const line = raw.trim();
        if (!line) continue;
        const cur = /^\\*\\*Currency:?\\*\\*:?\\s*(.+)$/i.exec(line);
        if (cur) { coins = cur[1].replace(/\\*\\*/g, ''); continue; }
        const head = /^\\*\\*([^*]+?):?\\*\\*:?\\s*$/.exec(line);
        if (head) { if (open) html += '</ul>'; html += `<h4>${esc(head[1])}</h4><ul>`; open = true; continue; }
        const item = /^[-*]\\s+(.+)$/.exec(line);
        if (item) {
          if (!open) { html += '<ul>'; open = true; }
          html += `<li>${esc(item[1].replace(/\\*\\*/g, '').replace(/\\*/g, ''))}</li>`;
        }
      }
      if (open) html += '</ul>';
      el.innerHTML = (coins ? `<div class="tb-coins">💰 ${esc(coins)}</div>` : '') + (html || '<div class="tb-empty">Your bag is empty.</div>');
    } catch (e) {
      el.innerHTML = `<div class="tb-empty">Network error: ${esc(e.message || e)}</div>`;
    }
  }

  // Rolls: the dice pad lives in a popup that opens when the DM asks.
  const modal = document.createElement('div');
  modal.id = 'tb-roll-modal';
  modal.innerHTML = `<div id="tb-roll-box"><div id="tb-roll-title">🎲 The DM asks you to roll!</div>
    <button id="tb-roll-close" type="button" aria-label="Close">✕</button></div>`;
  document.body.appendChild(modal);
  const pad = $('dice-pad'); if (pad) $('tb-roll-box').appendChild(pad);
  const again = document.createElement('button');
  again.id = 'tb-roll-again'; again.type = 'button'; again.textContent = '🎲 Roll!';
  document.body.appendChild(again);
  const rollBtn = $('dp-roll'), resultLine = $('dp-result-line');
  let closeTimer = null;
  const pending = () => !!(rollBtn && rollBtn.classList.contains('pulse'));
  function openRoll(title) {
    clearTimeout(closeTimer);
    if (title) $('tb-roll-title').textContent = title;
    modal.classList.add('show');
    again.classList.remove('show');
  }
  function closeRoll() {
    clearTimeout(closeTimer);
    modal.classList.remove('show');
    again.classList.toggle('show', pending());
  }
  $('tb-roll-close').addEventListener('click', closeRoll);
  modal.addEventListener('click', e => { if (e.target === modal) closeRoll(); });
  again.addEventListener('click', () => openRoll());
  const origReq = window._onDiceRequest;
  if (typeof origReq === 'function') {
    window._onDiceRequest = function (req) {
      origReq.apply(this, arguments);
      const targets = (Array.isArray(req && req.characters) && req.characters.length ? req.characters : [req && req.character || 'any'])
        .map(c => String(c).toLowerCase());
      if (!targets.includes('any') && !targets.includes(me.toLowerCase())) return;
      const what = (req.label || '').trim();
      openRoll(what ? `🎲 Roll for: ${what}` : '🎲 The DM asks you to roll!');
    };
  }
  const origCancel = window._onDiceRequestCancelled;
  if (typeof origCancel === 'function') {
    window._onDiceRequestCancelled = function () { origCancel.apply(this, arguments); setTimeout(closeRoll, 1500); };
  }
  if (resultLine && window.MutationObserver) {
    new MutationObserver(() => {
      const t = (resultLine.textContent || '').trim();
      if (!modal.classList.contains('show') || !t || pending()) return;
      clearTimeout(closeTimer);
      closeTimer = setTimeout(closeRoll, 4000);          // let them see the number
    }).observe(resultLine, { childList: true, subtree: true, characterData: true });
  }
  if (rollBtn && window.MutationObserver) {
    new MutationObserver(() => { if (!modal.classList.contains('show')) again.classList.toggle('show', pending()); })
      .observe(rollBtn, { attributes: true, attributeFilter: ['class'] });
  }
})();
</script>""".replace('@MARK@', MARK)

TTS_MAIN_OLD = '''if __name__ == "__main__":
    raise SystemExit(_cli())'''

# ── Patch: battle map (battlemap.py + templates/battlemap.html + bmap.py) ────
EXTRA_FILES = {               # kit file -> display-dir path (copied on every apply)
    "battlemap/battlemap.py": "battlemap.py",
    "battlemap/bmap.py": "bmap.py",
    "battlemap/layout.py": "layout.py",
    "battlemap/battlemap.html": "templates/battlemap.html",
    "battlemap/three/three.module.js": "three/three.module.js",     # three.js (MIT) for the painted map
    "battlemap/three/three.core.js": "three/three.core.js",
    "battlemap/three/LICENSE": "three/LICENSE",
    "battlemap/painted.js": "three/painted.js",
    "battlemap/three/spellfx.js": "three/spellfx.js",               # the spell engine (ultra-elements, MIT), built from battlemap/ue
    "battlemap/kit/kit.json": "three/kit.json",                     # prop models (Quaternius, CC0), baked by kit/bake.py
    "battlemap/kit/kit.bin": "three/kit.bin",
    "table/table.py": "table.py",
    "table/table_common.html": "templates/table_common.html",
    "table/table_join.html": "templates/table_join.html",
    "table/table_console.html": "templates/table_console.html",
    "table/table_pin.html": "templates/table_pin.html",
    "table/speech_gate.py": "speech_gate.py",
    "table/invites.py": "invites.py",
    "table/transcript.py": "transcript.py",
    "table/lore.py": "lore.py",                                       # the party's knowledge base (Lore tab)
    "table/library.py": "library.py",
    "table/claude_spend.py": "claude_spend.py",
    "table/table_transcript.html": "templates/table_transcript.html",
    "table/table_tv.html": "templates/table_tv.html",
    "table/table_play.html": "templates/table_play.html",
    "table/host_files.py": "host_files.py",
    "table/host.py": "host.py",
    "table/portrait.py": "portrait.py",
    "table/openai_voice.py": "openai_voice.py",
    "table/eleven_voice.py": "eleven_voice.py",
}

# ── Patch: new table front end (/, /console, /tv, /play; old page moves to /classic) ──
APP_CLASSIC_OLD = '''@app.route("/")
def index():'''
APP_CLASSIC_NEW = f'''@app.route("/classic")   # {MARK}-TABLE: "/" is now the join page (table.py)
def index():'''

# Two moves ready within the host's poll used to overwrite each other in the queue file: append instead.
APP_QAPPEND_OLD = '''        with open(QUEUE_FILE, "w", encoding="utf-8") as f:
            f.write(content)'''
APP_QAPPEND_NEW = '''        with open(QUEUE_FILE, "a", encoding="utf-8") as f:   # DND-MODS-QAPPEND: never drop a waiting move
            f.write(content + "\\n")'''

# Every turn push gets a stamp, so the map can tell the DM naming the same creature again from no change at all.
APP_TURNSTAMP_OLD = '''            _current_stats["turn_order"] = new_to'''
APP_TURNSTAMP_NEW = '''            if isinstance(new_to, dict):               # DND-MODS-TURNSTAMP
                new_to["pushed"] = _time.time()
            _current_stats["turn_order"] = new_to'''

APP_TABLE_OLD = '''# ─── Main ─────'''
APP_TABLE_NEW = f'''# ── {MARK}-TABLE: console, join, TV and hero pages (table.py) ──
try:
    import table as _dndtable_mod
    from paths import campaigns_dir as _dndtable_cdir

    def _dndtable_stats():
        with _stats_lock:
            return dict(_current_stats)

    def _dndtable_begin(text):
        with _staged_lock:
            _staged["Everybody"] = {{"text": text, "ready": True, "timestamp": _time.time()}}
            snap = _staged_snapshot()
        _broadcast({{"staged_inputs": snap}})
        _check_auto_trigger()

    def _dndtable_clear():
        # same as POST /clear: a new campaign starts with an empty story and party
        global _scene_buffer, _current_stats
        with _text_log_lock:
            _text_log.clear()
        with _stats_lock:
            _current_stats = {{}}
        _scene_buffer = []
        for _p in (LOG_FILE, STATS_FILE):
            try:
                os.remove(_p)
            except FileNotFoundError:
                pass
        _broadcast({{"clear": True}})

    def _dndtable_consumed():
        with _queue_status_lock:
            _queue_status.clear()
        _broadcast({{"queue_status": [], "dm_processing": True}})

    def _dndtable_threshold(n):
        global _autorun_threshold
        _autorun_threshold = n
        _broadcast({{"autorun_threshold": n}})

    def _dndtable_switch(camp, heroes, new=False):
        """Put the screens on <camp> as soon as a game starts, before the DM loads it."""
        global _current_stats, _scene_buffer
        try:
            old = open(CAMP_FILE, encoding="utf-8").read().strip()
        except Exception:
            old = ""
        if old == camp:
            return
        with _stats_lock:
            snap = dict(_current_stats)
        if old and snap.get("players"):          # keep the outgoing party for next time
            try:
                (_find_campaign(old) / "table-stats.json").write_text(json.dumps(snap), encoding="utf-8")
            except Exception:
                pass
        with open(CAMP_FILE, "w", encoding="utf-8") as f:
            f.write(camp)
        with _tail_lock:
            _tail_buffer.clear()
        if not new:
            _load_tail()
        with _tail_lock:
            entries = list(_tail_buffer)
        with _text_log_lock:
            _text_log.clear()
            _text_log.extend(entries)
        _persist_log()
        stats = None
        if not new:
            try:
                stats = json.loads((_find_campaign(camp) / "table-stats.json").read_text(encoding="utf-8"))
            except Exception:
                stats = None
        if not stats:
            stats = {{"players": [{{"name": h, "pending": True}} for h in heroes]}} if not new else {{}}
        with _stats_lock:
            _current_stats = stats
        _persist_stats()
        _scene_buffer = []
        _broadcast({{"clear": True}})
        if entries:
            _broadcast({{"replay_batch": entries}})
        _broadcast({{"stats": stats}})

    def _dndtable_clear_inputs():
        """Switching games: nothing waiting for the old game may reach the new one."""
        with _staged_lock:
            _staged.clear()
        with _queue_status_lock:
            _queue_status.clear()
        with _input_lock:
            _input_queue.clear()
        _persist_input_queue()
        with _dice_pending_lock:
            _dice_pending.clear()
        for _p in (QUEUE_FILE, TRIGGER_FILE):
            try:
                os.remove(_p)
            except FileNotFoundError:
                pass
        _broadcast({{"staged_inputs": {{}}, "queue_status": [], "pending_input": [], "dice_pending": []}})

    def _dndtable_log():
        with _text_log_lock:
            return list(_text_log)[-200:]

    _dndtable_mod.register(
        app, token_ok=_token_ok, text_log=_dndtable_log, clear_table=_dndtable_clear, switch_campaign=_dndtable_switch,
        clear_inputs=_dndtable_clear_inputs,
        consumed=_dndtable_consumed, set_threshold=_dndtable_threshold,
        display_dir=os.path.dirname(os.path.abspath(__file__)), get_stats=_dndtable_stats, broadcast=_broadcast,
        begin_story=_dndtable_begin, read_voice=_read_narrator_voice,
        write_voice=_write_narrator_voice,
        voices=(lambda: sorted(_tts.VALID_VOICES) if _tts is not None else []), tts=_tts,
        lan_token=_lan_token, state_file=rt("table_game.json"),
        campaigns_dir=str(_dndtable_cdir()), tts_available=(_tts is not None))

    class _DndLog(deque):          # every new story line also goes into the permanent transcript
        def append(self, entry):
            super().append(entry)
            app.dnd_on_line(dict(entry))
    _text_log = _DndLog(_text_log, maxlen=2000)
except Exception as _dndtable_err:   # never let the new pages break the display
    print("  (table pages disabled:", _dndtable_err, ")")

    @app.route("/")
    def _dndtable_fallback():
        return index()


# ─── Main ─────'''


APP_MAP_OLD = '''# ─── Main ─────'''
APP_MAP_NEW = f'''# ── {MARK}-MAP: grid battle map (/map, /map/dm; rules live in battlemap.py) ──
try:
    import battlemap as _dndmap_mod
    from paths import campaigns_dir as _dndmap_cdir

    def _dndmap_stats():
        with _stats_lock:
            return dict(_current_stats)

    _dndmap = _dndmap_mod.register(
        app, token_ok=_token_ok, get_stats=_dndmap_stats,
        state_file=rt("battlemap.json"), maps_dir=str(_dndmap_cdir().parent / "maps"),
        lan_token=_lan_token)

    def _dndmap_note(character):
        try:
            return _dndmap.annotation(character)
        except Exception:
            return ""

    def _dndmap_restage(name):
        # a hero moved after typing their action: refresh the "[map: ...]" note on it
        with _staged_lock:
            key = next((k for k in _staged if k.lower() == name.lower()), None)
            if key is None:
                return
            e = _staged[key]
            e["text"] = re.sub(r"\\s*\\[map: [^\\]]*\\]$", "", e["text"]) + _dndmap_note(key)
            snap = _staged_snapshot()
        _broadcast({{"staged_inputs": snap}})

    _dndmap.on_pc_moved = _dndmap_restage
except Exception as _dndmap_err:   # never let the map break the display
    print("  (battle map disabled:", _dndmap_err, ")")

    def _dndmap_note(character):
        return ""


# ─── Main ─────'''

APP_MAPNOTE1_OLD = '''    if not _char_ok(character, known):
        return "Forbidden", 403

    # In solo mode'''
APP_MAPNOTE1_NEW = f'''    if not _char_ok(character, known):
        return "Forbidden", 403
    text = text + _dndmap_note(character)   # {MARK}-MAP

    # In solo mode'''

APP_MAPNOTE2_OLD = '''        return "empty", 400
'''
APP_MAPNOTE2_NEW = f'''        return "empty", 400
    text = text + _dndmap_note(character)   # {MARK}-MAP
'''

HTML_MAP_OLD = '</body>'
HTML_MAP_NEW = """<!-- @MARK@-MAP: battle map panel (TV: beside the story; iPad: MAP button) -->
<style>
  #dnd-map-frame { position: fixed; border: 0; display: none; z-index: 30; background: #14100b; }
  body.dnd-map-on:not(.input-only) #dnd-map-frame { display: block; left: 220px; top: 56px; height: calc(100vh - 80px);
    width: calc(62vw - 220px); border-radius: 10px; box-shadow: 0 0 0 2px #5a4424, 0 6px 30px rgba(0,0,0,.6); }
  body.dnd-map-on:not(.input-only) #text-scroll { padding-left: calc(62vw + 24px) !important; padding-right: 48px !important; }
  body.dnd-map-on:not(.input-only) #input-panel { left: calc(62vw + 24px) !important; right: 48px !important;
    width: auto !important; transform: none !important; z-index: 31 !important; }
  body.dnd-map-on:not(.input-only) #audio-controls, body.dnd-map-on:not(.input-only) #world-clock,
  body.dnd-map-on:not(.input-only) #ruleset-badge { opacity: 0 !important; pointer-events: none !important; }
  body.input-only.dnd-map-open #dnd-map-frame { display: block; left: 0; top: 0; width: 100vw; height: var(--dnd-map-h, 60vh); z-index: 9000;
    border-bottom: 3px solid #e2b955; box-shadow: 0 6px 18px rgba(0,0,0,.6); }
  #dnd-map-btn { display: none; position: fixed; left: 50%; transform: translateX(-50%); top: 10px; z-index: 8000;
    font: bold 22px Georgia, serif; padding: 12px 22px; border-radius: 14px; border: 2px solid #e2b955;
    background: #2a1f12; color: #f1dfae; box-shadow: 0 4px 14px rgba(0,0,0,.5); }
  body.input-only.dnd-map-on #dnd-map-btn { display: block; }
  body.input-only.dnd-map-open #dnd-map-btn { display: none; }
  #dnd-map-btn.myturn { background: #2f7d3e; animation: dndMapPulse 1.2s ease-in-out infinite; }
  @keyframes dndMapPulse { 0%,100% { box-shadow: 0 0 0 0 rgba(110,255,140,.8); } 50% { box-shadow: 0 0 0 12px rgba(110,255,140,0); } }
</style>
<script>
(function () {
  var sp = new URLSearchParams(location.search);
  var input = sp.get('view') === 'input' || sp.has('char') || sp.has('character');   // ?char= alone is a player screen too
  var ch = (sp.get('char') || sp.get('character') || '').trim();
  var f = document.createElement('iframe');
  f.id = 'dnd-map-frame'; f.title = 'Battle map';
  f.src = '/map?embed=' + (input ? 'pad' : 'tv') + (ch ? '&char=' + encodeURIComponent(ch) : '');
  document.body.appendChild(f);
  var b = document.createElement('button');
  b.id = 'dnd-map-btn'; b.type = 'button'; b.textContent = '\\ud83d\\uddfa MAP';
  // The map fills the screen ABOVE the typing/talking panel, never over it.
  function fit() {
    var p = document.getElementById('input-panel');
    var top = p ? p.getBoundingClientRect().top : 0;
    if (!(top > 200)) top = Math.round(window.innerHeight * 0.6);
    document.documentElement.style.setProperty('--dnd-map-h', Math.max(240, Math.round(top) - 2) + 'px');
  }
  window.addEventListener('resize', fit);
  window.addEventListener('orientationchange', function () { setTimeout(fit, 300); });
  if (window.ResizeObserver && document.getElementById('input-panel')) new ResizeObserver(fit).observe(document.getElementById('input-panel'));
  var _open = document.body.classList.add.bind(document.body.classList, 'dnd-map-open');
  function openMap() { fit(); _open(); }
  b.onclick = openMap;
  if (sp.get('map') === 'open') setTimeout(openMap, 500);
  document.body.appendChild(b);
  var wasMine = false;
  window.addEventListener('message', function (e) {
    if (e.source !== f.contentWindow) return;
    var d = e.data || {};
    if (d.dndMapClose) { document.body.classList.remove('dnd-map-open'); return; }
    if (!d.dndMap) return;
    var m = d.dndMap;
    document.body.classList.toggle('dnd-map-on', !!m.active);
    if (!m.active) document.body.classList.remove('dnd-map-open');
    b.classList.toggle('myturn', !!m.myTurn);
    b.textContent = m.myTurn ? '\\ud83d\\uddfa YOUR MOVE!' : '\\ud83d\\uddfa MAP';
    if (input && m.myTurn && !wasMine) openMap();   // pop the map up on your turn
    wasMine = !!m.myTurn;
  });
})();
</script>
</body>""".replace('@MARK@', MARK)


APP_TLSFIX_OLD = '''    ssl_ctx = (_cert, _key) if (_TLS_MODE and os.path.exists(_cert) and os.path.exists(_key)) else None
'''
APP_TLSFIX_NEW = f'''    ssl_ctx = (_cert, _key) if (_TLS_MODE and os.path.exists(_cert) and os.path.exists(_key)) else None
    if ssl_ctx:   # {MARK}-TLSFIX: handshake in the worker thread, not the accept loop —
        import ssl as _ssl   # otherwise one silent/sleeping tablet freezes HTTPS for everyone.
        class _LazyHandshakeCtx(_ssl.SSLContext):
            def wrap_socket(self, sock, *a, **kw):
                kw["do_handshake_on_connect"] = False
                return super().wrap_socket(sock, *a, **kw)
        _lctx = _LazyHandshakeCtx(_ssl.PROTOCOL_TLS_SERVER)
        _lctx.load_cert_chain(_cert, _key)
        ssl_ctx = _lctx
'''

APP_DUAL_OLD = '''            threading.Thread(target=_plain_srv.serve_forever, daemon=True).start()
'''
APP_DUAL_NEW = f'''            # {MARK}-DUAL: :5080 also answers https (Safari often upgrades or
            # autocompletes to https://...:5080). Sniff each connection in its own
            # worker thread: a TLS hello (0x16) gets wrapped, anything else is plain http.
            import socket as _sock
            _orig_fr = _plain_srv.finish_request
            def _dual_finish(request, client_address, _ctx=ssl_ctx):
                try:
                    request.settimeout(15)
                    first = request.recv(1, _sock.MSG_PEEK)
                    request.settimeout(None)
                    if first == b"\\x16" and not isinstance(_ctx, tuple):
                        request = _ctx.wrap_socket(request, server_side=True)
                except Exception:
                    return
                _orig_fr(request, client_address)
            _plain_srv.finish_request = _dual_finish
            threading.Thread(target=_plain_srv.serve_forever, daemon=True).start()
'''

# ── Patch 17: TV narrates by default + "Tap for sound" unlock button ─────────
# Auto Narrate is saved per web address, so moving the TV to :5080 reset it to
# Off, and the battle map now covers the panel where the switch lived. The
# shared screen (no ?char=, not ?view=input) now narrates unless told otherwise (?narrate=0),
# and shows a big button until a tap unlocks the browser's audio.
HTML_NARRATE_OLD = "let _ttsAutoNarrate = localStorage.getItem('dnd_tts_auto') === '1';"
HTML_NARRATE_NEW = r"""// @MARK@: shared screen (no ?char=) narrates by default; ?narrate=1 / ?narrate=0 override.
const _ttsQS = new URLSearchParams(location.search);
let _ttsAutoNarrate = _ttsQS.get('narrate') === '1' ? true
  : _ttsQS.get('narrate') === '0' ? false
  : (localStorage.getItem('dnd_tts_auto') !== null ? localStorage.getItem('dnd_tts_auto') === '1'
     : (!_ttsQS.get('char') && _ttsQS.get('view') !== 'input'));
// @MARK@: big "Tap for sound" button while the browser's audio is still locked.
window.addEventListener('load', () => {
  if (!_ttsAutoNarrate) return;
  const b = document.createElement('button');
  b.id = 'tts-unlock';
  b.textContent = '🔊 Tap for sound';
  b.style.cssText = 'position:fixed;left:50%;top:84px;transform:translateX(-50%);z-index:99999;'
    + 'font:600 28px Georgia,serif;padding:16px 34px;border-radius:40px;border:2px solid #e8c35a;'
    + 'background:#3a1d0b;color:#ffe7a3;box-shadow:0 0 24px rgba(232,195,90,.6);cursor:pointer';
  const unlock = () => {
    try {
      const ctx = _getTtsCtx();
      if (ctx.state !== 'running') ctx.resume().catch(() => {});
      if ('speechSynthesis' in window) { const u = new SpeechSynthesisUtterance(' '); u.volume = 0; speechSynthesis.speak(u); }
    } catch (_) {}
    b.remove();
    document.removeEventListener('pointerdown', unlock, true);
    document.removeEventListener('keydown', unlock, true);
  };
  document.addEventListener('pointerdown', unlock, true);
  document.addEventListener('keydown', unlock, true);
  try { const c = _getTtsCtx(); if (c.state === 'running') return; } catch (_) {}
  document.body.appendChild(b);
});""".replace('@MARK@', MARK)

# ── Patch 18: simple join screen (game code → pick your seat) ─────────────────
# Everyone opens the same short address (http://<pc>:5080). First visit: type
# the 4-digit game code shown on the TV, then tap "TV / DM screen", a hero, or
# "All heroes". The choice is remembered on that device; "🔄 Change seat"
# brings the picker back. Old ?char= / ?view= links still work and skip this.
HTML_JOIN_OLD = '</body>'
HTML_JOIN_NEW = r"""<style>/* @MARK@-JOIN */
#join-ov{position:fixed;inset:0;z-index:100000;background:radial-gradient(circle at 50% 30%,#2a1a10,#0b0806 70%);
  color:#f3e3c0;display:flex;flex-direction:column;align-items:center;justify-content:center;gap:22px;
  font-family:Georgia,serif;text-align:center;padding:24px}
#join-ov h1{font-size:44px;margin:0;color:#e8c35a;letter-spacing:2px}
#join-ov p{font-size:22px;margin:0;opacity:.85}
#join-ov input{font-size:46px;width:5.2em;text-align:center;letter-spacing:12px;padding:10px;border-radius:14px;
  border:2px solid #e8c35a;background:#1c120b;color:#fff}
#join-ov .jo-err{color:#ff8a7a;font-size:20px;min-height:26px}
#join-ov .jo-seats{display:flex;flex-wrap:wrap;gap:18px;justify-content:center;max-width:900px}
#join-ov button{font:600 28px Georgia,serif;padding:20px 30px;border-radius:20px;border:2px solid #e8c35a;
  background:#3a1d0b;color:#ffe7a3;cursor:pointer;min-width:240px}
#join-ov button.jo-tv{background:#16263a;border-color:#7fb2e8;color:#d6e9ff}
#join-ov button:active{transform:scale(.97)}
#join-badge{position:fixed;left:10px;bottom:8px;z-index:9000;font:600 15px Georgia,serif;color:#ffe7a3;
  background:rgba(20,12,6,.8);border:1px solid #8a6a2a;border-radius:10px;padding:6px 12px;cursor:pointer}
#join-switch{position:fixed;right:10px;bottom:8px;z-index:9000;font:600 13px Georgia,serif;color:#ffe7a3;
  background:rgba(20,12,6,.75);border:1px solid #8a6a2a;border-radius:10px;padding:5px 10px;cursor:pointer;opacity:.75}
</style>
<script>/* @MARK@-JOIN */
(function () {
  var qs = new URLSearchParams(location.search);
  var tokMeta = document.querySelector('meta[name="dnd-token"]');
  var tok = (tokMeta && tokMeta.getAttribute('content')) || 'local';
  var h = 7; for (var i = 0; i < tok.length; i++) h = (h * 31 + tok.charCodeAt(i)) >>> 0;
  var CODE = String(1000 + (h % 9000));
  var KEY = 'dnd_join';
  function saved() { try { return JSON.parse(localStorage.getItem(KEY) || 'null'); } catch (_) { return null; } }
  function save(seat) { try { localStorage.setItem(KEY, JSON.stringify({code: CODE, seat: seat})); } catch (_) {} }
  function seatUrl(seat) {
    if (seat === 'tv') return '/';
    if (seat === '*all*') return '/?view=input&char=';
    return '/?char=' + encodeURIComponent(seat);
  }
  function changeSeat() { try { localStorage.removeItem(KEY); } catch (_) {} location.href = '/?join=1'; }
  var bound = qs.has('char') || qs.has('character') || qs.get('view') === 'input';

  if (bound) {   // a player view: offer a way back to the picker
    window.addEventListener('load', function () {
      var b = document.createElement('button');
      b.id = 'join-switch'; b.textContent = '🔄 Change seat';
      b.addEventListener('click', changeSeat);
      document.body.appendChild(b);
    });
    return;
  }

  var s = saved();
  if (!qs.has('join') && s && s.code === CODE) {
    if (s.seat !== 'tv') { location.replace(seatUrl(s.seat)); return; }
    showBadge(); return;
  }
  if (!qs.has('join') && qs.get('role') === 'tv') { save('tv'); showBadge(); return; }
  buildOverlay();

  function showBadge() {
    window.addEventListener('load', function () {
      var b = document.createElement('div');
      b.id = 'join-badge';
      b.textContent = 'Join: ' + location.host + '  ·  code ' + CODE;
      b.title = 'Tap to change what this screen is';
      b.addEventListener('click', changeSeat);
      document.body.appendChild(b);
    });
  }

  function buildOverlay() {
    var ov = document.createElement('div');
    ov.id = 'join-ov';
    ov.innerHTML = '<h1>⚔️ Join the game</h1><p>Type the game code from the TV</p>'
      + '<input id="jo-code" inputmode="numeric" maxlength="4" autocomplete="off" placeholder="----">'
      + '<div class="jo-err" id="jo-err"></div>';
    document.body.appendChild(ov);
    var inp = ov.querySelector('#jo-code');
    var err = ov.querySelector('#jo-err');
    setTimeout(function () { try { inp.focus(); } catch (_) {} }, 200);
    inp.addEventListener('input', function () {
      inp.value = inp.value.replace(/\D/g, '').slice(0, 4);
      err.textContent = '';
      if (inp.value.length === 4) {
        if (inp.value === CODE) { inp.blur(); pickSeat(ov); }
        else { err.textContent = 'That is not this game’s code. Try again!'; inp.value = ''; }
      }
    });
  }

  function pickSeat(ov) {
    ov.innerHTML = '<h1>Who are you?</h1><p>Pick your hero, or make this the big TV screen</p>'
      + '<div class="jo-seats" id="jo-seats"><p>Loading heroes…</p></div>';
    var box = ov.querySelector('#jo-seats');
    var tries = 0;
    (function fill() {
      var names = (typeof _modePlayersCache !== 'undefined' && _modePlayersCache) || [];
      if (!names.length && tries++ < 40) { setTimeout(fill, 250); return; }
      box.innerHTML = '';
      names.forEach(function (n) { box.appendChild(btn('🧑 ' + n, n, '')); });
      if (names.length > 1) box.appendChild(btn('🎮 All heroes (one device)', '*all*', ''));
      box.appendChild(btn('📺 TV / DM screen', 'tv', 'jo-tv'));
    })();
    function btn(label, seat, cls) {
      var b = document.createElement('button');
      b.textContent = label; if (cls) b.className = cls;
      b.addEventListener('click', function () {
        save(seat);
        if (seat === 'tv') {
          if (location.search) { location.replace('/'); return; }
          ov.remove(); showBadge(); window.dispatchEvent(new Event('load'));
        } else {
          location.replace(seatUrl(seat));
        }
      });
      return b;
    }
  }
})();
</script>
</body>""".replace('@MARK@', MARK)

# ── Patch 19: TV map view — settings bar on top, smaller map, clearer labels ──
# The battle map used to hide the settings column. With the map showing, the
# settings now sit in one row across the top; the map is a bit narrower.
HTML_TVBAR_OLD = '</body>'
HTML_TVBAR_NEW = r"""<style>/* @MARK@-TVBAR */
  body.dnd-map-on:not(.input-only) #audio-controls {
    opacity: 1 !important; pointer-events: auto !important;
    top: 8px !important; left: 220px; right: 20px; flex-direction: row; flex-wrap: wrap;
    align-items: center; justify-content: center; gap: 6px 22px; z-index: 32;
    background: rgba(18, 11, 6, .82); border: 1px solid #5a4424; border-radius: 12px; padding: 6px 14px; }
  body.dnd-map-on:not(.input-only) #audio-controls .audio-row:not([hidden]) { display: flex !important; }
  body.dnd-map-on:not(.input-only) #audio-controls #controls-toggle-row { display: none !important; }
  body.dnd-map-on:not(.input-only) #audio-controls .audio-label { font-size: 14px !important; color: #ecd7a4 !important; opacity: 1 !important; letter-spacing: .08em; }
  body.dnd-map-on:not(.input-only) #scene-indicator { opacity: 0 !important; }
  body.dnd-map-on:not(.input-only) #dnd-map-frame { top: 64px !important; height: calc(100vh - 88px) !important;
    width: calc(54vw - 220px) !important; }
  body.dnd-map-on:not(.input-only) #text-scroll { padding-left: calc(54vw + 24px) !important; padding-top: 64px !important; }
  body.dnd-map-on:not(.input-only) #input-panel { left: calc(54vw + 24px) !important; }
</style>
<script>/* @MARK@-VOICEROW: narrator voice picker in the settings */
(function () {
  try {
    if (typeof _TTS_AVAILABLE === 'undefined' || !_TTS_AVAILABLE) return;
    var panel = document.getElementById('audio-controls');
    var theme = document.getElementById('theme-row');
    if (!panel) return;
    var voices = (_TTS_VOICES_MALE || []).concat(_TTS_VOICES_FEMALE || []);
    if (!voices.length) return;
    var row = document.createElement('div');
    row.className = 'audio-row'; row.id = 'voice-row'; row.title = 'Narrator voice';
    row.innerHTML = '<span class="audio-label">Voice</span>';
    var sel = document.createElement('select');
    sel.className = 'theme-label theme-select'; sel.setAttribute('aria-label', 'Narrator voice');
    voices.forEach(function (v) { var o = document.createElement('option'); o.value = v; o.textContent = v; sel.appendChild(o); });
    sel.value = _ttsVoice;
    sel.addEventListener('change', function () { _ttsSaveVoice(sel.value); });
    row.appendChild(sel);
    panel.insertBefore(row, theme || null);
  } catch (e) { console.warn('voice row', e); }
})();
</script>
</body>""".replace('@MARK@', MARK)

# Sidebar: "2nd Wind" looked like "and Wind" in the TV font, and the spell-slot
# row was just a Roman numeral. Spell it out for the kids.
HTML_SWIND_OLD = "    feats.push(p.second_wind ? '2nd Wind ✓' : '2nd Wind ✗');"
HTML_SWIND_NEW = "    feats.push(p.second_wind ? 'Second Wind (self-heal) ✓' : 'Second Wind (used) ✗');   // @MARK@".replace('@MARK@', MARK)
HTML_SLOTLBL_OLD = "        lbl.textContent = ROMAN[+lvl] || lvl;"
HTML_SLOTLBL_NEW = "        lbl.textContent = 'Spells ' + (ROMAN[+lvl] || lvl);   // @MARK@".replace('@MARK@', MARK)

# ── Patch: send.py --dice-request --wait prints the roll results (the hosted DM
#    can't go digging through the log for them) ──
SEND_WAIT_OLD = '''                    if st.get("complete"):
                        print(f"send.py: all rolls received.", file=sys.stderr)
                        break'''
SEND_WAIT_NEW = f'''                    if st.get("complete"):
                        print(f"send.py: all rolls received.", file=sys.stderr)
                        # {MARK}-ROLLS: print the results so the DM sees the numbers
                        try:
                            time.sleep(0.3)
                            with open(rt("text_log.json"), encoding="utf-8") as _lf:
                                _log = json.load(_lf)
                            _want = [c.lower() for c in pending]
                            _hits = []
                            for _e in reversed(_log[-40:]):
                                _t = str(_e.get("text", ""))
                                if _e.get("dice") and any(_t.lower().startswith(w) for w in _want) \\
                                        and (not args.label or args.label.lower() in _t.lower()):
                                    _hits.append(_t)
                                    if len(_hits) >= len(_want):
                                        break
                            for _t in reversed(_hits):
                                print("ROLL: " + _t, flush=True)
                        except Exception as _e2:
                            print(f"send.py: rolled, but couldn't read the result ({{_e2}})", file=sys.stderr)
                        break'''

# ── Patch: optional stdin never hangs (an unattended DM's shell leaves stdin open) ──
SEND_STDIN_OLD = '''    else:
        text = "" if sys.stdin.isatty() else sys.stdin.read()'''
SEND_STDIN_NEW = f'''    else:   # {MARK}-STDIN: only read when text is actually there (or arrives within 2 s)
        text = ""
        if not sys.stdin.isatty():
            try:
                import select as _sel
                if _sel.select([sys.stdin], [], [], 2.0)[0]:
                    text = sys.stdin.read()
            except Exception:
                text = ""'''

PATCHES = {
    "tts.py": [("replace", TTS_MAIN_OLD, TTS_APPEND + "\n\n" + TTS_MAIN_OLD)],
    "start-display.sh": [("replace", CERTSRV_OLD, CERTSRV_NEW)],
    "send.py": [("replace", SEND_WAIT_OLD, SEND_WAIT_NEW), ("replace", SEND_STDIN_OLD, SEND_STDIN_NEW)],
    "dnd-display-app.py": [
        ("replace", APP_OLD, APP_NEW),
        ("replace", APP_TTSERR_OLD, APP_TTSERR_NEW),
        ("replace", APP_CHAROK_OLD, APP_CHAROK_NEW),
        ("replace", APP_ANYROLL_OLD, APP_ANYROLL_NEW),
        ("replace", APP_ANYREG_OLD, APP_ANYREG_NEW),
        ("replace", APP_GATE_OLD, APP_GATE_NEW),
        ("replace", APP_HTTPTOO_OLD, APP_HTTPTOO_NEW),
        ("replace", APP_MAP_OLD, APP_MAP_NEW),
        ("replace", APP_MAPNOTE1_OLD, APP_MAPNOTE1_NEW),
        ("replace", APP_MAPNOTE2_OLD, APP_MAPNOTE2_NEW),
        ("replace", APP_TLSFIX_OLD, APP_TLSFIX_NEW),
        ("replace", APP_DUAL_OLD, APP_DUAL_NEW),
        ("replace", APP_CLASSIC_OLD, APP_CLASSIC_NEW),
        ("replace", APP_TABLE_OLD, APP_TABLE_NEW),
        ("replace", APP_QAPPEND_OLD, APP_QAPPEND_NEW),
        ("replace", APP_TURNSTAMP_OLD, APP_TURNSTAMP_NEW),
    ],
    "templates/index.html": [
        ("replace", HTML_META_OLD, HTML_META_NEW),
        ("replace", HTML_VOICES_OLD, HTML_VOICES_NEW),
        ("replace", HTML_GROUPS_OLD, HTML_GROUPS_NEW),
        ("replace", HTML_MIC_BTN_OLD, HTML_MIC_BTN_NEW),
        ("replace", HTML_MIC_JS_OLD, HTML_MIC_JS_NEW),
        ("replace", HTML_PTT_CSS_OLD, HTML_PTT_CSS_NEW),
        ("replace", HTML_AUTOQ_CALL_OLD, HTML_AUTOQ_CALL_NEW),
        ("replace", HTML_AUTOQ_FN_OLD, HTML_AUTOQ_FN_NEW),
        ("replace", HTML_TYPE_END_OLD, HTML_TYPE_END_NEW),
        ("replace", HTML_FLUSH_FOR_OLD, HTML_FLUSH_FOR_NEW),
        ("replace", HTML_SPEED_OLD, HTML_SPEED_NEW),
        ("replace", HTML_INSTANT_DONE_OLD, HTML_INSTANT_DONE_NEW),
        ("replace", HTML_STREAM_FN_OLD, HTML_STREAM_FN_NEW),
        ("replace", HTML_STREAM_CLICK_OLD, HTML_STREAM_CLICK_NEW),
        ("replace", HTML_DICE_VAR_OLD, HTML_DICE_VAR_NEW),
        ("replace", HTML_DICE_RES_OLD, HTML_DICE_RES_NEW),
        ("replace", HTML_DICE_MSG_OLD, HTML_DICE_MSG_NEW),
        ("replace", HTML_SCROLL_OLD, HTML_SCROLL_NEW),
        ("replace", HTML_TABS_OLD, HTML_TABS_NEW),
        ("replace", HTML_SKILLS_CSS_OLD, HTML_SKILLS_CSS_NEW),
        ("replace", HTML_SKILLS_HTML_OLD, HTML_SKILLS_HTML_NEW),
        ("replace", HTML_SKILLS_JS_OLD, HTML_SKILLS_JS_NEW),
        ("replace", HTML_SPELLCSS_OLD, HTML_SPELLCSS_NEW),
        ("replace", HTML_CHARBIND_VAR_OLD, HTML_CHARBIND_VAR_NEW),
        ("replace", HTML_CHARBIND_TABS_OLD, HTML_CHARBIND_TABS_NEW),
        ("replace", HTML_TABLET_CSS_OLD, HTML_TABLET_CSS_NEW),
        ("replace", HTML_TABLET_JS_OLD, HTML_TABLET_JS_NEW),
        ("replace", HTML_MAP_OLD, HTML_MAP_NEW),
        ("replace", HTML_NARRATE_OLD, HTML_NARRATE_NEW),
        # HTML_JOIN (patch 18) retired: joining now happens on the new "/" page (table.py)
        ("replace", HTML_TVBAR_OLD, HTML_TVBAR_NEW),
        ("replace", HTML_SWIND_OLD, HTML_SWIND_NEW),
        ("replace", HTML_SLOTLBL_OLD, HTML_SLOTLBL_NEW),
    ],
}


def apply(d: Path) -> int:
    rc = 0
    kit = Path(__file__).resolve().parent
    for src, dst in EXTRA_FILES.items():
        if (kit / src).exists():
            (d / dst).parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(kit / src, d / dst)
            print(f"  + {dst}: copied from kit")
        else:
            print(f"  ! {src} missing from the kit"); rc = 1
    for rel, ops in PATCHES.items():
        f = d / rel
        text = f.read_text(encoding="utf-8")
        orig = f.with_suffix(f.suffix + ".orig")
        if not orig.exists() and MARK not in text:
            shutil.copy2(f, orig)
        # Always rebuild from the stock file, so changing a patch in this kit
        # replaces the old version instead of stacking a second copy on top.
        # (If the plugin was updated, the update replaced the file, and a stale
        # .orig from the old version would be wrong: detect that and re-snapshot.)
        if orig.exists() and MARK not in text and text != orig.read_text(encoding="utf-8"):
            shutil.copy2(f, orig)
        base = orig.read_text(encoding="utf-8") if orig.exists() else text
        new, added = base, 0
        for kind, old, repl in ops:
            if repl in new:
                continue                              # this op is already in
            if old not in new:
                print(f"  ! {rel}: anchor not found — plugin version changed; patch needs updating:\n      {old.splitlines()[0]}")
                rc = 1
                new = None
                break
            new = new.replace(old, repl, 1)
            added += 1
        if new is None:
            continue
        if new != text:
            f.write_text(new, encoding="utf-8")
            print(f"  + {rel}: {added} patch(es) applied (original at {orig.name})")
        else:
            print(f"  = {rel}: already patched (up to date)")
    return rc


def check(d: Path) -> None:
    for rel in PATCHES:
        text = (d / rel).read_text(encoding="utf-8")
        print(f"  {rel}: {'patched' if MARK in text else 'unpatched'}")
    print(f"  backend config: {CONF if CONF.exists() else '(none — Gemini/browser voices)'}")
    if CONF.exists():
        print("   ", CONF.read_text().strip())


def revert(d: Path) -> None:
    for rel in PATCHES:
        f = d / rel
        orig = f.with_suffix(f.suffix + ".orig")
        if orig.exists():
            shutil.copy2(orig, f)
            print(f"  - {rel}: restored from {orig.name}")
        else:
            print(f"  ? {rel}: no backup found (never patched?)")


def configure(url: str, voice: str | None) -> None:
    CONF.parent.mkdir(parents=True, exist_ok=True)
    conf = {"backend": "xtts", "url": url.rstrip("/")}
    if voice:
        conf["voice"] = voice
    CONF.write_text(json.dumps(conf, indent=2) + "\n", encoding="utf-8")
    os.chmod(CONF, 0o600)
    print(f"  wrote {CONF}: {conf}")
    print("  restart the display (/dm:dnd display stop, then start) to pick it up.")


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--check", action="store_true")
    ap.add_argument("--revert", action="store_true")
    ap.add_argument("--configure", metavar="URL", help="XTTS server URL, e.g. http://192.168.0.50:5002")
    ap.add_argument("--voice", help="default narrator voice name (with --configure)")
    ap.add_argument("--gemini", action="store_true", help="remove the backend config (back to Gemini/browser voices)")
    a = ap.parse_args()
    d = display_dir()
    print(f"display dir: {d}")
    if a.gemini:
        if CONF.exists():
            CONF.unlink(); print(f"  removed {CONF}")
        return 0
    if a.configure:
        configure(a.configure, a.voice)
        return 0
    if a.check:
        check(d); return 0
    if a.revert:
        revert(d); return 0
    return apply(d)


if __name__ == "__main__":
    raise SystemExit(main())
