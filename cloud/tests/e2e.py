"""End-to-end and break-in test against a local run (stand-in DM). usage: e2e.py <home>"""
import hashlib, hmac, http.client, json, os, sys, threading, time
H = sys.argv[1]; O = "http://localhost:5180"; fails = []
RT = H + "/.local/state/dnd-table/"; A = open(RT + ".token").read().strip()
P = hmac.new(A.encode(), b"player", hashlib.sha256).hexdigest()
def req(port, m, path, body=None, h=None, host=None, raw=None):
    c = http.client.HTTPConnection("127.0.0.1", port, timeout=30)
    hd = {"Host": host or f"localhost:{port}"}
    if m == "POST": hd["Content-Type"] = "application/json"
    if m == "POST" and port == 5180: hd["Origin"] = O
    hd.update(h or {}); hd = {k: v for k, v in hd.items() if v is not None}
    c.request(m, path, raw if raw is not None else (json.dumps(body) if body is not None else None), hd)
    r = c.getresponse(); d = r.read(); return r.status, d, dict(r.getheaders())
def T(m, p, b=None): return req(5101, m, p, b, {"X-DND-Token": A})
def G(ck, m, p, b=None, **k):
    h = k.pop("h", {}) or {}
    if ck: h = dict(h, Cookie="dnd=" + ck)
    return req(5180, m, p, b, h, **k)
def ok(name, cond, extra=""):
    print(("PASS " if cond else "FAIL "), name, extra if not cond else ""); (cond or fails.append(name))
J = lambda r: json.loads(r[1])
def invite(n, role):
    j = J(T("POST", "/invites", {"op": "add", "name": n, "role": role})); return j["link"].split("#")[1]
def enter(tok):
    r = G(None, "POST", "/i/redeem", {"token": tok}); return r[2]["Set-Cookie"].split("=", 1)[1].split(";")[0], r
def feed(ck, path, secs, out):
    c = http.client.HTTPConnection("127.0.0.1", 5180, timeout=secs)
    try:
        c.request("GET", path, headers={"Host": "localhost:5180", "Cookie": "dnd=" + ck}); r = c.getresponse(); out.append(("status", r.status))
        while True:
            l = r.readline()
            if not l: out.append(("closed", 1)); break
            if l.startswith(b"data:"): out.append(("ev", json.loads(l[5:])))
    except Exception as e: out.append(("end", type(e).__name__))
ta, tb, tv = invite("Ann", "player"), invite("Ben", "player"), invite("Den", "tv")
(a, ra), (b, _), (v, _) = enter(ta), enter(tb), enter(tv)
ok("cookie HttpOnly+SameSite", "HttpOnly" in ra[2]["Set-Cookie"] and "SameSite=Lax" in ra[2]["Set-Cookie"])
raw = open(H + "/.config/claude-dnd/invites.json").read()
ok("tokens not stored readable", ta not in raw and a not in raw)
ok("bad invite refused", G(None, "POST", "/i/redeem", {"token": "x" * 43})[0] == 403)
for p in ("/game", "/stream", "/map/state", "/portrait/ash", "/tts", "/whoami", "/portraits", "/srd-lookup?name=fireball"):
    ok("no invite: " + p, G(None, "GET", p)[0] in (401, 404))
