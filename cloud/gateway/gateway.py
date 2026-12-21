#!/usr/bin/env python3
"""The only public door to the table.

Runs on this machine behind an HTTPS front (Caddy). Nobody gets past the door page without a
personal invite. Only the paths below go through, each for one role; the console, DM tools, uploads
and everything else do not exist here. Browsers never receive a table token.

    DND_PUBLIC_ORIGIN=https://play.example.org  DND_TABLE=http://127.0.0.1:5101  gateway.py
"""
import asyncio, hashlib, hmac, json, os, re, sys, time
from collections import defaultdict, deque
from urllib.parse import quote, urlsplit

from aiohttp import ClientSession, ClientTimeout, web

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "table"))
import invites  # noqa: E402

ORIGIN = os.environ["DND_PUBLIC_ORIGIN"].rstrip("/")
HOST = urlsplit(ORIGIN).netloc
SECURE = ORIGIN.startswith("https://")
TABLE = os.environ.get("DND_TABLE", "http://127.0.0.1:5101")
TABLE_HOST = urlsplit(TABLE).netloc
PORT = int(os.environ.get("DND_GATEWAY_PORT", "5180"))
TOKEN_FILE = os.path.join(os.environ["DND_RUNTIME_DIR"], ".token")
COOKIE = "__Host-dnd" if SECURE else "dnd"          # a player's sign-in; a TV has its own, so one browser can hold both
COOKIES = {"player": COOKIE, "tv": COOKIE + "-tv"}

PAGES = {"/": None, "/join": None, "/play": "player", "/tv": "tv", "/map": None}
GETS = {"/game", "/portraits", "/lore", "/map/state", "/map/reach", "/map/path", "/map/targets", "/map/area", "/map/time", "/srd-lookup", "/srd-spells", "/favicon.ico"}
GET_RE = re.compile(r"/(?:portrait|scene|audio/sfx|map/img|map/three|icons)/[^/\\]{1,120}")
STREAMS = {"/stream", "/map/stream"}
POSTS = {
    "player": {"/game/join", "/game/hello", "/game/doing", "/game/bye", "/player-input/stage", "/player-input/ready",
               "/player-input/unstage", "/player-input/dice", "/player-input/inspiration", "/map/move", "/map/undo",
               "/map/act", "/map/endturn", "/hear/start", "/me/photo", "/me/photo/delete",
               "/tts"},          # the narrator on a player's own screen: story lines only, made once and shared
    "tv": {"/game/join", "/game/hello", "/game/bye", "/game/spoken", "/tts"},
}
HEAR_RE = re.compile(r"/hear/(audio|stop)/([0-9a-f]{16})")
HERO_POSTS = {"/player-input/stage", "/player-input/ready", "/player-input/unstage", "/player-input/dice",
              "/player-input/inspiration", "/map/move", "/map/undo", "/map/act", "/map/endturn"}
MAP_HERO_POSTS = ("/map/move", "/map/undo", "/map/act", "/map/endturn")
# What a screen may see on the live feed. Anything new is hidden until it is added here.
FEED = {"text", "action", "player", "npc", "dice", "scene", "sfx", "replay_batch", "clear", "stats", "table", "table_spoken",
        "table_cmd", "table_show", "table_people", "table_host", "dice_request", "dice_request_cancelled", "dice_pending", "staged_inputs",
        "queue_status", "dm_processing", "inspiration_award", "xp_award", "milestone_award", "milestone_spend", "reason",
        "label", "effect_expired", "hb"}
CSP = ("default-src 'self'; script-src 'self' 'unsafe-inline'; style-src 'self' 'unsafe-inline'; img-src 'self' data: blob:; "
       "media-src 'self' blob:; connect-src 'self'; object-src 'none'; base-uri 'none'; form-action 'self'; frame-ancestors 'self'")


def now():
    return time.time()


class Store:
    """Invites, re-read only when the file changes. Unreadable file = nobody gets in."""
    def __init__(self):
        self.stamp, self.data = None, {"invites": {}, "sessions": {}}

    def get(self):
        try:
            st = os.stat(invites.PATH)
            stamp = (st.st_mtime_ns, st.st_size, st.st_ino)
            if stamp != self.stamp:
                self.data, self.stamp = invites.load(), stamp
        except (OSError, ValueError):
            self.stamp, self.data = None, {"invites": {}, "sessions": {}}
        return self.data


