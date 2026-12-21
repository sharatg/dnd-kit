"""Table front end: admin console, join-by-code, TV screen and hero pads.

Registered by the patched dnd-display-app.py. Pages:
    /            join page (enter the code, pick a seat)
    /console     admin console (set up the game, start it, see who joined)
    /tv          the shared TV screen
    /play        a hero's iPad (?heroes=Name or Name,Other)
    /classic     the old all-in-one page (kept for the DM / debugging)

Game settings live in <runtime>/table_game.json. When the game starts they are
also written to <campaign>/table-settings.json so the DM can read them.
"""
from __future__ import annotations

import hashlib
import hmac

import json
import os
import re
import sys
import urllib.parse
import secrets
import threading
import time
from pathlib import Path
from typing import Callable, Optional

from flask import abort, g, jsonify, make_response, redirect, render_template, request, send_from_directory

ONLINE_SECS = 45

DEFAULTS = {
    "name": "",
    "campaign": "",
    "campaign_mode": "continue",    # continue | new
    "new_name": "",                 # new campaign: its name
    "new_idea": "",                 # new campaign: the pitch
    "players": [],                  # new campaign: who is playing (heroes get made at the table)
    "module": None,                 # new campaign: uploaded adventure {path, name, size}
    "libraries": [],                # reference libraries (a setting, lore) the DM may draw on, by id
    "tone": "adventurous",          # cozy | adventurous | spooky | silly
    "rating": "kids",               # kids (G) | pg | pg13 | r
    "map_style": "classic",         # battle map look: classic (flat) | painted (textures and light, on trial)
    "map_fx": "simple",             # spell effects on the painted map: simple (the map's own) | engine (ultra-elements, on trial)
    "map_vision": "off",            # line of sight: off (players see every token) | party (only what the heroes can see)
    "difficulty": "standard",       # easy | standard | hard
    "permissiveness": "generous",   # strict | balanced | generous
    "dice": "players",              # players (kids tap to roll) | dm (DM rolls everything)
    "voice": "",
    "voice_engine": "",             # local (this computer) | openai (gpt-realtime-2) | elevenlabs; "" = whatever is set up
    "voice_openai": "",             # narrator voice when OpenAI speaks
    "voice_eleven": "",             # narrator voice when ElevenLabs speaks (a voice name from the account)
    "eleven_model": "eleven_flash_v2_5",
    "hear_engine": "device",        # device (the iPad listens) | openai (gpt-realtime-whisper)
    "turn_seconds": 0,              # 0 = no timer
    "narrate_tv": True,
    "sfx": True,
    "heroes": [],
    "image_model": "gpt-image-2",
    "portraits": True,
    "image_style": "Storybook watercolor illustration, soft ink outlines, warm light, painted paper texture, friendly and expressive faces",              # make NPC pictures ahead of time
    "auto_host": True,              # the DM runs by itself in the background (host.py)
    "dm_effort": "low",             # low (quick) | medium (balanced) | high (thorough)
    "image_quality": "medium",      # low | medium | high
    "claude_cap": 15,               # DM (Claude) dollars per game before turns stop (0 = no cap)
    "dm_memory": "fresh",           # fresh (reads the transcript each session) | continue (one long conversation)
    "spend_cap": 10,                # OpenAI dollars per game before voice, Talk and pictures stop (0 = no cap)
    "scene_pics": "key",            # off | key (session openings, fights, arrivals, reveals, victories) | often
    "host_session": "",             # that DM's conversation id
    "host_campaign": "",            # campaign the conversation belongs to
    "host_created": False,          # has that conversation actually been created yet
    "welcomed": [],                 # people the DM already knows are playing
    "host_sessions": {},            # per campaign: {"session": id, "created": bool}; each game keeps its own DM
    "gen": 1,                       # bumps when the live game switches campaign; screens from before must re-join
    "guidance": [],                 # owner's private notes to the DM: {id, text, when, standing, at, status}
    "status": "draft",              # draft | live | ending (DM saving) | ended
    "code": "",
    "begun": False,
    "started_at": 0,
}
EDITABLE = ("name", "campaign", "campaign_mode", "new_name", "new_idea", "players", "tone", "rating", "difficulty", "permissiveness",
            "dice", "voice", "voice_engine", "voice_openai", "voice_eleven", "eleven_model", "hear_engine", "turn_seconds", "narrate_tv", "sfx", "heroes",
            "image_model", "portraits", "image_style", "auto_host", "dm_effort", "scene_pics", "image_quality", "spend_cap", "claude_cap", "dm_memory", "libraries", "map_style", "map_vision", "map_fx")
CHOICES = {
    "tone": {"cozy", "adventurous", "spooky", "silly"},
    "rating": {"kids", "pg", "pg13", "r"},
    "difficulty": {"easy", "standard", "hard"},
    "permissiveness": {"strict", "balanced", "generous"},
    "dice": {"players", "dm"},
    "campaign_mode": {"continue", "new"},
    "dm_effort": {"low", "medium", "high"},
    "scene_pics": {"off", "key", "often"},
    "image_quality": {"low", "medium", "high"},
    "map_style": {"classic", "painted"},
    "map_vision": {"off", "party"},
    "map_fx": {"simple", "engine"},
    "dm_memory": {"fresh", "continue"},
    "voice_engine": {"local", "openai", "elevenlabs"},
    "hear_engine": {"device", "openai"},
}