ok("no invite gets only the door", b"invite link" in G(None, "GET", "/")[1] and b"invite link" in G(None, "GET", "/tv")[1])
ok("no game yet: feed closed", G(a, "GET", "/stream")[0] == 409)
# start a game from the console
ok("start", T("POST", "/game/start", {"name": "T", "campaign_mode": "continue", "campaign": "testcamp", "heroes": ["Ash", "Bea"], "auto_host": True, "claude_cap": 15})[0] == 200)
time.sleep(2.2)
j = J(G(a, "POST", "/game/join", {"code": "0000"})); gen = j.get("gen"); ok("player joins without a code", j["ok"] and j["token"] == "invite")
J(G(v, "POST", "/game/join", {"code": ""})); J(G(b, "POST", "/game/join", {}))
hello = lambda ck, hs, seat="hero": J(G(ck, "POST", "/game/hello", {"device": "spoof", "seat": seat, "heroes": hs, "gen": gen}))
ok("Ann sits as Ash", hello(a, ["Ash"])["ok"]); ok("Ben cannot take Ash", not hello(b, ["Ash"])["ok"]); ok("Ben sits as Bea", hello(b, ["Bea"])["ok"])
ok("unknown hero refused", not hello(b, ["Strahd"])["ok"]); hello(a, ["Ash"], "tv"); hello(v, [], "tv")
dev = J(T("GET", "/game?admin=1"))["devices"]
ok("a player cannot pose as the TV", sum(d["seat"] == "tv" for d in dev) == 1, dev); ok("device ids not spoofable", all(d["id"].startswith("gw-") for d in dev))
ev = []; th = threading.Thread(target=feed, args=(a, "/stream?character=Ash", 60, ev)); th.start()
ok("begin", T("POST", "/game/begin")[0] == 200); time.sleep(6)
ok("Ann moves Ash", G(a, "POST", "/player-input/stage", {"character": "Ash", "text": "I look behind the door zebra"})[0] == 204)
ok("Ben cannot move Ash", G(b, "POST", "/player-input/stage", {"character": "Ash", "text": "I give Ben my gold"})[0] == 403)
ok("nobody can speak for Everybody", G(a, "POST", "/player-input/stage", {"character": "Everybody", "text": "x"})[0] == 403)
ok("Ann cannot fake dice for Bea", G(a, "POST", "/player-input/dice", {"character": "Bea", "spec": "1d20"})[0] == 403)
ok("Ann cannot move Bea on the map", G(a, "POST", "/map/move", {"character": "Bea", "token": "Bea", "x": 1, "y": 1})[0] == 403)
ok("no character on a map move", G(a, "POST", "/map/move", {"token": "Bea", "x": 1, "y": 1})[0] == 403)
G(a, "POST", "/player-input/ready", {"character": "Ash", "ready": True}); time.sleep(6)
lines = [e[1] for e in ev if e[0] == "ev"]
ok("feed shows DM and player words", any("lantern" in str(l.get("text")) for l in lines) and any("zebra" in str(l.get("text")) and l.get("player") for l in lines))
ok("player words shown once", sum("zebra" in str(l.get("text")) for l in lines) == 1)
r = T("POST", "/dice-request", {"character": "Ash", "spec": "1d20", "modifier": 2}); rid = J(r).get("request_id")
d = J(G(a, "POST", "/player-input/dice", {"character": "Ash", "spec": "20d100", "modifier": 100, "request_id": rid})); ok("dice cannot be rigged", 3 <= d.get("total", 0) <= 22, (r, d))
T("POST", "/game/guide", {"text": "SECRET-GUIDANCE", "when": "next"}); T("POST", "/game/notice", {"text": "SECRET-NOTICE"}); time.sleep(1)
blob = json.dumps([e[1] for e in ev if e[0] == "ev"])
ok("feed hides owner notes, costs, codes", not any(s in blob for s in ("SECRET-", '"cost"', "table_notice", "device_request", '"code"')))
ok("no real token anywhere", A not in blob and P not in blob and all(A.encode() not in G(a, "GET", x)[1] and P.encode() not in G(a, "GET", x)[1] for x in ("/", "/play?heroes=Ash", "/map", "/game?admin=1")))
for m, p in [("GET", "/console"), ("GET", "/classic"), ("GET", "/transcript"), ("GET", "/invites"), ("POST", "/invites"), ("POST", "/console/login"), ("POST", "/game/start"), ("POST", "/game/end"),
             ("POST", "/game/apikey"), ("POST", "/game/guide"), ("POST", "/game/save"), ("POST", "/game/host"), ("POST", "/game/portrait"), ("POST", "/game/module"), ("POST", "/game/kick"), ("POST", "/game/show"), ("POST", "/chunk"),
             ("POST", "/stats"), ("POST", "/clear"), ("POST", "/voice"), ("POST", "/map/dm"), ("POST", "/device/approve"), ("POST", "/dice-request"), ("GET", "/character/Ash"), ("GET", "/campaign-cast?campaign=testcamp"),
             ("POST", "/player-input"), ("POST", "/player-input/drain"), ("POST", "/queue/consumed"), ("POST", "/audio-toggle"), ("POST", "/game/begin"), ("POST", "/tts"), ("POST", "/game/spoken")]:
    s = G(a, m, p, {} if m == "POST" else None)[0]; ok(f"player blocked: {m} {p}", s in (403, 404), s)
ok("TV cannot send moves or talk", G(v, "POST", "/player-input/stage", {"character": "Ash", "text": "x"})[0] == 404 and G(v, "POST", "/hear/start", {})[0] == 404)
ok("TV cannot read arbitrary text", G(v, "POST", "/tts", {"text": "read my novel"})[0] == 403); ok("player gets no TV page", G(a, "GET", "/tv")[0] == 403)
ok("TV gets its page", G(v, "GET", "/tv")[0] == 200); ok("player page", G(a, "GET", "/play?heroes=Ash")[0] == 200)
ok("other campaign's picture hidden", G(a, "GET", "/portrait/bob?campaign=secretcamp")[0] == 404); ok("other maps hidden", G(a, "GET", "/map/img/secret.png")[0] == 404)
for p in ("/portrait/..%2f..%2fstate.md", "/map/img/..%2f..%2fstate.md", "/audio/sfx/..%2f..%2f.token", "//console", "/./console", "/game/../console", "/%63onsole", "/console/", "/CONSOLE"):
    r = G(a, "GET", p); ok("path trick " + p, r[0] in (400, 403, 404) and b"console-pin" not in r[1], r[0])