class Limit:
    def __init__(self):
        self.t = defaultdict(deque)

    def ok(self, key, n, secs):
        q, t = self.t[key], now()
        while q and q[0] < t - secs:
            q.popleft()
        if len(q) >= n:
            return False
        q.append(t)
        if len(self.t) > 5000:
            for k in [k for k, v in self.t.items() if not v or v[-1] < t - 3600]:
                del self.t[k]
        return True


store, limit = Store(), Limit()
claims: dict = {}          # hero (lower case) -> (invite id, last seen)
listens: dict = {}         # talk id -> (invite id, when)
streams = defaultdict(list)       # invite id -> live feeds, oldest first
known = {"at": 0.0, "status": "", "campaign": "", "names": set()}


def player_token():
    with open(TOKEN_FILE, encoding="utf-8") as f:
        return hmac.new(f.read().strip().encode(), b"player", hashlib.sha256).hexdigest()


def client_ip(req):
    """Caddy is on this machine and appends the caller's real address; trust only its last entry."""
    peer = req.remote or "?"
    fwd = req.headers.get("X-Forwarded-For", "")
    return fwd.split(",")[-1].strip() if peer in ("127.0.0.1", "::1") and fwd else peer


def err(msg, status):
    return web.json_response({"ok": False, "error": msg}, status=status)


def wanted(req):
    """Which of this browser's sign-ins a request is for. Only a hint: each still needs its own invite."""
    p, hint = req.path, req.headers.get("X-DND-As") or req.query.get("as", "")
    if p in ("/tv", "/tts", "/game/spoken"):
        return "tv"
    if p == "/play" or p.startswith(("/me/", "/player-input/", "/hear/")) or p in MAP_HERO_POSTS:
        return "player"
    if p == "/stream":
        return "player" if "character" in req.query else "tv"
    return hint if hint in COOKIES else ""


def who(req):
    have = {}
    for c in COOKIES.values():
        m = invites.who(store.get(), req.cookies.get(c, ""))
        if m:
            have.setdefault(m[1]["role"], m)
    if len(have) < 2:
        return next(iter(have.values()), None)
    want = wanted(req)
    if want:
        return have[want]
    return next((have[r] for r in ("player", "tv") if have[r][1].get("campaign") == known["campaign"]), have["player"])


def dev_id(sess):
    return "gw-" + sess[:32]


async def facts(app, inv=None):
    """The game on the table. With an invite: the same, but with no status when it isn't that invite's game."""
    k = await table_facts(app)
    if inv is None:
        return k
    people = {n.lower() for n in invites.players(k["campaign"], store.get())}
    return dict(k, status=k["status"] if inv.get("campaign") and inv.get("campaign") == k["campaign"] else "", names=k["names"] | people)


async def table_facts(app):
    if now() - known["at"] < 2:
        return known
    async with app["http"].get(TABLE + "/game", headers={"Host": TABLE_HOST}, timeout=ClientTimeout(total=8)) as r:
        g = await r.json()
    if (g.get("campaign"), g.get("status")) != (known["campaign"], known["status"]):
        claims.clear()
        listens.clear()
    known.update(at=now(), status=g.get("status"), campaign=g.get("campaign", ""),
                 names={str(n).lower() for n in (g.get("seats") or []) + (g.get("party") or [])})
    return known


DOOR = """<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="robots" content="noindex"><title>Game table</title><style>:root{color-scheme:dark}body{background:#120E0B;color:#F2E8D8;font:18px/1.5 system-ui;display:grid;place-items:center;min-height:100vh;margin:0}
main{max-width:360px;padding:16px;text-align:center}button{font:700 19px system-ui;padding:16px 32px;border:0;border-radius:12px;background:#E2B955;color:#1A130C;width:100%}</style></head>
<body><main><h1>Game table</h1><p id="m">You need an invite link from your host.</p><button id="b" hidden>Come in</button></main><script>
const t=location.hash.slice(1),m=document.getElementById('m'),b=document.getElementById('b');history.replaceState(null,'',location.pathname);
if(t){m.textContent='Your host invited you.';b.hidden=false;b.onclick=async()=>{b.disabled=true;
try{const r=await fetch('/i/redeem',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({token:t})});
if(r.ok){const j=await r.json();location.replace('/?as='+(j.role==='tv'?'tv':'player'));return}m.textContent=r.status===429?'Too many tries. Wait a minute.':'This invite no longer works. Ask your host for a new one.';}catch(e){m.textContent='Could not connect. Try again.'}b.disabled=false}}
</script></body></html>"""