def register(app, *, token_ok: Callable[[], bool], get_stats: Callable[[], dict],
             broadcast: Callable[[dict], None], begin_story: Callable[[str], None],
             read_voice: Callable[[], str], write_voice: Callable[[str], bool],
             voices: Callable[[], list], lan_token: Optional[str], state_file: str,
             campaigns_dir: str, tts_available: bool,
             clear_table: Optional[Callable[[], None]] = None,
             switch_campaign: Optional[Callable[..., None]] = None,
             clear_inputs: Optional[Callable[[], None]] = None,
             consumed: Optional[Callable[[], None]] = None,
             set_threshold: Optional[Callable[[int], None]] = None,
             display_dir: str = "", tts=None, text_log=None):
    lock = threading.Lock()
    devices: dict = {}          # device id -> {seat, heroes, ip, last, kicked}
    camp_root = Path(campaigns_dir)
    import library
    libs = library.Libraries(os.path.join(str(camp_root.parent), "libraries"))

    def game_libs() -> list:
        return [x for x in game.get("libraries") or [] if libs.exists(x)]

    def load() -> dict:
        try:
            with open(state_file, encoding="utf-8") as f:
                g = json.load(f)
        except Exception:
            g = {}
        out = dict(DEFAULTS)
        out.update({k: v for k, v in g.items() if k in DEFAULTS})
        return out

    game = load()
    try:
        import openai_voice as oai
    except Exception as _e:
        oai = None
        print("  (OpenAI voice disabled:", _e, ")")
    try:
        import eleven_voice as el
    except Exception as _e:
        el = None
        print("  (ElevenLabs voice disabled:", _e, ")")
    host = None
    try:
        import host as _host_mod

        def _save_host_session(sid):
            with lock:
                camp = game.get("campaign", "")
                cur = game.setdefault("host_sessions", {}).get(camp) or {}
                game["host_sessions"][camp] = {"session": sid,
                                               "created": bool(cur.get("created")) and cur.get("session") == sid}
                game["host_session"], game["host_campaign"] = sid, camp
                game["host_created"] = game["host_sessions"][camp]["created"]
                save()

        def _host_created():
            with lock:
                camp = game.get("campaign", "")
                game.setdefault("host_sessions", {}).setdefault(camp, {"session": game.get("host_session")})["created"] = True
                game["host_created"] = True
                save()

        host = _host_mod.Host(runtime_dir=os.path.dirname(state_file), display_dir=display_dir,
                              data_dir=str(Path(campaigns_dir).parent), broadcast=broadcast,
                              consumed=consumed or (lambda: None), save_session=_save_host_session)
        host.on_created = _host_created

        def _blocked():
            if game.get("status") == "ending":          # always let the closing save run
                return ""
            cap = float(game.get("claude_cap") or 0)
            if cap and game.get("started_at"):
                import claude_spend
                if claude_spend.since(os.path.dirname(state_file), game["started_at"])["usd"] >= cap:
                    return "This game's Claude limit is used up. Raise it in the console to keep playing."
            return ""

        def _read_first():
            import transcript
            return transcript.brief(camp_root, game.get("campaign", ""))
        host.blocked, host.read_first = _blocked, _read_first

        def _take_guidance():
            """Owner notes waiting for the players' next move go in front of that batch."""
            with lock:
                held = [g for g in game.get("guidance", []) if g.get("status") == "waiting"
                        and g.get("campaign", game.get("campaign")) == game.get("campaign")]
                for g in held:
                    g["status"] = "delivered"
                    g["delivered_at"] = time.time()
                if held:
                    save()
            if held:
                try:
                    broadcast({"table_guidance": True})
                except Exception:
                    pass
            return "\n".join("[Everybody]: " + guidance_line(g) for g in held)

        host.campaign = lambda: game.get("campaign", "")
        host.libraries = lambda: game_libs()
        host.annotate = lambda b: annotate_moves(b)
        host.take_guidance = _take_guidance

        def _expected():
            """Heroes whose moves end the short wait before a turn: the one whose turn it is in a fight,
            otherwise every hero with a screen open right now."""
            now = time.time()
            up = {h.lower(): h for h in shown()}
            with lock:
                here = {up[h.lower()] for d in devices.values() if d["seat"] == "hero" and not d.get("kicked")
                        and now - d["last"] < ONLINE_SECS for h in d["heroes"] if h.lower() in up}
            if not any(k in up for k in list(host.moves)):
                return []          # only answers from players still making a hero: nobody in play is being waited for
            cur = str(((get_stats() or {}).get("turn_order") or {}).get("current") or "")
            mine = [h for h in here if h.lower() == cur.lower()]
            return mine or sorted(here)
        host.expected = _expected
    except Exception as _e:   # the console still works; the DM just has to be hosted by hand
        print("  (table host disabled:", _e, ")")

    def host_up(fresh: bool) -> None:
        if not host or not game.get("auto_host"):
            return
        if set_threshold:
            set_threshold(1)          # every move goes to the DM as soon as it's sent
        host.effort = game.get("dm_effort") or ""
        host.scene_pics = game.get("scene_pics") or "key"
        mine = (game.get("host_sessions") or {}).get(game.get("campaign", "")) or {}
        sid = mine.get("session")
        if game.get("dm_memory") == "fresh" and not game.get("begun"):
            fresh = True
        host.start(session=sid if sid and not fresh else None, fresh=fresh or not sid,
                   armed=bool(game.get("begun")), created=bool(mine.get("created")))
    if game.get("rating") == "teens":
        game["rating"] = "pg13"
    for _g in game.get("guidance", []):          # notes from before notes were per game belong to this one
        _g.setdefault("campaign", game.get("campaign", ""))
    if game.get("host_session") and game.get("host_campaign") and not game.get("host_sessions"):
        game["host_sessions"] = {game["host_campaign"]: {"session": game["host_session"],
                                                         "created": bool(game.get("host_created"))}}
    secrets_file = os.path.join(os.path.dirname(state_file), "table_secrets.json")

    def read_secrets() -> dict:
        try:
            with open(secrets_file, encoding="utf-8") as f:
                return json.load(f)
        except Exception:
            return {}

    def write_secrets(d: dict) -> None:
        fd = os.open(secrets_file + ".tmp", os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(d, f)
        os.replace(secrets_file + ".tmp", secrets_file)
        os.chmod(secrets_file, 0o600)

    def engine() -> str:
        return tts.engine() if tts is not None and hasattr(tts, "engine") else "local"

    def voice_now() -> str:
        return tts.default_now() if engine() in ("openai", "elevenlabs") else game["voice"]

    def apply_engine() -> None:
        """Point the narrator at the chosen engine; a local voice is saved with its campaign."""
        if tts is not None and hasattr(tts, "set_engine"):
            try:
                tts.set_engine(game["voice_engine"] or tts.engine(), game["voice_openai"], game["voice_eleven"], game["eleven_model"])
            except TypeError:                     # an older engine switch without ElevenLabs
                tts.set_engine(game["voice_engine"] or tts.engine(), game["voice_openai"])
        if game["voice"] and engine() == "local":
            write_voice(game["voice"])

    def save() -> None:
        tmp = state_file + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(game, f, indent=2)
        os.replace(tmp, state_file)

    def write_campaign_settings() -> None:
        if not game.get("campaign"):
            return
        d = camp_root / game["campaign"]
        if not d.is_dir():
            return
        keep = {k: game[k] for k in EDITABLE}
        keep["status"] = game["status"]
        keep["updated"] = time.strftime("%Y-%m-%d %H:%M")
        try:
            (d / "table-settings.json").write_text(json.dumps(keep, indent=2), encoding="utf-8")
        except OSError:
            pass

    def lan_host() -> str:
        """This PC's address on the home network (no packet is sent)."""
        import socket
        try:
            s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            s.connect(("192.168.0.1", 9))
            ip = s.getsockname()[0]
            s.close()
            return os.environ.get("DND_PUBLIC_HOST") or f"{ip}"
        except OSError:
            return ""

    def slug(name: str) -> str:
        out = "".join(c if c.isalnum() else "-" for c in name.lower())
        while "--" in out:
            out = out.replace("--", "-")
        return out.strip("-")[:48]

    def seats() -> list:
        """Names a device can pick on the join page."""
        if game["campaign_mode"] == "new":
            return list(game["players"])
        return list(game["heroes"])

    app.dnd_player_names = lambda: tuple(game["players"])      # someone without a hero may speak under their own name

    RATING_WORDS = {"kids": "Kids (G): no blood, no real scares, no swearing",
                    "pg": "PG: cartoon fights, mild peril", "pg13": "PG-13: real danger, mild language",
                    "r": "R: adults only; graphic violence, strong language and dark themes allowed"}

    def settings_line() -> str:
        return (f"tone {game['tone']}; rating {RATING_WORDS.get(game['rating'], game['rating'])}; "
                f"difficulty {game['difficulty']}; permissiveness {game['permissiveness']}; "
                f"dice: {'players tap to roll on their iPads' if game['dice'] == 'players' else 'the DM rolls everything'}; "
                f"narrator voice {voice_now() or 'unchanged'}")

    def guidance_line(g: dict) -> str:
        line = ("(Table console) Private guidance from the game's owner (the players can't see this; "
                "never mention or reveal it): " + g["text"])
        if g.get("when") == "now":
            line += " Act on this now: play it out this turn and end by asking the players what they do."
        else:
            line += " Work this in naturally as you answer the players' moves."
        if g.get("standing"):
            line += (" Keep it as a standing rule for this campaign: save it under ## DM Style Notes in "
                     "state.md with host_files.py.")
        return line

    def new_code() -> str:
        return str(1000 + secrets.randbelow(9000))

    def device_list() -> list:
        now = time.time()
        out = []
        for did, d in devices.items():
            if d.get("kicked"):
                continue
            out.append({"id": did, "seat": d["seat"], "heroes": d["heroes"], "ip": d["ip"],
                        "online": now - d["last"] < ONLINE_SECS,
                        "ago": int(now - d["last"]), "label": d.get("label", ""),
                        "voice": bool(d.get("voice"))})
        out.sort(key=lambda x: (x["seat"] != "tv", x["seat"]))
        return out

    DOING = ("typing", "talking", "away")
    left: dict = {}                      # hero -> when their player left the table
    shown_people = {"v": None}

    def people() -> list:
        """What each player is doing, for the other screens. Call with the lock. Never carries what they write."""
        now, best = time.time(), {}
        rank = {"typing": 4, "talking": 4, "here": 3, "away": 2, "left": 1}
        seen = [(h, "left", now - t) for h, t in left.items()]
        for d in devices.values():
            if d["seat"] != "hero" or d.get("kicked"):
                continue
            ago, st = now - d["last"], d.get("doing") or "here"
            if ago > (100 if st == "away" else ONLINE_SECS):     # browsers slow a hidden page's check-ins to one a minute
                st = "left"
            elif st in ("typing", "talking") and now - d.get("doing_at", 0) > 9:
                st = "here"
            seen += [(h, st, ago) for h in d["heroes"]]
        for h, st, ago in seen:
            if (st != "left" or ago < 900) and rank[st] > rank.get(best.get(h, ""), 0):
                best[h] = st
        return [{"name": h, "doing": best[h]} for h in sorted(best)]

    def push_people() -> list:
        with lock:
            now_ = people()
            new = now_ != shown_people["v"]
            shown_people["v"] = now_
        if new:
            broadcast({"table_people": now_})
        return now_

    def public() -> dict:
        """What every page may see: no code, no token."""
        out = {k: game[k] for k in ("name", "campaign", "tone", "rating", "status",
                                    "begun", "narrate_tv", "sfx", "voice", "heroes",
                                    "dice", "turn_seconds", "campaign_mode", "players")}
        out["seats"] = seats()
        out["owners"] = {h: w for h, w in sheets().items() if w}     # hero -> the player named on its sheet
        out["voice"] = voice_now() or read_voice() or ""
        out["voice_engine"] = engine()
        out["voice_fallback"] = bool(tts is not None and getattr(tts, "fallback_now", lambda: False)())   # OpenAI standing in for ElevenLabs
        out["hear_engine"] = game["hear_engine"] if hear_ready() else "device"
        return out

    def hear_ready() -> bool:
        return oai is not None and bool(oai.api_key())

    def push() -> None:
        with lock:
            pub = public()
            pub["seated"] = sorted({h for d in device_list() if d["online"] for h in d["heroes"]})
            pub["tv_online"] = any(d["online"] and d["seat"] == "tv" for d in device_list())
            pub["tv_voice"] = any(d["online"] and d["seat"] == "tv" and d["voice"] for d in device_list())
        broadcast({"table": pub})

    # ── who may do what ──────────────────────────────────────────────────
    # Scripts and the console use the full token. Joining with the game code only gives a
    # player token, which works on PLAYER_PATHS and nothing else. The console needs the PIN.
    player_token = hmac.new(lan_token.encode(), b"player", hashlib.sha256).hexdigest() if lan_token else ""
    # The DM runs as another user and only gets this token: it works on DM_PATHS and nothing else.
    dm_token = hmac.new(lan_token.encode(), b"dm", hashlib.sha256).hexdigest() if lan_token else ""
    DM_PATHS = {"/chunk", "/stats", "/clear", "/health", "/dice-request", "/map/dm", "/map/state", "/dm/portrait"}
    _dm_rt = os.environ.get("DND_DM_RUNTIME_DIR", "").strip()
    if _dm_rt and dm_token:
        try:
            os.makedirs(_dm_rt, exist_ok=True)
            with os.fdopen(os.open(os.path.join(_dm_rt, ".token"), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o640), "w") as f:
                f.write(dm_token)
            os.chmod(os.path.join(_dm_rt, ".token"), 0o640)
        except OSError as e:
            print("  (table: could not write the DM token:", e, ")")
    console_cookies: dict = {}           # session -> expiry (a restart signs everyone out)
    pin_bad = {"n": 0, "until": 0.0}
    PIN_FILE = os.path.expanduser("~/.config/claude-dnd/console-pin")
    PLAYER_PATHS = {"/game", "/game/hello", "/game/doing", "/game/spoken", "/game/bye", "/game/save", "/tts",
                    "/player-input/dice", "/player-input/ready", "/player-input/stage",
                    "/player-input/unstage", "/player-input/inspiration", "/map/move", "/map/undo", "/map/act", "/map/endturn",
                    "/hear/start"}
    PLAYER_PREFIXES = ("/hear/audio/", "/hear/stop/")

    def read_pin() -> str:
        try:
            with open(PIN_FILE, encoding="utf-8") as f:
                p = f.read().strip()
            if len(p) >= 4:
                return p
        except OSError:
            pass
        p = f"{secrets.randbelow(10**6):06d}"
        os.makedirs(os.path.dirname(PIN_FILE), exist_ok=True)
        with os.fdopen(os.open(PIN_FILE, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w") as f:
            f.write(p + "\n")
        return p

    if lan_token:
        read_pin()

    def console_ok() -> bool:
        if not lan_token:
            return True
        return console_cookies.get(request.cookies.get("dnd_console", ""), 0) > time.time()

    # ── limits on what a joined device can spend ─────────────────────────
    import speech_gate
    from collections import OrderedDict
    clips: OrderedDict = OrderedDict()   # (engine, voice, text) -> audio; each line is bought once
    making: dict = {}                    # key -> Event while that line is being made
    clip_lock = threading.Lock()
    CLIP_BYTES = 40_000_000
    recent = {"move": [], "hear": []}    # times (moves) / (time, seconds of audio)

    def over_cap() -> bool:
        cap = float(game.get("spend_cap") or 0)
        return bool(oai and cap and game.get("started_at") and oai.spend(game["started_at"])["usd"] >= cap)

    def player_tts():
        b = request.get_json(silent=True)
        if not isinstance(b, dict):
            return "bad request", 400
        text = str(b.get("text") or "").strip()
        if text not in speech_gate.allowed(text_log() if text_log else []):
            return "not a line from the story", 403
        b["voice"] = voice_now() or b.get("voice") or ""
        key = (engine(), b["voice"], text)
        for _ in range(2):
            with clip_lock:
                if key in clips:
                    clips.move_to_end(key)
                    r = make_response(clips[key])
                    r.headers["Content-Type"] = "audio/L16;codec=pcm;rate=24000"
                    r.headers["Cache-Control"] = "no-store"
                    return r
                wait = making.get(key)
                if wait is None:
                    if engine() == "openai" and over_cap():
                        return "spending limit reached", 422
                    making[key] = threading.Event()
                    g.clip = key
                    return None
            wait.wait(60)
        return "busy", 429

    @app.after_request
    def tb_keep_clip(resp):
        key = getattr(g, "clip", None)
        if key and resp.status_code == 200:
            data = resp.get_data()
            with clip_lock:
                clips[key] = data
                while sum(map(len, clips.values())) > CLIP_BYTES and len(clips) > 1:
                    clips.popitem(last=False)
        return resp

    @app.teardown_request
    def tb_clip_done(_e=None):
        key = getattr(g, "clip", None)
        if key:
            with clip_lock:
                ev = making.pop(key, None)
            if ev:
                ev.set()

    def player_move():
        if game["status"] != "live":
            return jsonify({"ok": False, "error": "No game is running."}), 409
        now = time.time()
        with lock:
            recent["move"][:] = [t for t in recent["move"] if now - t < 3600]
            if len(recent["move"]) >= 300 or sum(now - t < 60 for t in recent["move"]) >= 20:
                return jsonify({"ok": False, "error": "Too many moves at once. Wait a minute."}), 429
            recent["move"].append(now)
        return None

    @app.before_request
    def tb_gate():
        g.player = False
        g.dm = False
        # Only this computer (or an SSH tunnel to it) may talk to the table; refuse DNS-rebinding tricks.
        if request.host.rsplit(":", 1)[0] not in ("localhost", "127.0.0.1"):
            return "wrong host", 421
        if not lan_token:
            return None
        given = request.headers.get("X-DND-Token", "")
        if given and hmac.compare_digest(given.encode(), player_token.encode()):
            if request.path in PLAYER_PATHS or request.path.startswith(PLAYER_PREFIXES):
                g.player = True
                request.environ["HTTP_X_DND_TOKEN"] = lan_token
                if request.path == "/tts":
                    return player_tts()
                if request.path == "/player-input/stage":
                    return player_move()
        if given and dm_token and hmac.compare_digest(given.encode(), dm_token.encode()):
            if request.path not in DM_PATHS and not re.fullmatch(r"/dice-request/[0-9a-f]{6,32}", request.path):
                return jsonify({"ok": False, "error": "forbidden"}), 403
            g.dm = True
            request.environ["HTTP_X_DND_TOKEN"] = lan_token
            if request.method == "GET" and request.path.startswith("/dice-request/"):
                dm_waiting[request.path.rsplit("/", 1)[1][:24]] = time.time()     # the DM is still waiting on this roll
        if request.path == "/classic" and not console_ok():
            return redirect("/console")
        if request.path == "/audio-toggle" and request.method == "POST" and not (token_ok() or console_ok()):
            return jsonify({"ok": False, "error": "forbidden"}), 403
        return None

    dm_waiting: dict = {}          # dice request id -> when the DM last checked on it

    @app.after_request
    def tb_rolls_for_dm(resp):
        """The DM runs as another user and can't read our log: leave it the dice results, nothing else."""
        if _dm_rt and request.path == "/player-input/dice" and resp.status_code == 200:
            try:
                p = os.path.join(_dm_rt, "text_log.json")
                with os.fdopen(os.open(p + ".tmp", os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o640), "w", encoding="utf-8") as f:
                    json.dump([e for e in (text_log() if text_log else []) if e.get("dice")][-40:], f)
                os.chmod(p + ".tmp", 0o640)
                os.replace(p + ".tmp", p)
            except (OSError, TypeError, ValueError) as e:
                print("  (table: could not pass a roll to the DM:", e, ")")
        if request.path == "/player-input/dice" and resp.status_code == 200:
            # A roll that comes in after the DM stopped waiting must not be lost: hand it over as a move.
            b = request.get_json(force=True, silent=True) or {}
            rid, who = str(b.get("request_id", ""))[:24], str(b.get("character", ""))[:50]
            if rid and time.time() - dm_waiting.get(rid, 0) > 6 and game.get("status") == "live" and game.get("auto_host"):
                got = next((e["text"] for e in reversed(text_log() if text_log else []) if e.get("dice") and str(e.get("text", "")).startswith(who)), "")
                if got:
                    queue_dm(f"(Table console) A roll came in after you had stopped waiting for it: {got}. "
                             "Use this result now and carry on; do not ask for this roll again.")
        return resp

    @app.after_request
    def tb_echo_move(resp):
        """Put a player's words in the story feed as soon as they send them."""
        if request.path == "/player-input/stage" and resp.status_code == 204:
            b = request.get_json(force=True, silent=True) or {}
            who, text = str(b.get("character", ""))[:50].strip(), " ".join(str(b.get("text", "")).split())[:1000]
            if who and text:
                try:
                    app.test_client().post("/chunk", json={"player": who, "text": text},
                                           headers={"X-DND-Token": lan_token or ""})
                except Exception as e:
                    print("  (couldn't show a move:", e, ")")
        return resp

    def admin_ok() -> bool:
        return token_ok() and not g.player

    # ── invites (public players come in through the gateway with these) ──
    import invites as inv

    def heartbeat() -> None:
        """Travels the same road as the story, so a screen that stops hearing it knows its feed is dead."""
        while True:
            time.sleep(10)
            try:
                broadcast({"hb": 1})
            except Exception:
                pass
    threading.Thread(target=heartbeat, daemon=True).start()

    def sync_players() -> None:
        """The people with a player invite for this game are its players; nothing else adds one."""
        with lock:
            game["players"] = inv.players(game.get("campaign", ""))
            save()
        push()

    def invite_link(token: str) -> str:
        return (os.environ.get("DND_PUBLIC_ORIGIN") or "https://YOUR-ADDRESS") + "/i#" + token

    @app.route("/invites", methods=["GET", "POST"])
    def tb_invites():
        if not admin_ok():
            return jsonify({"ok": False, "error": "forbidden"}), 403
        if request.method == "POST":
            b = request.get_json(silent=True) or {}
            op, iid = b.get("op"), str(b.get("id", ""))
            try:
                if op == "add":
                    _, t = inv.add(b.get("name", ""), b.get("role", "player"), game.get("campaign", "") if game["status"] == "live" else "")
                    sync_players()
                    return jsonify({"ok": True, "link": invite_link(t)})
                if op == "relink":
                    t = inv.relink(iid)
                    sync_players()
                    return jsonify({"ok": bool(t), "link": invite_link(t) if t else ""})
                if op == "delete":
                    done = inv.delete(iid)
                    sync_players()
                    return jsonify({"ok": done})
                if op == "revoke":
                    return jsonify({"ok": inv.revoke(iid)})
            except ValueError as e:
                return jsonify({"ok": False, "error": str(e)}), 400
            return jsonify({"ok": False, "error": "unknown"}), 400
        return jsonify({"ok": True, "invites": inv.listing(game.get("campaign", ""))})

    # ── transcripts ──────────────────────────────────────────────────────
    import transcript as tr

    def on_line(entry: dict) -> None:
        try:
            tr.add(camp_root, game.get("campaign", ""), entry)
        except Exception as e:
            print("  (transcript not saved:", e, ")")
    app.dnd_on_line = on_line

    @app.route("/transcript")
    def tb_transcript():
        if not console_ok():
            return redirect("/console")
        camp, q = request.args.get("campaign") or game.get("campaign", ""), request.args.get("q", "")[:100]
        rows = tr.read(camp_root, camp, q)
        if request.args.get("download"):
            r = make_response("\n\n".join(("-- session " + time.strftime("%Y-%m-%d", time.localtime(x["at"])) + " --") if x["kind"] == "session"
                                          else tr.line_md(x) for x in rows))
            r.headers["Content-Type"] = "text/plain; charset=utf-8"
            r.headers["Content-Disposition"] = 'attachment; filename="transcript.txt"'
            return r
        r = make_response(render_template("table_transcript.html", rows=rows[-3000:], total=len(rows), camp=camp, q=q,
                                          camps=[c["id"] for c in campaigns()], line=tr.line_md,
                                          day=lambda t: time.strftime("%b %d, %Y", time.localtime(t))))
        r.headers["Cache-Control"] = "no-store"
        return r

    @app.route("/console/login", methods=["POST"])
    def tb_console_login():
        with lock:
            now = time.time()
            if now < pin_bad["until"]:
                return bad("Too many wrong tries. Wait a few minutes.", 429)
            if not hmac.compare_digest(str(body().get("pin", "")).strip().encode(), read_pin().encode()):
                pin_bad["n"] += 1
                if pin_bad["n"] >= 5:
                    pin_bad["n"], pin_bad["until"] = 0, now + 300
                return bad("That PIN isn't right.", 403)
            pin_bad["n"] = 0
            for k in [k for k, v in console_cookies.items() if v < now]:
                console_cookies.pop(k)
            sid = secrets.token_urlsafe(32)
            console_cookies[sid] = now + 30 * 86400
        r = make_response(jsonify({"ok": True}))
        r.set_cookie("dnd_console", sid, max_age=30 * 86400, httponly=True, samesite="Strict")
        return r

    def page(name: str, with_token: bool):
        return render_template(name, lan_token=(lan_token or "") if with_token else "",
                               needs_token="1" if lan_token else "0",
                               cloud="1" if request.headers.get("X-DND-Gateway") else "0",
                               narrator_voice=read_voice() or "",
                               tts_available=tts_available,
                               tts_voices=",".join(voices()),
                               game_live=(game.get("status") == "live"))

    # ── the talk button (gpt-realtime-whisper) ───────────────────────────
    # The page posts raw 24 kHz 16-bit audio while the button is held; the key stays here.
    @app.route("/hear/start", methods=["POST"])
    def tb_hear_start():
        if not token_ok():
            return bad("forbidden", 403)
        if oai is None or game["hear_engine"] != "openai":
            return bad("The OpenAI talk button is off.", 409)
        if game["status"] != "live":
            return bad("No game is running.", 409)
        if over_cap():
            return bad("This game's OpenAI limit is used up. Type your move instead.", 429)
        with lock:
            recent["hear"][:] = [x for x in recent["hear"] if time.time() - x[0] < 3600]
            if sum(x[1] for x in recent["hear"]) > 2400:      # 40 minutes of talking an hour
                return bad("The talk button needs a rest. Type your move instead.", 429)
        try:
            return jsonify({"ok": True, "id": oai.listen_start().id})
        except oai.VoiceError as e:
            return bad(str(e), e.status)

    @app.route("/hear/audio/<lid>", methods=["POST"])
    def tb_hear_audio(lid):
        if not token_ok():
            return bad("forbidden", 403)
        n = oai.listen_get(lid) if oai else None
        if n is None:
            return bad("not listening", 404)
        if (request.content_length or 0) > 500_000:
            return bad("too much audio at once", 413)
        try:
            data = request.get_data()
            with lock:
                recent["hear"].append((time.time(), len(data) / 48000))
            n.add(data)
        except (oai.VoiceError, OSError) as e:
            return bad(str(e), getattr(e, "status", 502))
        return jsonify({"ok": True, "text": n.text()})

    @app.route("/hear/stop/<lid>", methods=["POST"])
    def tb_hear_stop(lid):
        if not token_ok():
            return bad("forbidden", 403)
        try:
            return jsonify({"ok": True, "text": oai.listen_stop(lid, bool(body().get("cancel"))) if oai else ""})
        except (oai.VoiceError, OSError) as e:
            return bad(str(e), getattr(e, "status", 502))

    # ── pages ────────────────────────────────────────────────────────────
    @app.route("/")
    @app.route("/join")
    def tb_join():
        return page("table_join.html", False)

    @app.route("/console")
    def tb_console():
        r = make_response(page("table_console.html", True) if console_ok() else page("table_pin.html", False))
        r.headers["Cache-Control"] = "no-store"
        return r

    @app.route("/tv")
    def tb_tv():
        return page("table_tv.html", False)

    @app.route("/play")
    def tb_play():
        return page("table_play.html", False)

    # ── data ─────────────────────────────────────────────────────────────
    def campaigns() -> list:
        out = []
        if camp_root.is_dir():
            for d in sorted(camp_root.iterdir(), key=lambda p: -p.stat().st_mtime):
                if d.is_dir() and (d / "state.md").exists():
                    chars = sorted(p.stem for p in (d / "characters").glob("*.md")
                                   if not p.name.startswith((".", "_"))) \
                        if (d / "characters").is_dir() else []
                    title = d.name
                    try:
                        first = (d / "state.md").read_text(encoding="utf-8").splitlines()[0]
                        if first.startswith("#"):
                            title = first.lstrip("# ").strip() or d.name
                            if title.lower().startswith("campaign:"):
                                title = title[9:].strip() or d.name
                    except Exception:
                        pass
                    out.append({"id": d.name, "title": title, "heroes": chars})
        return out

    @app.route("/game")
    def tb_game():
        with lock:
            out = public()
            admin = token_ok() and bool(request.args.get("admin"))
            if admin and g.player:              # the TV shows the code and address; nothing more
                out["code"], out["join_host"] = game["code"], lan_host()
            elif admin:
                out["code"] = game["code"]
                out["devices"] = device_list()
                out["difficulty"] = game["difficulty"]
                out["permissiveness"] = game["permissiveness"]
                out["campaigns"] = campaigns()
                on = {h.lower() for d in out["devices"] if d["online"] for h in d["heroes"]}
                out["waiting"] = [i["name"] for i in inv.load()["invites"].values() if i.get("campaign") == game.get("campaign") and i["role"] == "player"
                                  and not i["revoked"] and not on & {i["name"].lower(), *[h.lower() for h in i.get("heroes") or []]}]
                out["voices"] = voices()
                out["voice_local"] = game["voice"]
                out["voice_openai"] = game["voice_openai"] or (oai.DEFAULT_VOICE if oai else "")
                out["voices_openai"] = list(oai.VOICES) if oai else []
                ev = sorted(el.voices()) if el and el.api_key() else []
                out["voices_eleven"] = ev
                out["voice_eleven"] = game["voice_eleven"] if game["voice_eleven"] in ev else (el.default_voice() if ev else "")
                out["eleven_models"] = [[k, v[0]] for k, v in el.MODELS.items()] if el else []
                out["eleven_model"] = game["eleven_model"]
                out["map_style"] = game.get("map_style") or "classic"
                out["map_vision"] = game.get("map_vision") or "off"
                out["map_fx"] = game.get("map_fx") or "simple"
                ek = el.api_key() if el else ""
                out["eleven_key"] = ("set, ends in " + ek[-4:]) if ek else ""
                out["voices_local"] = sorted(tts._LOCAL_VOICES) if tts is not None and hasattr(tts, "_LOCAL_VOICES") else voices()
                out["has_local"] = bool(tts is not None and hasattr(tts, "has_local") and tts.has_local())
                out["hear_engine"] = game["hear_engine"]
                if oai:
                    lt = time.localtime()
                    out["spend"] = {"game": oai.spend(game["started_at"] or time.time()),
                                    "month": oai.spend(time.mktime((lt.tm_year, lt.tm_mon, 1, 0, 0, 0, 0, 0, -1)))}
                out["started_at"] = game["started_at"]
                out["image_model"] = game["image_model"]
                out["portraits"] = game["portraits"]
                out["image_style"] = game["image_style"]
                out["host"] = host.status() if host else {"state": "off", "available": False}
                out["guidance"] = [dict(g) for g in game.get("guidance", [])
                                   if g.get("campaign", game.get("campaign")) == game.get("campaign")][-15:]
                out["notices"] = [n for n in notices if time.time() - n["at"] < 3 * 3600]
                out["auto_host"] = game["auto_host"]
                out["dm_effort"] = game.get("dm_effort", "low")
                out["spend_cap"] = game["spend_cap"]
                out["claude_cap"], out["dm_memory"] = game["claude_cap"], game["dm_memory"]
                import claude_spend
                rt_dir, lt2 = os.path.dirname(state_file), time.localtime()
                out["claude_spend"] = {"game": claude_spend.since(rt_dir, game["started_at"] or time.time()),
                                       "month": claude_spend.since(rt_dir, time.mktime((lt2.tm_year, lt2.tm_mon, 1, 0, 0, 0, 0, 0, -1)))}
                out["image_quality"] = game.get("image_quality", "medium")
                out["scene_pics"] = game.get("scene_pics", "key")
                out["new_name"] = game["new_name"]
                out["new_idea"] = game["new_idea"]
                m = game.get("module")
                out["module"] = {"name": m["name"], "size": m["size"]} if m and os.path.exists(m["path"]) else None
                out["libraries"] = game_libs()
                out["library_list"] = libs.listing()
                out["join_host"] = lan_host()
                out["narrator_voice"] = read_voice() or ""
                k = read_secrets().get("openai_api_key", "")
                out["openai_key"] = ("set, ends in " + k[-4:]) if k else ""
            out["seated"] = sorted({h for d in device_list() if d["online"] for h in d["heroes"]})
            out["tv_online"] = any(d["online"] and d["seat"] == "tv" for d in device_list())
            out["tv_voice"] = any(d["online"] and d["seat"] == "tv" and d["voice"] for d in device_list())
        stats = get_stats() or {}
        out["party"] = [p.get("name") for p in stats.get("players", []) if p.get("name") and not p.get("companion")]
        return jsonify(out)

    def bad(msg, code=400):
        return jsonify({"ok": False, "error": msg}), code

    def body() -> dict:
        return request.get_json(silent=True) or {}

    def apply_settings(b: dict) -> None:
        for k in EDITABLE:
            if k not in b:
                continue
            v = b[k]
            if k in CHOICES:
                if v in CHOICES[k]:
                    game[k] = v
            elif k in ("narrate_tv", "sfx", "portraits", "auto_host"):
                game[k] = bool(v)
            elif k in ("spend_cap", "claude_cap"):
                try:
                    game[k] = max(0, min(200, round(float(v), 2)))
                except (TypeError, ValueError, OverflowError):
                    pass
            elif k == "turn_seconds":
                try:
                    game[k] = max(0, min(600, int(v)))
                except (TypeError, ValueError):
                    pass
            elif k == "libraries":
                if isinstance(v, list):
                    game[k] = [x for x in dict.fromkeys(str(i) for i in v) if libs.exists(x)][:8]
            elif k == "players":
                pass                              # players come from the invites, never from the form
            elif k == "heroes":
                if isinstance(v, list):
                    clean = []
                    for h in v:
                        h = " ".join("".join(c for c in str(h) if c.isalnum() or c in " '-").split())[:40]
                        if h and h.lower() not in [x.lower() for x in clean]:
                            clean.append(h)
                    game[k] = clean[:8]
            elif k == "new_idea":
                game[k] = " ".join(str(v).split())[:600]
            elif k == "voice":
                if engine() == "openai" and oai and v in oai.VOICES:
                    game["voice_openai"] = v           # the TV's own voice menu
                elif engine() == "elevenlabs" and el and v in el.voices():
                    game["voice_eleven"] = v
                elif not v or v in voices() or v in getattr(tts, "_LOCAL_VOICES", ()):
                    game[k] = v or ""
            elif k == "voice_openai":
                if oai and v in oai.VOICES:
                    game[k] = v
            elif k == "voice_eleven":
                if el and (v in el.voices() or not el.api_key()):
                    game[k] = el.clean_name(v)
            elif k == "eleven_model":
                if el and v in el.MODELS:
                    game[k] = v
            elif k == "image_model":
                v = "".join(c for c in str(v) if c.isalnum() or c in "-._")[:60]
                game[k] = v or DEFAULTS["image_model"]
            elif k == "image_style":
                game[k] = " ".join(str(v).split())[:500]
            else:
                game[k] = str(v).strip()[:80]

    @app.route("/game/save", methods=["POST"])
    def tb_save():
        if not token_ok():
            return bad("forbidden", 403)
        with lock:
            apply_settings({k: v for k, v in body().items() if k == "voice"} if g.player else body())
            if host:
                host.effort = game.get("dm_effort") or ""      # takes effect from the next turn
                host.scene_pics = game.get("scene_pics") or "key"
            save()
            if game["status"] == "live":
                write_campaign_settings()
        apply_engine()
        push()
        return jsonify({"ok": True})

    @app.route("/game/start", methods=["POST"])
    def tb_start():
        if not token_ok():
            return bad("forbidden", 403)
        fresh_campaign = False
        with lock:
            prev_new = game["campaign"] if (game["campaign_mode"] == "new" and game["status"] == "live") else None
            before = dict(game)

            def bad_start(msg):       # a refused Start leaves the saved game as it was
                game.clear()
                game.update(before)
                return bad(msg)
            apply_settings(body())
            if game["campaign_mode"] == "new":
                if not game["new_name"]:
                    return bad_start("Give the new campaign a name.")
                cid = slug(game["new_name"])
                if not cid:
                    return bad_start("Pick a name with some letters in it.")
                if (camp_root / cid).exists() and prev_new != cid:
                    return bad_start(f"There is already a campaign called {cid}. Choose Continue a campaign to play it, or pick another name.")
                fresh_campaign = prev_new != cid
                game["campaign"] = cid
                game["heroes"] = []
            elif not camp_ok(game["campaign"]):
                return bad_start("Pick a campaign to continue, or choose Start a new campaign.")
            if not game["name"]:
                game["name"] = game["new_name"] if game["campaign_mode"] == "new" else "Game night"
            if game["status"] != "live" or not game["code"]:
                game["code"] = new_code()
                game["begun"] = False
                game["started_at"] = time.time()
            game["status"] = "live"
            game["players"] = inv.players(game["campaign"])
            save()
            write_campaign_settings()
        switched = before.get("campaign") != game["campaign"]
        if switched:
            # A different game: seal the old one off. New code, every screen re-joins,
            # nothing waiting (moves, rolls, DM notes) carries across.
            with lock:
                game["gen"] = int(game.get("gen") or 1) + 1
                game["code"] = new_code()
                game["begun"] = False
                devices.clear()
                left.clear()
                save()
            if host:
                host.stop()
            if clear_inputs:
                try:
                    clear_inputs()
                except Exception as e:
                    print("  (table: clearing inputs failed:", e, ")")
            broadcast({"table_cmd": {"cmd": "rejoin", "gen": game["gen"]}})
        if before.get("status") != "live" or switched:     # drop moves left over from an old game
            try:
                os.remove(os.path.join(os.path.dirname(state_file), ".input_queue"))
            except OSError:
                pass
        if switch_campaign:            # screens show this campaign right away, not last game's
            try:
                if game["campaign_mode"] == "new":
                    if fresh_campaign:
                        switch_campaign(game["campaign"], game["players"], True)
                else:
                    switch_campaign(game["campaign"], game["heroes"])
            except Exception as e:
                print("  (table: campaign switch failed:", e, ")")
        if fresh_campaign and clear_table:
            clear_table()          # new world: no old heroes or story on the screens
        if game["auto_host"]:
            host_up(fresh_campaign)
        elif host:
            host.stop()
        apply_engine()
        push()
        return jsonify({"ok": True, "code": game["code"]})

    @app.route("/game/apikey", methods=["POST"])
    def tb_apikey():
        """Save (or clear, with an empty key) the OpenAI key used for pictures and voice.
        The key never goes back to a browser; only its last 4 characters."""
        if not token_ok():
            return bad("forbidden", 403)
        b = body()
        if "elevenlabs_api_key" in b:
            ek = str(b.get("elevenlabs_api_key") or "").strip()
            if ek and (len(ek) < 20 or len(ek) > 300 or any(c.isspace() for c in ek)):
                return bad("That doesn't look like an ElevenLabs key.")
            with lock:
                d = read_secrets()
                if ek:
                    d["elevenlabs_api_key"] = ek
                else:
                    d.pop("elevenlabs_api_key", None)
                write_secrets(d)
            vs = sorted(el.voices(refresh=True)) if el and ek else []
            if ek and not vs:
                return jsonify({"ok": True, "eleven_key": "set, ends in " + ek[-4:], "voices_eleven": [],
                                "warning": "Saved, but ElevenLabs gave no voices for it: check the key and its permissions (Text to Speech, Voices: read)."})
            push()
            return jsonify({"ok": True, "eleven_key": ("set, ends in " + ek[-4:]) if ek else "", "voices_eleven": vs,
                            "voice_eleven": game["voice_eleven"] if game["voice_eleven"] in vs else (el.default_voice() if vs else "")})
        key = str(b.get("openai_api_key", "")).strip()
        if key and (len(key) < 20 or len(key) > 300 or any(c.isspace() for c in key)):
            return bad("That doesn't look like an OpenAI key (they start with sk-).")
        with lock:
            d = read_secrets()
            if key:
                d["openai_api_key"] = key
            else:
                d.pop("openai_api_key", None)
            write_secrets(d)
        push()
        return jsonify({"ok": True, "openai_key": ("set, ends in " + key[-4:]) if key else ""})

    MODULE_TYPES = {".pdf", ".md", ".markdown", ".txt", ".docx"}

    def docx_to_markdown(data: bytes) -> str:
        """Word -> Markdown with no extra libraries (the importer's python-docx may be missing)."""
        import html
        import io
        import re
        import zipfile
        xml = zipfile.ZipFile(io.BytesIO(data)).read("word/document.xml").decode("utf-8", "replace")
        out = []
        for para in re.findall(r"<w:p[ >].*?</w:p>|<w:p/>", xml, flags=re.S):
            text = "".join(re.findall(r"<w:t[^>]*>(.*?)</w:t>|<w:tab/>", para, flags=re.S))
            text = html.unescape(text).strip()
            if not text:
                continue
            m = re.search(r'<w:pStyle w:val="(?:Heading|heading)\s*(\d)"', para)
            if m:
                text = "#" * min(6, int(m.group(1))) + " " + text
            elif re.search(r'<w:pStyle w:val="Title"', para):
                text = "# " + text
            elif "<w:numPr>" in para:
                text = "- " + text
            out.append(text)
        return "\n\n".join(out) + "\n"
    modules_dir = os.path.join(str(camp_root.parent), "modules")

    @app.route("/libraries")
    def tb_libraries():
        if not token_ok() or g.player:
            return bad("forbidden", 403)
        return jsonify({"ok": True, "libraries": libs.listing(), "chosen": game_libs()})

    @app.route("/library/upload", methods=["POST"])
    def tb_library_upload():
        """Add files to a library (made if new). Several files at once; each becomes entries + an index."""
        if not token_ok() or g.player:
            return bad("forbidden", 403)
        files = [(f.filename, f.read(library.MAX_FILE + 1)) for f in request.files.getlist("files") if f and f.filename]
        try:
            m = libs.add(request.form.get("name", ""), files, secret=request.form.get("secret") == "1")
        except ValueError as e:
            return bad(str(e))
        sl = library.slug(m["name"])
        with lock:
            if request.form.get("use") == "1" and sl not in game["libraries"]:
                game["libraries"] = list(game["libraries"]) + [sl]
                save()
        return jsonify({"ok": True, "library": sl, "entries": m["entries"], "words": m["words"], "libraries": libs.listing(), "chosen": game_libs()})

    @app.route("/library/remove", methods=["POST"])
    def tb_library_remove():
        """Take one file out of a library, or delete the whole library (no file given)."""
        if not token_ok() or g.player:
            return bad("forbidden", 403)
        b = body()
        sl = str(b.get("id", ""))
        if not libs.exists(sl):
            return bad("No such library.", 404)
        with lock:
            if game["status"] in ("live", "ending") and sl in game_libs() and not b.get("file"):
                return bad("This game is using that library. End the game first.", 409)
        if b.get("file"):
            libs.remove_file(sl, str(b["file"]))
        else:
            libs.delete(sl)
        with lock:
            game["libraries"] = game_libs()
            save()
        return jsonify({"ok": True, "libraries": libs.listing(), "chosen": game_libs()})

    @app.route("/game/module", methods=["POST"])
    def tb_module():
        """Upload an adventure module (PDF, Word, Markdown or text) for a new campaign."""
        if not token_ok():
            return bad("forbidden", 403)
        f = request.files.get("file")
        if not f or not f.filename:
            return bad("No file was sent.")
        base = os.path.basename(f.filename.replace("\\", "/"))
        stem, ext = os.path.splitext(base)
        ext = ext.lower()
        if ext not in MODULE_TYPES:
            return bad("Use a PDF, Word (.docx), Markdown or text file.")
        data = f.read(200 * 1024 * 1024 + 1)
        if len(data) > 200 * 1024 * 1024:
            return bad("That file is over 200 MB.")
        if not data:
            return bad("That file is empty.")
        if ext == ".pdf" and not data.startswith(b"%PDF"):
            return bad("That doesn't look like a real PDF.")
        if ext == ".docx" and not data.startswith(b"PK"):
            return bad("That doesn't look like a real Word file.")
        if ext in (".md", ".markdown", ".txt"):
            try:
                data.decode("utf-8")
            except UnicodeDecodeError:
                try:
                    data = data.decode("cp1252").encode("utf-8")
                except UnicodeDecodeError:
                    return bad("Couldn't read that text file.")
        safe = slug(stem) or "module"
        os.makedirs(modules_dir, exist_ok=True)
        path = os.path.join(modules_dir, f"{time.strftime('%Y%m%d-%H%M%S')}-{safe}{ext}")
        with open(path, "wb") as out:
            out.write(data)
        if ext == ".docx":                 # hand the DM plain text it can always read
            try:
                md = docx_to_markdown(data)
            except Exception:
                return bad("Couldn't read that Word file. Try saving it as PDF.")
            if len(md.split()) < 20:
                return bad("That Word file looks empty.")
            os.remove(path)
            path = path[:-5] + ".md"
            with open(path, "w", encoding="utf-8") as out:
                out.write(md)
        with lock:
            old = game.get("module")
            game["module"] = {"path": path, "name": base[:120], "size": len(data)}
            if not game["new_name"]:
                game["new_name"] = stem.replace("_", " ").replace("-", " ").strip()[:60]
            save()
        if old and old.get("path") != path and os.path.dirname(old.get("path", "")) == modules_dir:
            try:
                os.remove(old["path"])
            except OSError:
                pass
        return jsonify({"ok": True, "module": {"name": game["module"]["name"], "size": len(data)},
                        "new_name": game["new_name"]})

    @app.route("/game/module/remove", methods=["POST"])
    def tb_module_remove():
        if not token_ok():
            return bad("forbidden", 403)
        with lock:
            old = game.get("module")
            game["module"] = None
            save()
        if old and os.path.dirname(old.get("path", "")) == modules_dir:
            try:
                os.remove(old["path"])
            except OSError:
                pass
        return jsonify({"ok": True})

    @app.route("/game/newcode", methods=["POST"])
    def tb_newcode():
        if not token_ok():
            return bad("forbidden", 403)
        with lock:
            game["code"] = new_code()
            save()
        return jsonify({"ok": True, "code": game["code"]})

    @app.route("/game/begin", methods=["POST"])
    def tb_begin():
        if not token_ok():
            return bad("forbidden", 403)
        if not game["players"]:
            return bad("Add at least one player under Players and invites first.")
        with lock:
            game["begun"] = True
            seated = sorted({h for d in device_list() if d["online"] for h in d["heroes"]})
            game["heroes_before"] = sorted({*sheets(), *shown()})      # heroes that existed before this session
            game["welcomed"] = [n for n in game["players"] if n in seated]   # the rest are welcomed when they arrive
            save()
            g = dict(game)
        import transcript
        try:
            transcript.new_session(camp_root, g["campaign"])
        except OSError as e:                  # never let the record stop a game
            print("  (transcript not started:", e, ")")
        here = [n for n in g["players"] if n in seated]
        away = [n for n in g["players"] if n not in seated]
        who = ", ".join(seated) if seated else "nobody has joined on an iPad yet"
        table_line = ((f"Players here now: {', '.join(here)}. " if here else
                       "Nobody has joined yet: set things up and wait for the first player. ")
                      + (f"Also invited but NOT here yet: {', '.join(away)}. Do not make heroes for them or ask them anything; "
                         "the table will tell you when each one joins. " if away else ""))
        mod = g.get("module")
        if mod and not os.path.exists(mod.get("path", "")):
            mod = None
        if g["campaign_mode"] == "new" and mod:
            msg = (f"(Table console) Start a NEW campaign called \"{g['new_name']}\" (folder name {g['campaign']}) "
                   f"from the uploaded adventure module {mod['path']} — import it with /dm:dnd import \"{mod['path']}\" {g['campaign']}. "
                   + (f"Extra wishes: {g['new_idea']}. " if g['new_idea'] else "")
                   + table_line +
                   f"Settings: {settings_line()}. Tell the table it will take a few minutes to read the book, "
                   "then help each player who is here make their hero (use the module's suggestions if it has them), one question at a time, and begin.")
        elif g["campaign_mode"] == "new":
            msg = (f"(Table console) Start a NEW campaign called \"{g['new_name']}\" (folder name {g['campaign']}). "
                   f"The idea: {g['new_idea'] or 'up to you; ask the players what they want'}. "
                   + table_line +
                   f"Settings: {settings_line()}. "
                   "Create the campaign, then help each player who is here make their hero right here at the table, "
                   "one question at a time, and begin the story.")
        else:
            msg = (f"(Table console) Begin. Load the campaign {g['campaign']} and continue where we left off. "
                   f"Heroes tonight: {', '.join(g['heroes'])} (on iPads: {who}). Settings: {settings_line()}. "
                   "Anyone connected under a name that is not a hero is a person without one yet: ask which hero is theirs, "
                   "or help them make a new one and bring it into the story.")
        chosen = [(x, libs.meta(x)) for x in g.get("libraries") or [] if libs.exists(x)]
        if chosen:
            msg += (" Reference libraries for this game (the world's lore, not a script): "
                    + "; ".join(f"\"{m['name']}\", index at {os.path.join(libs.root, x, 'index.md')}" for x, m in chosen)
                    + ". Read each index before the story starts. Draw places, people, history, names and customs from them, "
                    "read an entry before using its details, and use Grep in the entries folder to find a name. Entries marked SECRET "
                    "are for you alone. Where a library and the module disagree, the module wins for the story, the library for the world.")
            if g["campaign_mode"] == "new" and not mod:
                msg += (" There is no module: set this new campaign in the library's world. From the index and the entries, pick "
                        "a fitting starting region and situation, build the campaign's arc, factions, places and opening adventure "
                        "out of that world (follow the idea above, including its scale and the heroes' starting level), and save "
                        "it all as the new campaign's files. Make the heroes belong to that world too.")
        if g["campaign_mode"] == "new":
            msg += (" Introduce the game before anything else happens. Once the campaign is ready, and BEFORE making heroes, "
                    "welcome the table and paint the world in a few short spoken paragraphs: where this is, what kind of place "
                    "it is, what people there care about or fear, and the trouble that is stirring, so the players can make "
                    "heroes who belong in it. Only what an ordinary person there would know; no secrets. Draw a scene picture "
                    "of the world or the starting place to go with it. Then, when the heroes are made, open the story by "
                    "setting the scene: where the heroes are right now, what they see, hear and smell, and why they are here, "
                    "ending on something for them to do.")
        else:
            msg += (" Before that, quietly: every NPC who travels with the party needs a companion sheet in companions/ (see "
                    "Companions in your rules). Write any that are missing, then push every active companion to the screens.")
            msg += (" Open the session with an introduction before play resumes: a short \"the story so far\" (the world and "
                    "the trouble in a sentence or two, then what the heroes have done and learned), then set the scene: where "
                    "the heroes are right now, who is with them, and what they were about to do, with a scene picture, ending "
                    "on a question to the players.")
        if host and host.enabled:
            host.arm()
        begin_story(msg)
        push()
        return jsonify({"ok": True})

    WRAP_UP = ("(Table console) The owner is ending the game for tonight. Wrap up now: give the table a short, "
               "spoiler-free closing beat and say goodnight on the display. Then do the end-of-session save the dm:dnd "
               "skill describes (session log, state.md current situation and next beat, NPC and character updates, "
               "faction moves, session tail), using host_files.py for every write. Skip the calibration questions. Keep it brief.")

    def finish_end() -> None:
        with lock:
            game["status"] = "ended"
            game["code"] = ""
            game["begun"] = False
            save()
            write_campaign_settings()
        if host:
            host.stop()
        if clear_inputs:                   # no roll or move left over for the next session
            try:
                clear_inputs()
            except Exception as e:
                print("  (table: clearing inputs failed:", e, ")")
        push()

    def _after_turn(ok: bool) -> None:
        if ok:
            fill_scores()
        # A hero that was written down but never sent to the screens leaves its player stuck: ask the DM to finish it.
        if ok and game.get("status") == "live":
            up = {n.lower() for n in shown()}
            tried = game.setdefault("hero_nudges", {})
            files = {h.lower() for h in sheets()}
            late = [h for h in shown() if h.lower() not in files and tried.get(game["campaign"] + "/" + h, 0) < 2] + [h for h in sheets() if h.lower() not in up and tried.get(game["campaign"] + "/" + h, 0) < 2
                    and (game["campaign_mode"] == "new" or h in game["heroes"] or sheets()[h] in game["players"])]
            if late:
                for h in late:
                    tried[game["campaign"] + "/" + h] = tried.get(game["campaign"] + "/" + h, 0) + 1
                with lock:
                    save()
                queue_dm(f"(Table console) These heroes are only half made (no saved sheet, or not on the players' screens): {', '.join(late)}. Finish each "
                         f"one now without restarting the story: save the complete sheet to {camp_root / game['campaign']}/characters/<Hero>.md (with its **Player:** line), push the full hero with "
                         "push_stats.py --json, and then carry on from where you were.")
        if game.get("status") == "ending":     # the wrap-up turn is done (or failed): finish ending
            finish_end()
    if host:
        host.after_turn = _after_turn

    @app.route("/game/end", methods=["POST"])
    def tb_end():
        """End the game. With {"save": true} the DM wraps up and saves first, then the game ends."""
        if not token_ok():
            return bad("forbidden", 403)
        want_save = bool(body().get("save"))
        can_save = bool(host and host.enabled and host.armed)
        if want_save and can_save and game.get("status") == "live":
            with lock:
                game["status"] = "ending"
                save()
            qf = os.path.join(os.path.dirname(state_file), ".input_queue")
            try:
                prev = open(qf, encoding="utf-8").read().strip() if os.path.exists(qf) else ""
                with open(qf, "w", encoding="utf-8") as f:
                    f.write((prev + "\n" if prev else "") + "[Everybody]: " + WRAP_UP)
            except OSError:
                finish_end()
                return jsonify({"ok": True, "saved": False})
            push()
            return jsonify({"ok": True, "saving": True})
        finish_end()
        return jsonify({"ok": True, "saved": False})

    @app.route("/game/campaign/delete", methods=["POST"])
    def tb_campaign_delete():
        if not admin_ok() or g.dm:
            return bad("forbidden", 403)
        cid = str(body().get("campaign", ""))
        if not camp_ok(cid):
            return bad("No such campaign.", 404)
        with lock:
            if game["status"] in ("live", "ending") and game.get("campaign") == cid:
                return bad("That campaign is being played. End the session first.", 409)
            trash = os.path.join(os.path.dirname(state_file), "trash")
            os.makedirs(trash, mode=0o700, exist_ok=True)
            try:
                os.rename(camp_root / cid, os.path.join(trash, f"{cid}-{time.strftime('%Y%m%d-%H%M%S')}"))
            except OSError as e:
                return bad(f"Could not delete it: {e}", 500)
            inv.delete_campaign(cid)
            (game.get("host_sessions") or {}).pop(cid, None)      # a new campaign of this name starts clean
            if game.get("campaign") == cid:
                game.update({"campaign": "", "heroes": [], "players": [], "new_name": "", "new_idea": ""})
                if host:
                    host.stop()
            save()
        push()
        return jsonify({"ok": True})

    @app.route("/game/kick", methods=["POST"])
    def tb_kick():
        if not token_ok():
            return bad("forbidden", 403)
        did = str(body().get("device", ""))
        with lock:
            if did in devices:
                devices[did]["kicked"] = True
        broadcast({"table_cmd": {"cmd": "kick", "device": did}})
        push()
        return jsonify({"ok": True})

    @app.route("/game/tv", methods=["POST"])
    def tb_tvcmd():
        if not token_ok():
            return bad("forbidden", 403)
        cmd = str(body().get("cmd", ""))
        if cmd not in ("test_sound", "show_code", "hide_code", "reload"):
            return bad("unknown command")
        msg = {"cmd": cmd}
        if cmd == "show_code":
            with lock:
                msg["code"] = game["code"]
        broadcast({"table_cmd": msg})
        return jsonify({"ok": True})

    @app.route("/game/join", methods=["POST"])
    def tb_joincode():
        code = str(body().get("code", "")).strip()
        with lock:
            live = game["status"] == "live" and game["code"]
            if not live:
                return bad("No game is running right now. Ask the grown-up to press Start.", 404)
            if not secrets.compare_digest(code, game["code"]):
                time.sleep(0.6)
                return bad("That code doesn't match. Check the TV or ask the grown-up.", 404)
            heroes = seats()
            name = game["name"]
        if not heroes and game["campaign_mode"] != "new":
            stats = get_stats() or {}
            heroes = [p.get("name") for p in stats.get("players", []) if p.get("name") and not p.get("companion")]
        return jsonify({"ok": True, "token": player_token, "heroes": heroes, "name": name, "gen": game.get("gen", 1),
                        "new_campaign": game["campaign_mode"] == "new"})

    def sheets() -> dict:
        """{hero: the player named on the sheet} for the campaign being played."""
        out, d = {}, camp_root / (game.get("campaign") or "-") / "characters"
        for p in sorted(d.glob("*.md")) if d.is_dir() else []:
            if p.name.startswith((".", "_")):
                continue
            try:
                m = re.search(r"^[\s*\-]*Player:?\**:?\s*(.+?)[\s*]*$", p.read_text(encoding="utf-8")[:4000], re.M | re.I)
            except OSError:
                continue
            out[p.stem] = m.group(1).strip() if m else ""
        return out

    def shown() -> list:
        return [p.get("name") for p in (get_stats() or {}).get("players", []) if p.get("name") and not p.get("companion")]    # heroes, not companions

    def fill_scores() -> None:
        """Heroes on screen without ability scores: copy them from the saved sheet (STR 10, DEX 15 ...)."""
        d = camp_root / (game.get("campaign") or "-") / "characters"
        for p in (get_stats() or {}).get("players", []):
            name = p.get("name") or ""
            if not name or p.get("companion") or p.get("ability_scores") or not (d / (name + ".md")).is_file():
                continue
            try:
                text = (d / (name + ".md")).read_text(encoding="utf-8")[:20000]
            except OSError:
                continue
            got = {}
            for k in ("str", "dex", "con", "int", "wis", "cha"):
                m = re.search(r"\b" + k + r"[a-z]*\b[\s*:|]*(\d{1,2})\b", text, re.I)
                if m:
                    v = int(m.group(1))
                    got[k] = {"score": v, "mod": f"{(v - 10) // 2:+d}"}
            if len(got) == 6:
                try:
                    app.test_client().post("/stats", json={"players": [{"name": name, "ability_scores": got}]},
                                           headers={"X-DND-Token": lan_token})
                except Exception as e:
                    print("  (table: could not fill ability scores:", e, ")")

    def heroes_of(person: str) -> list:
        on_file, up = {h.lower(): w.lower() for h, w in sheets().items()}, shown()
        named = [n for n in up if on_file.get(n.lower()) == person.lower()]
        if named:
            return named
        # The DM forgot the Player line: work it out, but only for heroes made during this session.
        inv_now = [i for i in inv.load()["invites"].values() if i.get("campaign") == game.get("campaign") and i["role"] == "player" and not i["revoked"]]
        taken = {h.lower() for i in inv_now for h in i.get("heroes") or []} | {h.lower() for d in devices.values() for h in d["heroes"]}
        people = {i["name"].lower() for i in inv_now}
        old = {h.lower() for h in game.get("heroes_before") or []}
        # Never hand out a hero whose sheet already names a player: it is somebody else's.
        free = [n for n in up if n.lower() not in taken | old | people and not on_file.get(n.lower())]
        waiting = [i["name"].lower() for i in inv_now if not i.get("heroes") and i["name"].lower() not in on_file.values()]
        if person.lower() not in waiting:
            return []
        if len(free) == 1 and len(waiting) == 1:
            return free
        said = {}                                # who has used the hero's name in their own words
        for e in (text_log() if text_log else []):
            if e.get("player") and e.get("text"):
                said.setdefault(str(e["player"]).lower(), []).append(str(e["text"]).lower())
        for n in free:
            who = [p for p in waiting if any(re.search(r"\b" + re.escape(n.lower().split()[0]) + r"\b", t) for t in said.get(p, []))]
            if who == [person.lower()]:
                return [n]
        return []

    ROLL_WORD = re.compile(r"\b(roll(?:ed|s)?|nat(?:ural)?|d20)\b", re.I)
    ROLL_NUM = re.compile(r"\b([1-9]|[12]\d|30)\b")

    def annotate_moves(batch: str) -> str:
        """A player who types their own roll result: remind the DM that only real dice count."""
        notes = []
        for line in batch.splitlines():
            m = re.match(r"\[([^\]]{1,60})\]:\s*(.*)", line)
            if not m or m.group(1) == "Everybody":
                continue
            who, text = m.group(1), m.group(2)
            if ROLL_WORD.search(text) and ROLL_NUM.search(text):
                notes.append(f"(Table console) {who} typed a dice result. Players cannot report their own rolls, so that number "
                             "is not a roll: do not use it. Only results from your dice requests count. If they already rolled it on "
                             "their screen, use that real result; otherwise request the roll now with send.py --dice-request.")
        return batch + ("\n" + "\n".join(notes) if notes else "")

    def queue_dm(text: str) -> None:
        """Hand the DM a message without waiting for (or overwriting) anybody's move."""
        qf = os.path.join(os.path.dirname(state_file), ".input_queue")
        try:
            prev = open(qf, encoding="utf-8").read().strip() if os.path.exists(qf) else ""
            with open(qf, "w", encoding="utf-8") as f:
                f.write((prev + "\n" if prev else "") + "[Everybody]: " + text)
        except OSError as e:
            print("  (table: could not tell the DM:", e, ")")

    @app.route("/player-input/inspiration", methods=["POST"])
    def tb_inspiration():
        """2014 rules: a hero spends Inspiration before a d20 roll to roll it with advantage. Spent here, before the
        roll, so it can't be kept after seeing the dice; the DM is told."""
        if not token_ok():
            return bad("forbidden", 403)
        b = body()
        name = str(b.get("character", ""))[:48]
        label = re.sub(r"[`\\$]", "", str(b.get("label", ""))[:60]).strip()
        p = next((x for x in (get_stats() or {}).get("players", []) if str(x.get("name", "")).lower() == name.lower()), None)
        if not p:
            return bad("No such hero.", 404)
        if not p.get("inspiration"):
            return bad(f"{p['name']} has no inspiration to spend.", 409)
        try:
            r = app.test_client().post("/stats", json={"players": [{"name": p["name"], "inspiration": False}]},
                                       headers={"X-DND-Token": lan_token})
            if r.status_code >= 300:
                return bad("Could not spend it.", 500)
        except Exception as e:
            return bad(f"Could not spend it ({e}).", 500)
        app.config.setdefault("DND_INSPIRED", {})[p["name"].lower()] = time.time()   # the next d20 roll gets advantage
        cancel = " It cancels the roll's disadvantage, so it is a straight roll." if b.get("cancels") else ""
        queue_dm(f"(Table console) {p['name']} spent Inspiration for advantage on the next roll"
                 + (f" ({label})" if label else "") + "." + cancel + " It is used up (already cleared on the display).")
        return jsonify({"ok": True})

    @app.route("/game/hello", methods=["POST"])
    def tb_hello():
        if not token_ok():
            return bad("forbidden", 403)
        b = body()
        did = str(b.get("device", ""))[:64]
        if not did:
            return bad("device required")
        seat = "tv" if b.get("seat") == "tv" else "hero"
        heroes = [str(h)[:48] for h in (b.get("heroes") or [])][:4] if seat == "hero" else []
        changed = False
        with lock:
            try:
                their_gen = int(b.get("gen") or 0)
            except (TypeError, ValueError):
                their_gen = 0
            if their_gen != int(game.get("gen") or 1):      # joined a different (earlier) game
                devices.pop(did, None)
                return jsonify({"ok": False, "rejoin": True})
            d = devices.get(did)
            if d and d.get("kicked"):
                return jsonify({"ok": False, "kicked": True})
            voice = bool(b.get("voice")) if seat == "tv" else False
            if (not d or d["seat"] != seat or d["heroes"] != heroes or d.get("voice") != voice
                    or time.time() - d["last"] > ONLINE_SECS):
                changed = True
            for h in heroes:
                left.pop(h, None)
            doing = b.get("doing") if b.get("doing") in DOING else ""
            devices[did] = {"seat": seat, "heroes": heroes, "doing": doing, "doing_at": time.time(), "ip": request.remote_addr or "",
                            "last": time.time(), "kicked": False, "voice": voice,
                            "label": str(b.get("label", ""))[:40]}
            st = game["status"]
            # Somebody new sat down in the middle of the story: tell the DM once, so they get a hero.
            new = [h for h in heroes if h in game["players"] and h not in (game.get("welcomed") or [])] \
                if st == "live" and game.get("begun") else []
            if new:
                game["welcomed"] = list(game.get("welcomed") or []) + new
                save()
        for n in new:
            queue_dm(f"(Table console) A new player, {n}, has just joined in the middle of the game and has no hero yet. "
                        "Welcome them in one line. If an existing hero nobody is playing is theirs, they can pick it on their own screen. "
                        "Otherwise help them make a new hero at the party's level, one short question at a time, while the others keep "
                        "playing; save the character, push it to the display, and bring it into the story at the next natural moment.")
        if changed:
            push()
        out = {"ok": True, "status": st, "lore_rev": lore_rev(), "people": push_people()}
        if seat == "hero" and len(heroes) == 1 and heroes[0] in game["players"]:
            own = heroes_of(heroes[0])
            if own:
                out["mine"] = own[:1]
        return jsonify(out)

    @app.route("/game/spoken", methods=["POST"])
    def tb_spoken():
        """The TV started reading part N of a story block (or gave up on audio).

        Pads hold story text until this arrives, so everyone sees each sentence
        when the TV says it instead of reading ahead and being talked over.
        """
        if not token_ok():
            return bad("forbidden", 403)
        b = body()
        bid = str(b.get("id", ""))[:40]
        if not bid:
            return bad("id required")
        try:
            part = max(-1, min(200, int(b.get("part", 0))))
        except (TypeError, ValueError):
            part = 0
        broadcast({"table_spoken": {"id": bid, "part": part,
                                    "done": bool(b.get("done")), "failed": bool(b.get("failed"))}})
        return jsonify({"ok": True})

    @app.route("/portrait/<name>")
    def tb_portrait(name):
        """NPC/hero art: <campaign>/portraits/<slug>.(png|jpg|webp). 404 when none yet."""
        with lock:
            camp = request.args.get("campaign") or game.get("campaign") or ""
        if "/" in camp or camp.startswith("."):
            abort(404)
        slug = "".join(c if c.isalnum() else "-" for c in name.lower()).strip("-")[:60]
        d = camp_root / camp / "portraits"
        if camp and slug and d.is_dir():
            for ext in ("png", "jpg", "webp"):
                if (d / f"{slug}.{ext}").exists():
                    return send_from_directory(str(d), f"{slug}.{ext}", max_age=30)
        abort(404)

    notices: list = []              # recent problems worth telling the grown-up (pictures failing, etc.)

    @app.route("/scene/<name>")
    def tb_scene(name):
        """A drawn scene picture: <campaign>/scenes/<slug>.png"""
        with lock:
            camp = request.args.get("campaign") or game.get("campaign") or ""
        if not camp or "/" in camp or camp.startswith("."):
            abort(404)
        sl = "".join(c if c.isalnum() else "-" for c in name.lower()).strip("-")[:60]
        d = camp_root / camp / "scenes"
        if sl and (d / f"{sl}.png").exists():
            return send_from_directory(str(d), f"{sl}.png", max_age=60)
        abort(404)

    @app.route("/dm/portrait", methods=["POST"])
    def tb_dm_portrait():
        """The DM asks for a picture; this process (which holds the OpenAI key) draws it."""
        if not token_ok():
            return bad("forbidden", 403)
        b = body()
        argv = b.get("argv") or []
        if (not isinstance(argv, list) or not 1 <= len(argv) <= 8 or any(not isinstance(a, str) or len(a) > 700 for a in argv)
                or any(a.startswith("--") and a not in ("--scene", "--batch", "--background", "--force", "--asked") for a in argv)):
            return bad("bad request")
        camp = os.path.basename(argv[0].rstrip("/"))
        if camp != game.get("campaign") or not (camp_root / camp).is_dir():
            return bad("That is not the campaign being played.")
        argv = [camp] + [a for a in argv[1:] if a != "--background"] + ["--background"]
        import subprocess as _sp
        try:
            r = _sp.run([sys.executable, os.path.join(os.path.dirname(os.path.abspath(__file__)), "portrait.py"), *argv],
                        input=str(b.get("stdin") or "")[:20000], capture_output=True, text=True, timeout=20,
                        env={k: v for k, v in os.environ.items() if k != "DND_DM_VIA_TABLE"})
        except Exception as e:
            return bad(f"could not start the picture: {e}", 500)
        return jsonify({"ok": r.returncode == 0, "out": (r.stdout or r.stderr or "")[-2000:]})

    @app.route("/game/show", methods=["POST"])
    def tb_show():
        """Put a drawn scene on the TV (called by portrait.py when a scene is ready)."""
        if not token_ok():
            return bad("forbidden", 403)
        b = body()
        name = str(b.get("name", ""))[:120]
        camp = str(b.get("campaign") or game.get("campaign") or "")
        if not name or "/" in camp:
            return bad("name required")
        broadcast({"table_show": {"caption": name, "url": "/scene/" + urllib.parse.quote(name) +
                                  "?campaign=" + urllib.parse.quote(camp) + "&v=" + str(int(time.time()))}})
        return jsonify({"ok": True})

    @app.route("/game/notice", methods=["POST"])
    def tb_notice():
        """Something the grown-up should know about (shown in the console)."""
        if not token_ok():
            return bad("forbidden", 403)
        text = " ".join(str(body().get("text", "")).split())[:400]
        if text:
            notices.append({"text": text, "at": time.time()})
            del notices[:-8]
            broadcast({"table_notice": {"text": text}})
        return jsonify({"ok": True})

    spell_list = []

    @app.route("/srd-spells")
    def tb_srd_spells():
        """Every SRD spell in short form (name, level, school, classes, casting facts) for the players' Spells tab.
        The full text comes from /srd-lookup when a spell is opened."""
        if not spell_list:
            try:
                src = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "data", "dnd5e_srd.json")
                for x in json.load(open(src, encoding="utf-8")).get("spells", []):
                    spell_list.append({"n": x["name"], "l": int(x.get("level") or 0), "s": x.get("school", ""),
                                       "c": x.get("classes", []), "t": x.get("casting_time", ""), "r": x.get("range", ""),
                                       "d": x.get("duration", ""), "k": bool(x.get("concentration")), "w": bool(x.get("ritual"))})
            except (OSError, ValueError, KeyError) as e:
                return jsonify({"spells": [], "error": f"SRD not available ({e})"})
        r = jsonify({"spells": spell_list})
        r.headers["Cache-Control"] = "private, max-age=3600"
        return r

    def lore_now() -> dict:
        """The current campaign's knowledge base, as the players see it."""
        import lore
        with lock:
            camp = game.get("campaign") or ""
        if not camp or "/" in camp or camp.startswith(".") or not (camp_root / camp).is_dir():
            return lore.public(lore.empty())
        return lore.public(lore.load(camp_root / camp))

    def lore_rev() -> int:
        try:
            with lock:
                camp = game.get("campaign") or ""
            return int(json.load(open(camp_root / camp / "lore.json", encoding="utf-8")).get("rev", 0)) if camp and "/" not in camp else 0
        except (OSError, ValueError, AttributeError):
            return 0

    @app.route("/lore")
    def tb_lore():
        """The Lore tab: people, places and events the party has learned about (only the game being played)."""
        r = make_response(jsonify(lore_now()))
        r.headers["Cache-Control"] = "no-store"
        return r

    @app.route("/portraits")
    def tb_portraits():
        """Names that have a picture in the current campaign (for the TV's scene panel)."""
        with lock:
            camp = request.args.get("campaign") or game.get("campaign") or ""
        if not camp or "/" in camp or camp.startswith("."):
            return jsonify([])
        try:
            idx = json.load(open(camp_root / camp / "portraits" / "index.json", encoding="utf-8"))
        except Exception:
            idx = {}
        return jsonify(sorted(idx.keys()))

    PIC_TYPES = {b"\x89PNG": "png", b"\xff\xd8\xff": "jpg"}

    def pic_slug(name: str) -> str:
        return "".join(c if c.isalnum() else "-" for c in name.lower()).strip("-")[:60]

    def camp_ok(camp: str) -> bool:
        return bool(camp) and "/" not in camp and not camp.startswith(".") and (camp_root / camp).is_dir()

    def read_index(d: Path) -> dict:
        try:
            return json.load(open(d / "index.json", encoding="utf-8"))
        except Exception:
            return {}

    @app.route("/campaign-cast")
    def tb_cast():
        """Everyone in a campaign who could have a picture: NPCs, heroes, and anyone already drawn."""
        if not token_ok():
            return bad("forbidden", 403)
        camp = request.args.get("campaign") or game.get("campaign") or ""
        if not camp_ok(camp):
            return jsonify([])
        d = camp_root / camp
        names, kinds = [], {}

        def add(n, kind):
            n = n.strip().strip("*").strip()
            if n and n.lower() not in [x.lower() for x in names] and len(n) <= 60:
                names.append(n)
                kinds[n] = kind
        try:
            for line in (d / "npcs.md").read_text(encoding="utf-8").splitlines():
                if line.startswith("|") and not line.startswith("|--") and not line.startswith("| Name"):
                    add(line.strip("|").split("|")[0], "NPC")
        except Exception:
            pass
        if (d / "characters").is_dir():
            for f in sorted((d / "characters").glob("*.md")):
                if not f.name.startswith((".", "_")):
                    add(f.stem, "Hero")
        idx = read_index(d / "portraits")
        for n in idx:
            add(n, kinds.get(n, "Character"))
        out = []
        for n in names:
            sl = pic_slug(n)
            has = any((d / "portraits" / f"{sl}.{e}").exists() for e in ("png", "jpg", "webp"))
            out.append({"name": n, "kind": kinds[n], "picture": has,
                        "source": (idx.get(n) or {}).get("source", "drawn" if has else "")})
        out.sort(key=lambda x: (x["kind"] != "Hero", x["name"].lower()))
        return jsonify(out)

    @app.route("/game/portrait", methods=["POST"])
    def tb_portrait_upload():
        """The owner's own illustration for a character (replaces any drawn one)."""
        if not token_ok():
            return bad("forbidden", 403)
        camp = request.form.get("campaign") or game.get("campaign") or ""
        name = " ".join(str(request.form.get("name", "")).split())[:60]
        f = request.files.get("file")
        if not camp_ok(camp):
            return bad("Pick a campaign first.")
        if not name or not pic_slug(name):
            return bad("Give the character's name.")
        if not f:
            return bad("No picture was sent.")
        data = f.read(15 * 1024 * 1024 + 1)
        if len(data) > 15 * 1024 * 1024:
            return bad("That picture is over 15 MB.")
        ext = next((e for magic, e in PIC_TYPES.items() if data.startswith(magic)), None)
        if not ext and data[:4] == b"RIFF" and data[8:12] == b"WEBP":
            ext = "webp"
        if not ext:
            return bad("Use a PNG, JPEG or WebP picture.")
        d = camp_root / camp / "portraits"
        d.mkdir(parents=True, exist_ok=True)
        sl = pic_slug(name)
        for e in ("png", "jpg", "webp"):            # one picture per character
            try:
                (d / f"{sl}.{e}").unlink()
            except FileNotFoundError:
                pass
        (d / f"{sl}.{ext}").write_bytes(data)
        idx = read_index(d)
        idx[name] = {"file": f"{sl}.{ext}", "source": "uploaded", "drawn": time.strftime("%Y-%m-%d %H:%M")}
        (d / "index.json").write_text(json.dumps(idx, indent=2), encoding="utf-8")
        return jsonify({"ok": True, "name": name})

    @app.route("/game/portrait/redraw", methods=["POST"])
    def tb_portrait_redraw():
        """Redraw heroes whose player has given a photo (called by the gateway)."""
        if not admin_ok() or g.dm:
            return bad("forbidden", 403)
        b = body()
        camp, names = str(b.get("campaign", "")), [str(n)[:60] for n in (b.get("names") or [])][:4]
        if not camp_ok(camp) or camp != game.get("campaign"):
            return bad("not this game", 409)
        idx = {k.lower(): (k, v) for k, v in read_index(camp_root / camp / "portraits").items() if isinstance(v, dict)}
        jobs = [(idx[n.lower()][0], idx[n.lower()][1].get("description", "")) for n in names
                if n.lower() in idx and idx[n.lower()][1].get("source") != "uploaded"]
        jobs = [(n, d) for n, d in jobs if d]
        if jobs:
            import subprocess as _sp
            _sp.run([sys.executable, os.path.join(os.path.dirname(os.path.abspath(__file__)), "portrait.py"), camp, "--batch", "--background", "--force"],
                    input="\n".join(f"{n} | {d}" for n, d in jobs), capture_output=True, text=True, timeout=20)
        return jsonify({"ok": True, "drawing": [n for n, _ in jobs]})

    @app.route("/game/portrait/delete", methods=["POST"])
    def tb_portrait_delete():
        if not token_ok():
            return bad("forbidden", 403)
        b = body()
        camp = str(b.get("campaign") or game.get("campaign") or "")
        name = str(b.get("name", ""))[:60]
        if not camp_ok(camp) or not name:
            return bad("bad request")
        d = camp_root / camp / "portraits"
        sl = pic_slug(name)
        for e in ("png", "jpg", "webp"):
            try:
                (d / f"{sl}.{e}").unlink()
            except FileNotFoundError:
                pass
        idx = read_index(d)
        if name in idx:
            del idx[name]
            (d / "index.json").write_text(json.dumps(idx, indent=2), encoding="utf-8")
        return jsonify({"ok": True})

    @app.route("/game/bye", methods=["POST"])
    def tb_bye():
        if not token_ok():
            return bad("forbidden", 403)
        did = str(body().get("device", ""))[:64]
        with lock:
            d = devices.pop(did, None)
            if d and not d.get("kicked"):
                left.update({h: time.time() for h in d["heroes"]})
        push()
        push_people()
        return jsonify({"ok": True})

    @app.route("/game/doing", methods=["POST"])
    def tb_doing():
        """A player started or stopped typing or talking, or put their screen away. Only that word, never the text."""
        if not token_ok():
            return bad("forbidden", 403)
        b = body()
        with lock:
            d = devices.get(str(b.get("device", ""))[:64])
            if not d or d.get("kicked") or d["seat"] != "hero":
                return jsonify({"ok": False})
            d["doing"] = b.get("doing") if b.get("doing") in DOING else ""
            d["doing_at"] = d["last"] = time.time()
        push_people()
        return jsonify({"ok": True})

    @app.route("/game/guide", methods=["POST"])
    def tb_guide():
        """The owner's private steering for the DM. {"text", "when": "now"|"next", "standing": bool}"""
        if not token_ok():
            return bad("forbidden", 403)
        b = body()
        text = " ".join(str(b.get("text", "")).split())[:1200]
        if not text:
            return bad("Type what you'd like the DM to do.")
        when = "now" if b.get("when") == "now" else "next"
        standing = bool(b.get("standing"))
        with lock:
            if game.get("status") not in ("live",):
                return bad("Start a game first.")
            if not game.get("begun"):
                when = "next"            # before Begin, it rides along with the Begin message
            # Nobody to hold it for (DM hosted by hand): send it straight away.
            if when == "next" and not (host and host.enabled):
                when = "now"
            g = {"id": secrets.token_hex(4), "text": text, "when": when, "standing": standing,
                 "at": time.time(), "status": "waiting", "campaign": game.get("campaign", "")}
            game.setdefault("guidance", []).append(g)
            game["guidance"] = game["guidance"][-40:]
            if when == "now" and game.get("begun"):
                g["status"] = "delivered"
                g["delivered_at"] = time.time()
            save()
        if g["status"] == "delivered":
            qf = os.path.join(os.path.dirname(state_file), ".input_queue")
            prev = open(qf, encoding="utf-8").read().strip() if os.path.exists(qf) else ""
            with open(qf, "w", encoding="utf-8") as f:
                f.write((prev + "\n" if prev else "") + "[Everybody]: " + guidance_line(g))
        return jsonify({"ok": True, "guidance": g})

    @app.route("/game/guide/cancel", methods=["POST"])
    def tb_guide_cancel():
        if not token_ok():
            return bad("forbidden", 403)
        gid = str(body().get("id", ""))
        with lock:
            for g in game.get("guidance", []):
                if g.get("id") == gid and g.get("status") == "waiting":
                    g["status"] = "cancelled"
            save()
        return jsonify({"ok": True})

    @app.route("/game/host", methods=["POST"])
    def tb_host():
        """Restart or stop the background DM from the console."""
        if not token_ok():
            return bad("forbidden", 403)
        act = str(body().get("action", ""))
        if not host:
            return bad("The background DM isn't available on this computer.")
        if act == "restart":
            with lock:
                game["auto_host"] = True
                save()
            host.stop()
            host_up(False)
        elif act == "stop":
            with lock:
                game["auto_host"] = False
                save()
            host.stop()
        else:
            return bad("unknown action")
        return jsonify({"ok": True, "host": host.status()})

    if game.get("status") == "live":       # display restarted mid-game: keep the DM running
        host_up(False)

    return game