ok("other site cannot post", G(a, "POST", "/game/hello", {}, h={"Origin": "https://evil.example"})[0] == 403); ok("no origin refused", G(a, "POST", "/game/hello", {}, h={"Origin": None})[0] == 403)
ok("wrong host refused (gateway)", G(a, "GET", "/game", host="evil.example")[0] == 421); ok("wrong host refused (table)", req(5101, "GET", "/console", host="evil.example")[0] == 421)
ok("smuggled headers ignored", G(a, "POST", "/game/guide", {}, h={"X-DND-Token": A})[0] == 404 and "openai_key" not in J(G(a, "GET", "/game?admin=1", h={"X-DND-Token": A})))
ok("big body refused", G(a, "POST", "/player-input/stage", raw=b'{"a":"' + b"x" * 70000 + b'"}')[0] == 413); ok("junk body refused", G(a, "POST", "/game/hello", raw=b"[1]")[0] == 400)
ok("odd methods refused", req(5180, "PUT", "/game", None, {"Cookie": "dnd=" + a})[0] == 405)
ok("console needs PIN", b"Console PIN" in req(5101, "GET", "/console")[1]); ok("transcript needs PIN", req(5101, "GET", "/transcript")[0] == 302); ok("invites need the console", req(5101, "GET", "/invites")[0] == 403 and req(5101, "POST", "/invites", {"op": "add", "name": "x"}, {"X-DND-Token": P})[0] == 403)
ok("headers", all(k in ra[2] for k in ("Content-Security-Policy", "X-Content-Type-Options", "Referrer-Policy")))
n = [G(a, "POST", "/player-input/stage", {"character": "Ash", "text": f"go {i}"})[0] for i in range(12)]; ok("move limit", 429 in n, n)
time.sleep(5)
# transcript
tx = H + "/.claude/dnd/campaigns/testcamp/transcript/"; rows = [json.loads(l) for l in open(tx + "log.jsonl")]
ok("transcript has both sides, no secrets", any(r["kind"] == "dm" for r in rows) and any(r["kind"] == "player" and "zebra" in r["text"] for r in rows) and "SECRET-" not in open(tx + "log.jsonl").read()); ok("transcript session marked", rows[0]["kind"] == "session" or any(r["kind"] == "session" for r in rows))
# Claude cost and cap
g = J(T("GET", "/game?admin=1")); pr = [json.loads(l) for l in open(H + "/fake_prompts.log")]
ok("Claude cost adds up by differences", abs(g["claude_spend"]["game"]["usd"] - .5 * g["claude_spend"]["game"]["turns"]) < .01, g["claude_spend"])
T("POST", "/game/save", {"claude_cap": .5}); k = len(pr); time.sleep(50) if n.count(429) else None
G(a, "POST", "/player-input/stage", {"character": "Ash", "text": "one more"}); G(a, "POST", "/player-input/ready", {"character": "Ash", "ready": True}); time.sleep(5)
g = J(T("GET", "/game?admin=1")); ok("Claude cap stops turns", len(open(H + "/fake_prompts.log").readlines()) == k and "limit" in g["host"]["detail"], g["host"])
# removal closes everything at once
iid = next(i["id"] for i in J(T("GET", "/invites"))["invites"] if i["name"] == "Ann" and not i["revoked"] and i["devices"])
for i in J(T("GET", "/invites"))["invites"]:
    if i["name"] == "Ann": T("POST", "/invites", {"op": "revoke", "id": i["id"]})
ok("removed player is out", G(a, "GET", "/game")[0] == 401 and G(None, "POST", "/i/redeem", {"token": ta})[0] == 403); T("POST", "/game/notice", {"text": "tick"}); th.join(25)
ok("removed player's live feed closes", ("closed", 1) in ev, ev[-1][0])
# ending still works over the cap; next session starts clean with the transcript
T("POST", "/game/end", {"save": True}); time.sleep(7); ok("ended, closing save ran", J(T("GET", "/game"))["status"] == "ended" and len(open(H + "/fake_prompts.log").readlines()) == k + 1, J(T("GET", "/game"))["status"])
ok("ended: feed closed to players", G(b, "GET", "/stream")[0] == 409)
T("POST", "/game/start", {"campaign_mode": "continue", "campaign": "testcamp", "heroes": ["Ash", "Bea"], "claude_cap": 15}); T("POST", "/game/begin"); time.sleep(6)
last = [json.loads(l) for l in open(H + "/fake_prompts.log")][-1]
ok("new session: clean conversation + transcript", not last["resume"] and last["sess"] != pr[0]["sess"] and "transcript/session-001.md" in last["p"], last["p"][:200])
T("POST", "/game/end"); time.sleep(6)
codes = [G(None, "POST", "/i/redeem", {"token": "y" * 43})[0] for _ in range(15)]; ok("invite guessing limited", 429 in codes)
print("\n%d failed" % len(fails), fails)