@web.middleware
async def guard(req, handler):
    try:
        if req.host.lower() != HOST.lower():
            resp = err("wrong address", 421)
        elif req.method not in ("GET", "HEAD", "POST"):
            resp = err("not allowed", 405)
        elif req.method == "POST" and req.headers.get("Origin", "") != ORIGIN:
            resp = err("wrong origin", 403)
        elif not limit.ok("ip:" + client_ip(req), 1200, 60):
            resp = err("slow down", 429)
        else:
            resp = await handler(req)
    except web.HTTPException as e:
        resp = err(e.reason, e.status)
    except (asyncio.TimeoutError, OSError) as e:
        print("table unreachable:", type(e).__name__, flush=True)
        resp = err("The table isn't running.", 502)
    if not resp.prepared:
        harden(resp)
    return resp


def harden(resp):
    h = resp.headers
    h["Content-Security-Policy"] = CSP
    h["X-Content-Type-Options"] = "nosniff"
    h["Referrer-Policy"] = "no-referrer"
    h["X-Robots-Tag"] = "noindex"
    h["Permissions-Policy"] = "microphone=(self), camera=(), geolocation=()"
    h.setdefault("Cache-Control", "no-store")
    if SECURE:
        h["Strict-Transport-Security"] = "max-age=31536000"


async def redeem(req):
    if not limit.ok("redeem:" + client_ip(req), 10, 60) or not limit.ok("redeem", 100, 60):
        return err("too many tries", 429)
    try:
        token = str(json.loads(await req.content.read(2000)).get("token", ""))
    except (ValueError, AttributeError):
        token = ""
    sid = await asyncio.to_thread(invites.redeem, token) if 20 < len(token) < 100 else None
    if not sid:
        return err("invite not valid", 403)
    me = invites.who(await asyncio.to_thread(invites.load), sid)
    role = me[1]["role"] if me else "player"
    r = web.json_response({"ok": True, "role": role})
    r.set_cookie(COOKIES[role], sid, max_age=invites.SESSION_DAYS * 86400, httponly=True, secure=SECURE, samesite="Lax", path="/")
    return r


async def logout(req):
    r = web.json_response({"ok": True})
    for c in COOKIES.values():
        await asyncio.to_thread(invites.logout, req.cookies.get(c, ""))
        r.del_cookie(c, path="/", secure=SECURE, httponly=True, samesite="Lax")
    return r


def claim(hero, iid, take=False):
    """Is this hero theirs? Whoever sits down first keeps the seat until they leave or go quiet."""
    k = hero.strip().lower()
    c = claims.get(k)
    if c and c[0] != iid and now() - c[1] < 120:
        return False
    if not take and (not c or c[0] != iid):
        return False
    claims[k] = (iid, now())
    return True


async def forward(req, method, path, query="", data=None, ctype=None, device=""):
    headers = {"Host": TABLE_HOST, "X-DND-Token": player_token(), "X-DND-Device": device, "X-DND-Gateway": "1"}
    if ctype:
        headers["Content-Type"] = ctype
    url = TABLE + quote(path, safe="/") + ("?" + query if query else "")
    async with req.app["http"].request(method, url, headers=headers, data=data, allow_redirects=False,
                                       timeout=ClientTimeout(total=100)) as r:
        body = await r.read()
        out = web.Response(status=r.status, body=body)
        ct = r.headers.get("Content-Type", "application/octet-stream")
        out.headers["Content-Type"] = ct
        if path.startswith("/audio/"):
            out.headers["Cache-Control"] = "private, max-age=3600"
        elif path.startswith("/map/three/three.") and r.status == 200:      # three.js: the same for everyone, keep it a day
            out.headers["Cache-Control"] = "public, max-age=86400"
        return out


async def everything(req):
    path = req.path
    if path == "/healthz":
        return web.json_response({"ok": True})
    me = who(req)
    if path == "/i" or (not me and path in PAGES and req.method != "POST"):
        return web.Response(text=DOOR, content_type="text/html", status=200 if path in ("/i", "/") else 403)
    if not me:
        return err("You need an invite.", 401)
    iid, inv, sess = me
    role = inv["role"]
    if path == "/whoami":
        return web.json_response({"name": inv["name"], "role": role})
    if not limit.ok("inv:" + iid, 900, 60):
        return err("slow down", 429)
    if req.method == "POST":
        return await post(req, path, iid, inv, sess)
    if path == "/me/photo" and role == "player":
        try:
            with open(invites.photo_path(iid), "rb") as fh:
                return web.Response(body=fh.read(), content_type="image/jpeg")
        except OSError:
            raise web.HTTPNotFound()
    f = await facts(req.app, inv)
    if path == "/game" and not f["status"]:          # their game isn't the one being played: say nothing about this one
        return web.json_response({"status": "none", "name": "", "campaign": "", "players": [], "heroes": [], "seats": [], "party": []})
    if path in PAGES:
        if PAGES[path] not in (None, role):
            raise web.HTTPForbidden(reason="not for this invite")
        q = "&".join(f"{k}={quote(v, safe='')}" for k, v in req.query.items() if k in ("heroes", "char", "embed", "pick", "sound"))
        return await forward(req, "GET", path, q)
    if f["status"] not in ("live", "ending") and path not in ("/game", "/favicon.ico"):
        return err("No game is running.", 409)
    if path in STREAMS:
        return await stream(req, path, iid, sess)
    if path in GETS or GET_RE.fullmatch(path):
        if ".." in path:
            raise web.HTTPNotFound()
        q = ""
        if path == "/srd-lookup":
            q = "&".join(f"{k}={quote(v[:80], safe='')}" for k, v in req.query.items() if k in ("name", "level", "type"))
        elif path == "/map/reach":
            q = "token=" + quote(req.query.get("token", "")[:80], safe="")
        elif path in ("/map/path", "/map/targets", "/map/area"):
            q = "&".join(f"{k}={quote(v[:80], safe='')}" for k, v in req.query.items() if k in ("token", "x", "y", "range", "long", "spell"))
        elif path.startswith("/map/img/"):          # only the map on the table right now
            async with req.app["http"].get(TABLE + "/map/state", headers={"Host": TABLE_HOST}) as r:
                if path[9:] not in json.dumps((await r.json()).get("map"), ensure_ascii=False):
                    raise web.HTTPNotFound()
        # no ?campaign= and no ?admin=: the table answers for the game being played
        return await forward(req, "GET", path, q)
    raise web.HTTPNotFound()


async def photo(req, path, iid, inv):
    """A person's own photo: only they can see it here, and it guides how their hero is drawn."""
    if path == "/me/photo/delete":
        await asyncio.to_thread(invites.drop_photo, iid)
        return web.json_response({"ok": True})
    if not limit.ok("photo:" + iid, 5, 600):
        return err("Too many tries. Wait a few minutes.", 429)
    raw = b""
    while not req.content.at_eof() and len(raw) <= 600_000:
        raw += await req.content.read(65_536)
    if len(raw) > 600_000:
        return err("That picture is too big.", 413)
    good = invites.clean_jpeg(raw)
    if not good:
        return err("That isn't a picture we can use.", 400)
    await asyncio.to_thread(invites.save_photo, iid, good)
    await redraw(req.app, iid, inv)
    return web.json_response({"ok": True})


async def redraw(app, iid, inv, heroes=None):
    """Draw this person's hero again from their photo (if they have both)."""
    heroes = heroes or inv.get("heroes") or []
    if not heroes or not os.path.exists(invites.photo_path(iid)) or not limit.ok("redraw:" + iid, 3, 3600):
        return
    try:
        with open(TOKEN_FILE, encoding="utf-8") as f:
            tok = f.read().strip()
        async with app["http"].post(TABLE + "/game/portrait/redraw", json={"campaign": inv.get("campaign"), "names": heroes},
                                    headers={"Host": TABLE_HOST, "X-DND-Token": tok}, timeout=ClientTimeout(total=20)):
            pass
    except (OSError, asyncio.TimeoutError):
        pass


async def post(req, path, iid, inv, sess):
    role = inv["role"]
    hear = HEAR_RE.fullmatch(path) if role == "player" else None
    if path not in POSTS[role] and not hear:
        raise web.HTTPNotFound()
    if path.startswith("/me/photo"):
        return await photo(req, path, iid, inv)
    raw = await req.content.read(500_001 if hear else 65_537)
    while not req.content.at_eof() and len(raw) <= (500_000 if hear else 65_536):
        raw += await req.content.read(65_536)
    if len(raw) > (500_000 if hear else 65_536):
        return err("too big", 413)
    f, device = await facts(req.app, inv), dev_id(sess)
    if hear:
        if listens.get(hear[2], ("",))[0] != iid:
            return err("not listening", 404)
        if hear[1] == "audio":
            return await forward(req, "POST", path, data=raw, ctype="application/octet-stream", device=device)
        listens.pop(hear[2], None)
    try:
        b = json.loads(raw or b"{}")
        assert isinstance(b, dict)
    except (ValueError, AssertionError):
        return err("bad request", 400)
    if path == "/game/join":                 # the invite is the pass; the browser gets a stand-in token
        if f["status"] != "live":
            return err("No game is running right now.", 404)
        async with req.app["http"].get(TABLE + "/game?admin=1", headers={"Host": TABLE_HOST, "X-DND-Token": player_token()}) as r:
            code = (await r.json()).get("code", "")
        async with req.app["http"].post(TABLE + path, json={"code": code}, headers={"Host": TABLE_HOST}) as r:
            j = await r.json()
            if j.get("ok"):
                j["token"] = "invite"
                kept = [h for h in inv.get("heroes") or [] if h.lower() in f["names"]]
                j["mine"] = kept or [inv["name"]]       # the link says who they are: no picking a name
            return web.json_response(j, status=r.status)
    if path == "/game/hello":
        heroes = [str(h)[:48] for h in (b.get("heroes") or [])][:4] if role == "player" and isinstance(b.get("heroes") or [], list) else []
        if b.get("seat") in ("tv", "hero") and (b["seat"] == "tv") != (role == "tv"):
            return web.json_response({"ok": False, "wrong": role})       # another link was opened in this browser
        if any(h.lower() not in f["names"] for h in heroes):              # a hero made a moment ago: look again before refusing
            known["at"] = 0.0
            f = await facts(req.app, inv)
        if not f["status"]:                       # another game is on the table now
            return web.json_response({"ok": False, "rejoin": True})
        others = {n.lower() for n in invites.players(f["campaign"], store.get())} - {inv["name"].lower()}
        if f["status"] == "live" and (any(h.lower() in others for h in heroes) or any(h.lower() not in f["names"] or not claim(h, iid, take=True) for h in heroes)):
            return web.json_response({"ok": False, "rejoin": True, "error": "Someone else has that seat."})
        b = {"device": device, "seat": "tv" if role == "tv" else "hero", "heroes": heroes, "gen": b.get("gen"),
             "doing": str(b.get("doing") or "")[:10], "voice": bool(b.get("voice")), "label": "TV" if role == "tv" else "Player"}
    elif path == "/game/bye":
        for k in [k for k, c in claims.items() if c[0] == iid]:
            del claims[k]
        b = {"device": device}
    elif path == "/game/doing":
        if not limit.ok("do:" + iid, 60, 60):
            return err("Too often.", 429)
        b = {"device": device, "doing": str(b.get("doing") or "")[:10]}
    elif path in HERO_POSTS:
        if f["status"] != "live":
            return err("No game is running.", 409)
        ch = str(b.get("character", ""))
        if not ch or not claim(ch, iid):
            return err("That isn't your hero.", 403)
        if path == "/player-input/stage" and not (limit.ok("mv:" + iid, 8, 60) and limit.ok("mvh:" + iid, 120, 3600)):
            return err("Too many moves. Wait a minute.", 429)
    elif path == "/hear/start" and not limit.ok("hear:" + iid, 12, 60):
        return err("Too many tries. Wait a minute.", 429)
    r = await forward(req, "POST", path, data=json.dumps(b), ctype="application/json", device=device)
    if path == "/game/hello" and role == "player" and r.status == 200:
        try:
            own = [h for h in heroes if h.lower() != inv["name"].lower()]
            if own and json.loads(r.body).get("ok") and own != (inv.get("heroes") or []):
                await asyncio.to_thread(invites.set_heroes, iid, own)
                await redraw(req.app, iid, inv, own)
        except (ValueError, OSError):
            pass
    if path == "/hear/start" and r.status == 200:
        try:
            listens[json.loads(r.body)["id"]] = (iid, now())
        except (ValueError, KeyError, TypeError):
            pass
        for k in [k for k, v in listens.items() if now() - v[1] > 180]:
            del listens[k]
    return r


def private(x):
    """Instructions from the console to the DM: never for players' eyes."""
    return "(Table console)" in json.dumps(x, ensure_ascii=False)


def clean(ev):
    ev = {k: ([x for x in v if not private(x)] if isinstance(v, list) else {a: b for a, b in v.items() if not private(b)} if isinstance(v, dict) else v)
          for k, v in ev.items()}
    if private(ev.get("text") or ""):
        return {}
    out = {k: v for k, v in ev.items() if k in FEED}
    if ev.get("tutor"):
        return {}
    if isinstance(out.get("replay_batch"), list):
        out["replay_batch"] = [x for x in out["replay_batch"] if isinstance(x, dict) and not x.get("tutor")]
    if isinstance(out.get("table_host"), dict):
        out["table_host"] = {k: v for k, v in out["table_host"].items() if k in ("state", "detail")}
        if out["table_host"].get("state") == "error":
            out["table_host"]["detail"] = "The DM needs the host."
    if isinstance(out.get("table_cmd"), dict):
        c = out["table_cmd"]
        out["table_cmd"] = {k: v for k, v in c.items() if k in ("cmd", "gen", "device")}
    return out


async def stream(req, path, iid, sess):
    mine, me = streams[iid], asyncio.current_task()
    if len(mine) >= 10:                      # a new screen replaces this person's oldest feed; it is never refused
        mine.pop(0).cancel()
    elif sum(len(x) for x in streams.values()) >= 80:
        return err("too many screens", 429)
    resp = web.StreamResponse(headers={"Content-Type": "text/event-stream", "Cache-Control": "no-store", "X-Accel-Buffering": "no"})
    harden(resp)
    q = ("?character=" + quote(req.query["character"][:48], safe="")) if path == "/stream" and "character" in req.query else ""
    mine.append(me)
    camp = known["campaign"]
    try:
        async with req.app["http"].get(TABLE + path + q, headers={"Host": TABLE_HOST, "X-DND-Gateway": "1"},
                                       timeout=ClientTimeout(total=None, sock_connect=8, sock_read=60)) as up:
            await resp.prepare(req)
            buf, last = b"", 0.0
            async for chunk in up.content.iter_any():
                if now() - last > 3:                   # a removed invite or an ended game closes the feed
                    last = now()
                    if not who(req):
                        break
                    f = await facts(req.app)
                    if f["campaign"] != camp or f["status"] not in ("live", "ending"):
                        break
                buf += chunk
                if len(buf) > 8_000_000:
                    break
                while b"\n\n" in buf:
                    msg, buf = buf.split(b"\n\n", 1)
                    if msg.startswith(b":"):
                        await resp.write(b": keepalive\n\n")
                    elif msg.startswith(b"data:"):
                        try:
                            ev = json.loads(msg[5:])
                        except ValueError:
                            continue
                        t = ev.get("table") if isinstance(ev, dict) else None
                        if isinstance(t, dict) and t.get("campaign") not in (None, camp):
                            return resp                # another game is starting on the table
                        if path == "/stream":
                            ev = clean(ev) if isinstance(ev, dict) else None
                        if ev:
                            await resp.write(b"data: " + json.dumps(ev).encode() + b"\n\n")
    except (ConnectionResetError, asyncio.TimeoutError, OSError):
        pass
    finally:
        if me in mine:
            mine.remove(me)
    return resp


def make_app():
    app = web.Application(middlewares=[guard], client_max_size=600_000)

    async def up(a):
        a["http"] = ClientSession(auto_decompress=False)
        yield
        await a["http"].close()
    app.cleanup_ctx.append(up)
    app.router.add_post("/i/redeem", redeem)
    app.router.add_post("/logout", logout)
    app.router.add_route("*", "/{tail:.*}", everything)
    return app


if __name__ == "__main__":
    web.run_app(make_app(), host="127.0.0.1", port=PORT, access_log=None, handler_cancellation=True, print=lambda *_: print("gateway on", PORT, flush=True))
