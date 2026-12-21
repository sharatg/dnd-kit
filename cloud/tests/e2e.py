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
ok("no invites before a game", T("POST", "/invites", {"op": "add", "name": "Ann", "role": "player"})[0] == 400)
ok("start", T("POST", "/game/start", {"name": "T", "campaign_mode": "continue", "campaign": "testcamp", "heroes": ["Ash", "Bea"], "auto_host": True, "claude_cap": 15})[0] == 200)
ta, tb, tv = invite("Ann", "player"), invite("Ben", "player"), invite("Den", "tv")
ok("same name twice refused", T("POST", "/invites", {"op": "add", "name": "ann", "role": "player"})[0] == 400)
T("POST", "/game/end"); time.sleep(3)
(a, ra), (b, _), (v, _) = enter(ta), enter(tb), enter(tv)
ok("cookie HttpOnly+SameSite", "HttpOnly" in ra[2]["Set-Cookie"] and "SameSite=Lax" in ra[2]["Set-Cookie"])
raw = open(H + "/.config/claude-dnd/invites.json").read()
ok("tokens not stored readable", ta not in raw and a not in raw)
ok("bad invite refused", G(None, "POST", "/i/redeem", {"token": "x" * 43})[0] == 403)
for p in ("/game", "/stream", "/map/state", "/portrait/ash", "/tts", "/whoami", "/portraits", "/srd-lookup?name=fireball", "/srd-spells"):
    ok("no invite: " + p, G(None, "GET", p)[0] in (401, 404))
ok("no invite gets only the door", b"invite link" in G(None, "GET", "/")[1] and b"invite link" in G(None, "GET", "/tv")[1])
ok("no game yet: feed closed", G(a, "GET", "/stream")[0] == 409)
# start a game from the console
ok("start", T("POST", "/game/start", {"name": "T", "campaign_mode": "continue", "campaign": "testcamp", "heroes": ["Ash", "Bea"], "auto_host": True, "claude_cap": 15})[0] == 200)
time.sleep(2.2)
time.sleep(2.2); j = J(G(a, "POST", "/game/join", {"code": "0000"})); ok("link knows its player", j.get("mine") == ["Ann"], j); gen = j.get("gen"); ok("player joins without a code", j["ok"] and j["token"] == "invite")
J(G(v, "POST", "/game/join", {"code": ""})); J(G(b, "POST", "/game/join", {}))
hello = lambda ck, hs, seat="hero": J(G(ck, "POST", "/game/hello", {"device": "spoof", "seat": seat, "heroes": hs, "gen": gen}))
ok("Ann sits as Ash", hello(a, ["Ash"])["ok"]); ok("Ben cannot take Ash", not hello(b, ["Ash"])["ok"]); ok("Ben sits as Bea", hello(b, ["Bea"])["ok"])
ok("Ben cannot sit as Ann", not hello(b, ["Ann"])["ok"]); ok("seat remembered", J(G(a, "POST", "/game/join", {}))["mine"] == ["Ash"])
ok("unknown hero refused", not hello(b, ["Strahd"])["ok"]); ok("wrong seat is told so", hello(a, ["Ash"], "tv").get("wrong") == "player"); hello(v, [], "tv")
both = lambda m, p, b_=None, **h: req(5180, m, p, b_, dict(h, Cookie=f"dnd={a}; dnd-tv={v}"))
ok("one browser, both pages", both("GET", "/tv")[0] == 200 and both("GET", "/play?heroes=Ash")[0] == 200)
ok("each tab knows its role", J(both("GET", "/whoami", **{"X-DND-As": "tv"}))["role"] == "tv" and J(both("GET", "/whoami", **{"X-DND-As": "player"}))["role"] == "player")
ok("a hint is not a pass", J(G(a, "GET", "/whoami", h={"X-DND-As": "tv"}))["role"] == "player" and G(a, "GET", "/tv", h={"X-DND-As": "tv"})[0] == 403)
dev = J(T("GET", "/game?admin=1"))["devices"]
ok("a player cannot pose as the TV", sum(d["seat"] == "tv" for d in dev) == 1, dev); ok("device ids not spoofable", all(d["id"].startswith("gw-") for d in dev))
ev = []; th = threading.Thread(target=feed, args=(a, "/stream?character=Ash", 60, ev)); th.start()
def lib_up(name, files, secret=False, host_ck=None):
    bd = "xLIBx"; parts = [f'--{bd}\r\nContent-Disposition: form-data; name="{k}"\r\n\r\n{v}\r\n'.encode() for k, v in (("name", name), ("use", "1"), ("secret", "1" if secret else "0"))]
    for fn, data in files: parts.append(f'--{bd}\r\nContent-Disposition: form-data; name="files"; filename="{fn}"\r\nContent-Type: application/octet-stream\r\n\r\n'.encode() + data + b"\r\n")
    raw = b"".join(parts) + f"--{bd}--\r\n".encode(); h = {"Content-Type": f"multipart/form-data; boundary={bd}"}
    if host_ck: return req(5180, "POST", "/library/upload", None, dict(h, Cookie="dnd=" + host_ck), raw=raw)
    return req(5101, "POST", "/library/upload", None, dict(h, **{"X-DND-Token": A}), raw=raw)
vol = ("# Ithel\n\nA dry city. " + "Pears grow in the old riverbed. " * 30 + "\n\n## The Ninth of Reedfall\n\nThe river returns for ninety-three minutes. " + "Fish swim. " * 40).encode()
lu = lib_up("Codex Test", [("vol1.md", vol), ("vol2.txt", b"Seven Doors Uphill. " * 40)]); lj = J(lu)
ok("library uploaded and split", lu[0] == 200 and lj["entries"] >= 3 and lj["chosen"] == ["codex-test"], lu[1][:200])
ok("secret file marked", J(lib_up("Codex Test", [("truth.md", b"# The Truth\n\n" + b"The river is alive. " * 30)], secret=True))["entries"] >= 4 and "SECRET" in open(H + "/.claude/dnd/libraries/codex-test/index.md").read())
ok("bad library file refused", lib_up("Codex Test", [("x.exe", b"MZ" * 40)])[0] == 400 and lib_up("Codex Test", [("e.pdf", b"nope")])[0] == 400)
ok("players cannot touch libraries", lib_up("Hack", [("a.md", vol)], host_ck=a)[0] in (403, 404) and G(a, "GET", "/libraries")[0] in (403, 404) and G(a, "POST", "/library/remove", {"id": "codex-test"})[0] in (403, 404))
T("POST", "/game/save", {"libraries": ["codex-test", "../etc", "nope"]}); ok("only real libraries can be chosen", J(T("GET", "/game?admin=1"))["libraries"] == ["codex-test"])
ok("begin", T("POST", "/game/begin")[0] == 200); time.sleep(6)
bp = [json.loads(l)["p"] for l in open(H + "/fake_prompts.log")]
ok("DM told about the library", any("Reference libraries" in x and "libraries/codex-test/index.md" in x for x in bp), [x[-300:] for x in bp][-1:])
ok("DM may read the chosen library only", any("libraries/codex-test/**" in r for r in json.loads(open(H + "/fake_prompts.log").readlines()[-1])["allowed"]) and not any("libraries/**" in r for r in json.loads(open(H + "/fake_prompts.log").readlines()[-1])["allowed"]))
ok("library in use cannot be deleted", T("POST", "/library/remove", {"id": "codex-test"})[0] == 409)
open(H + "/.claude/dnd/campaigns/testcamp/characters/Ash.md", "a").write("\n## Abilities\nSTR 10 (+0) · DEX 15 (+2) · CON 16 (+3) · INT 12 (+1) · WIS 14 (+2) · CHA 8 (-1)\n**Saves:** STR +2\n")
T("POST", "/stats", {"players": [{"name": "Ash", "hp": {"current": 9, "max": 9}}]})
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
# who else is here: typing, away, left
_ppl = lambda: {p["name"]: p["doing"] for p in hello(a, ["Ash"]).get("people", [])}
_do = lambda ck, x, **k: G(ck, "POST", "/game/doing", dict({"device": "spoof", "doing": x}, **k))
hello(b, ["Bea"]); ok("people: both players are here", _ppl() == {"Ash": "here", "Bea": "here"}, _ppl())
_do(b, "typing", text="PEEK-DRAFT"); time.sleep(1)
ok("people: typing reaches the other screen's feed", any({"name": "Bea", "doing": "typing"} in e[1].get("table_people", []) for e in ev if e[0] == "ev"))
ok("people: what they write is not sent", "PEEK-DRAFT" not in json.dumps(ev))
_do(b, "<b>rude</b>"); ok("people: only known words", _ppl().get("Bea") == "here", _ppl())
_do(b, "typing"); time.sleep(9.5); ok("people: typing runs out by itself", _ppl().get("Bea") == "here", _ppl())
_do(b, "away"); ok("people: screen put away", _ppl().get("Bea") == "away", _ppl())
ok("people: the TV and strangers cannot set it", _do(v, "typing")[0] == 404 and _do(None, "typing")[0] in (401, 403, 404))
G(b, "POST", "/game/bye", {}); ok("people: leaving shows", _ppl().get("Bea") == "left", _ppl())
ok("people: and coming back", hello(b, ["Bea"])["ok"] and _ppl().get("Bea") == "here", _ppl())
r = T("POST", "/dice-request", {"character": "Ash", "spec": "1d20", "modifier": 2}); rid = J(r).get("request_id")
d = J(G(a, "POST", "/player-input/dice", {"character": "Ash", "spec": "20d100", "modifier": 100, "request_id": rid})); ok("dice cannot be rigged", 3 <= d.get("total", 0) <= 22, (r, d))
T("POST", "/game/guide", {"text": "SECRET-GUIDANCE", "when": "next"}); T("POST", "/game/notice", {"text": "SECRET-NOTICE"}); time.sleep(1)
blob = json.dumps([e[1] for e in ev if e[0] == "ev"])
ok("feed hides owner notes, costs, codes", not any(s in blob for s in ("SECRET-", '"cost"', "table_notice", "device_request", '"code"')))
time.sleep(3); sa = next((p.get("ability_scores") for p in json.load(open(RT + "stats.json"))["players"] if p["name"] == "Ash"), None)
ok("missing ability scores filled from the sheet", sa and sa["str"]["score"] == 10 and sa["dex"]["mod"] == "+2" and sa["cha"]["mod"] == "-1", sa)
ok("feed hides console instructions", "(Table console)" not in blob and any("(Table console)" in json.loads(x)["p"] for x in open(H + "/fake_prompts.log")))
ok("no real token anywhere", A not in blob and P not in blob and all(A.encode() not in G(a, "GET", x)[1] and P.encode() not in G(a, "GET", x)[1] for x in ("/", "/play?heroes=Ash", "/map", "/game?admin=1")))
for m, p in [("GET", "/console"), ("GET", "/classic"), ("GET", "/transcript"), ("GET", "/invites"), ("POST", "/invites"), ("POST", "/console/login"), ("POST", "/game/start"), ("POST", "/game/end"),
             ("POST", "/game/apikey"), ("POST", "/game/guide"), ("POST", "/game/save"), ("POST", "/game/host"), ("POST", "/game/portrait"), ("POST", "/game/module"), ("POST", "/game/kick"), ("POST", "/game/show"), ("POST", "/chunk"),
             ("POST", "/stats"), ("POST", "/clear"), ("POST", "/voice"), ("POST", "/map/dm"), ("POST", "/device/approve"), ("POST", "/dice-request"), ("GET", "/character/Ash"), ("GET", "/campaign-cast?campaign=testcamp"),
             ("POST", "/player-input"), ("POST", "/player-input/drain"), ("POST", "/queue/consumed"), ("POST", "/audio-toggle"), ("POST", "/game/begin"), ("POST", "/game/spoken")]:
    s = G(a, m, p, {} if m == "POST" else None)[0]; ok(f"player blocked: {m} {p}", s in (403, 404), s)
ok("TV cannot send moves or talk", G(v, "POST", "/player-input/stage", {"character": "Ash", "text": "x"})[0] == 404 and G(v, "POST", "/hear/start", {})[0] == 404)
ok("TV cannot read arbitrary text", G(v, "POST", "/tts", {"text": "read my novel"})[0] == 403); ok("player cannot read arbitrary text either", G(a, "POST", "/tts", {"text": "read my novel"})[0] == 403)
ok("player screen can hear the narrator", G(a, "POST", "/tts", {"text": "The TV is ready for adventure."})[0] not in (403, 404))
# ElevenLabs narrator (against tests/fake_eleven.py)
ok("a bad ElevenLabs key is refused", T("POST", "/game/apikey", {"elevenlabs_api_key": "short"})[0] == 400)
ej = J(T("POST", "/game/apikey", {"elevenlabs_api_key": "el" * 15}))
ok("ElevenLabs key saved and its voices listed", ej.get("eleven_key", "").endswith("elel") and ej.get("voices_eleven") == ["Brian", "George", "Old Wise"], ej)
T("POST", "/game/save", {"voice_engine": "elevenlabs", "voice_eleven": "Brian", "eleven_model": "eleven_v3"})
ga = J(T("GET", "/game?admin=1")); ok("console shows the ElevenLabs settings", ga.get("voice_engine") == "elevenlabs" and ga.get("voice_eleven") == "Brian" and ga.get("eleven_model") == "eleven_v3", {k: ga.get(k) for k in ("voice_engine", "voice_eleven", "eleven_model")})
ok("the key never reaches a player", b"elelel" not in G(a, "GET", "/game")[1] and b"elelel" not in T("GET", "/game?admin=1")[1])
_r = G(a, "POST", "/tts", {"text": "The TV is ready for adventure."}); st, au = _r[0], _r[1]
el_log = [json.loads(x) for x in open(H + "/fake_eleven.log")] if os.path.exists(H + "/fake_eleven.log") else []
tts_calls = [x for x in el_log if x["path"].startswith("/v1/text-to-speech/")]
ok("ElevenLabs reads the story", st == 200 and len(au) > 40000, (st, len(au)))
ok("with the chosen voice, model and key", tts_calls and tts_calls[-1]["path"].startswith("/v1/text-to-speech/vid-brian") and tts_calls[-1]["body"]["model_id"] == "eleven_v3" and tts_calls[-1]["key"] == "el" * 15, tts_calls[-1:])
G(a, "POST", "/tts", {"text": "The TV is ready for adventure."}); ok("a line already read is not paid for twice", len([x for x in open(H + "/fake_eleven.log") if "text-to-speech" in x]) == len(tts_calls))
sp = [json.loads(x) for x in open(H + "/.local/state/dnd-table/openai_spend.jsonl")]; ok("ElevenLabs spend counted", any(x.get("service") == "elevenlabs" and x["usd"] > 0 for x in sp))
open(H + "/fake_eleven.log.quota", "w").close()                        # fake_eleven now answers quota_exceeded
_q = G(a, "POST", "/tts", {"text": "This is my storytelling voice."}); os.remove(H + "/fake_eleven.log.quota")
ok("ElevenLabs out of credits and no OpenAI key: an error, the page uses its own voice", _q[0] == 503 and not J(T("GET", "/game?admin=1")).get("voice_fallback"), _q[0])
T("POST", "/game/save", {"voice_engine": "local"}); T("POST", "/game/apikey", {"elevenlabs_api_key": ""})
ok("ElevenLabs key removed", not J(T("GET", "/game?admin=1")).get("eleven_key"))
ok("player gets no TV page", G(a, "GET", "/tv")[0] == 403)
ok("TV gets its page", G(v, "GET", "/tv")[0] == 200); sp = J(G(a, "GET", "/srd-spells")).get("spells", []); ok("players get the SRD spell list", len(sp) > 300 and any(x["n"] == "Cure Wounds" and "Cleric" in x["c"] and x["l"] == 1 for x in sp))
ok("player page", G(a, "GET", "/play?heroes=Ash")[0] == 200)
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
T("POST", "/game/save", {"claude_cap": 15}); np = len(open(H + "/fake_prompts.log").readlines())
l, _ = enter(invite("Jon", "player")); time.sleep(2.5); j2 = J(G(l, "POST", "/game/join", {})); ok("late joiner gets own seat", j2.get("mine") == ["Jon"], j2)
ok("late joiner sits", hello(l, ["Jon"])["ok"]); hello(l, ["Jon"]); time.sleep(8)
late = [json.loads(x)["p"] for x in open(H + "/fake_prompts.log")][np:]; ok("DM told once about the new player", sum("new player, Jon" in x for x in late) == 1, late)
ok("late joiner can talk", G(l, "POST", "/player-input/stage", {"character": "Jon", "text": "I am a wizard"})[0] == 204)
DMT = hmac.new(A.encode(), b"dm", hashlib.sha256).hexdigest(); D5 = lambda meth, p, body=None: req(5101, meth, p, body, {"X-DND-Token": DMT})
D5("POST", "/stats", {"players": [{"name": "Ash"}, {"name": "Bea"}, {"name": "Zug"}]}); time.sleep(2.5); ok("a hero without a Player line finds the one person waiting", hello(l, ["Jon"]).get("mine") == ["Zug"])
ok("an older unclaimed hero is not given away", hello(l, ["Jon"]).get("mine") != ["Bea"])
open(H + "/.claude/dnd/campaigns/testcamp/characters/Zug.md", "w").write("# Zug\n**Player:** Kim\n")
ok("a hero whose sheet names another player is not given away", "mine" not in hello(l, ["Jon"]))
ok("screens know whose hero is whose", J(G(l, "GET", "/game")).get("owners", {}).get("Zug") == "Kim")
open(H + "/.claude/dnd/campaigns/testcamp/characters/Wiz.md", "w").write("# Wiz\n- **Player:** Jon\n")
G(l, "GET", "/game"); hello(l, ["Jon"]); D5("POST", "/stats", {"players": [{"name": "Ash"}, {"name": "Bea"}, {"name": "Wiz"}]}); ok("a brand-new hero is accepted at once", hello(l, ["Wiz"])["ok"])
D5("POST", "/stats", {"players": [{"name": "Mara Venn", "companion": True, "hp": {"current": 9, "max": 9}}]}); time.sleep(0.5)
ok("a companion is not a hero anyone can take", "Mara Venn" not in (J(G(l, "GET", "/game")).get("party") or []) and "Mara Venn" not in (hello(l, ["Jon"]).get("mine") or []))
ok("a finished hero goes to its player", hello(l, ["Jon"]).get("mine") == ["Wiz"]); ok("and only to them", "mine" not in hello(b, ["Bea"])); ok("player sits as the new hero", hello(l, ["Wiz"])["ok"])
r = J(D5("POST", "/dice-request", {"character": "Ash", "spec": "1d20"})); ok("the DM can read a roll", D5("GET", "/dice-request/" + str(r.get("request_id")))[0] == 200, r)
time.sleep(4); n0 = len(open(H + "/fake_prompts.log").readlines())
r = J(D5("POST", "/dice-request", {"character": "Ash", "spec": "1d20", "label": "Waited for"})); D5("GET", "/dice-request/" + r["request_id"]); G(a, "POST", "/player-input/dice", {"character": "Ash", "spec": "1d20", "request_id": r["request_id"], "label": "Waited for"})
r = J(D5("POST", "/dice-request", {"character": "Ash", "spec": "1d20", "label": "Late one"})); time.sleep(7); G(a, "POST", "/player-input/dice", {"character": "Ash", "spec": "1d20", "request_id": r["request_id"], "label": "Late one"}); time.sleep(8)
lp = [json.loads(x)["p"] for x in open(H + "/fake_prompts.log").readlines()[n0:]]
ok("a late roll reaches the DM", any("after you had stopped waiting" in x and "Late one" in x for x in lp), lp)
ok("a roll the DM waited for is not sent twice", not any("Waited for" in x for x in lp), lp)
n1 = len(open(H + "/fake_prompts.log").readlines())
open(RT + ".input_queue", "a").write("[Ash]: I rolled it, it was a 20\n"); time.sleep(5); st = []
tp = [json.loads(x)["p"] for x in open(H + "/fake_prompts.log")][n1:] + [str(st)]
ok("a typed roll is flagged to the DM as not a roll", any("typed a dice result" in x and "it was a 20" in x for x in tp), tp)
n2 = len(open(H + "/fake_prompts.log").readlines())
open(RT + ".input_queue", "a").write("[Ash]: flood one\n[Ash]: flood two\n[Bea]: I keep watch\n[Ash]: flood three\n"); time.sleep(5)
fp = [json.loads(x)["p"] for x in open(H + "/fake_prompts.log")][n2:]
ok("one move per hero per turn: the latest wins", len(fp) == 1 and "flood three" in fp[0] and "flood one" not in fp[0] and "flood two" not in fp[0] and "[Bea]: I keep watch" in fp[0], fp)
# the Lore tab: the DM writes it with lore.py; players read only the game being played
import subprocess as _sp
_LP = H + "/.claude/plugins/cache/neural-initiative/dm/2.7.0/skills/dnd/display/lore.py"; _CD = H + "/.claude/dnd/campaigns/testcamp"
_env = dict(os.environ, DND_CAMPAIGN_ROOT=H + "/.claude/dnd")
ok("lore: empty to start", J(G(a, "GET", "/lore")).get("entries") == [], J(G(a, "GET", "/lore")))
_r = _sp.run([sys.executable, _LP, _CD], input="## Person: Ilsa Varn\nCaptain of the watch at Thornford.\n## Place: Thornford\nA market town.\n## Event: The bridge\nThe party held the burning bridge.\n", capture_output=True, text=True, env=_env)
_l = J(G(a, "GET", "/lore"))
ok("lore: the DM adds people, places and events", _r.returncode == 0 and [e["name"] for e in _l["entries"]] == ["Ilsa Varn", "Thornford"] and _l["chronicle"][0]["title"] == "The bridge", (_r.stdout, _r.stderr, _l))
_sp.run([sys.executable, _LP, _CD], input="## Person: ilsa varn\nCaptain of the watch; owes the party a favour.\n", capture_output=True, text=True, env=_env)
_l2 = J(G(a, "GET", "/lore"))
ok("lore: learning more rewrites the entry", len(_l2["entries"]) == 2 and "favour" in _l2["entries"][0]["text"] and _l2["rev"] > _l["rev"], _l2)
ok("lore: the check-in carries its revision", hello(a, ["Ash"]).get("lore_rev") == _l2["rev"])
_r = _sp.run([sys.executable, _LP, H + "/.claude/dnd/characters"], input="## Person: X\ny\n", capture_output=True, text=True, env=_env)
ok("lore: refuses anything but a campaign folder", _r.returncode != 0 and not os.path.exists(H + "/.claude/dnd/characters/lore.json"), _r.stderr)
ok("lore: no other campaign by query", J(G(a, "GET", "/lore?campaign=other-world")).get("rev") == _l2["rev"])
# line of sight (a per-game trial setting): players get only foes the party can see; the DM sees all
T("POST", "/game/save", {"map_vision": "party", "map_style": "painted"})
D5("POST", "/map/dm", {"op": "load", "map": {"name": "lostest", "grid": ["..........", ".####.....", ".#..#.....", ".####.....", "..........", ".........."], "party_start": ["B5", "C5"]}})
D5("POST", "/map/dm", {"op": "place", "name": "Ash", "cell": "B5", "kind": "pc"}); D5("POST", "/map/dm", {"op": "place", "name": "Hidden Ghoul", "cell": "C3"}); D5("POST", "/map/dm", {"op": "place", "name": "Open Bandit", "cell": "H5"}); D5("POST", "/map/dm", {"op": "show"}); time.sleep(.5)
_dm = J(D5("GET", "/map/state")); _pl = J(G(a, "GET", "/map/state"))
ok("spell effects setting reaches the map, apart from the effect list", _pl.get("fx_mode") == "simple" and isinstance(_pl.get("fx"), list), {k: _pl.get(k) for k in ("fx_mode", "fx")})
T("POST", "/game/save", {"map_fx": "engine"}); _pe = J(G(a, "GET", "/map/state")); T("POST", "/game/save", {"map_fx": "simple"})
ok("spell effects setting: engine when the game asks for it", _pe.get("fx_mode") == "engine" and isinstance(_pe.get("fx"), list), {k: _pe.get(k) for k in ("fx_mode", "fx")})
ok("line of sight: the DM sees the foe behind walls", any(t["name"] == "Hidden Ghoul" for t in _dm["tokens"]), _dm.get("tokens"))
ok("line of sight: players don't get the foe behind walls", not any(t["name"] == "Hidden Ghoul" for t in _pl["tokens"]) and any(t["name"] == "Open Bandit" for t in _pl["tokens"])
   and "Ghoul" not in json.dumps(_pl.get("log")) and len(_pl.get("vision", "")) == 60, _pl)
_f = []; threading.Thread(target=feed, args=(a, "/map/stream", 4, _f), daemon=True).start(); time.sleep(2.5)
ok("line of sight: the live map feed hides it too", any(k == "ev" for k, _ in _f) and all("Hidden Ghoul" not in json.dumps(v) for k, v in _f if k == "ev"), _f[:2])
ok("painted map: three.js and the painter load, nothing else", G(a, "GET", "/map/three/three.module.js")[0] == 200 and G(a, "GET", "/map/three/painted.js")[0] == 200
   and G(a, "GET", "/map/three/../table.py")[0] in (403, 404) and G(a, "GET", "/map/three/x.js")[0] == 404)
# doors: a shut door hides the room; a hero can step into it (which opens it) but not walk through; the DM can shut it
D5("POST", "/map/dm", {"op": "load", "map": {"name": "doortest", "grid": ["..........", ".####.....", ".#..#.....", ".#+##.....", "..........", ".........."]}})
D5("POST", "/map/dm", {"op": "place", "name": "Ash", "cell": "C6", "kind": "pc"}); D5("POST", "/map/dm", {"op": "place", "name": "Door Ghoul", "cell": "D3"}); time.sleep(.3)
_hid = lambda: not any(t["name"] == "Door Ghoul" for t in J(G(a, "GET", "/map/state"))["tokens"])
_h0 = _hid(); _thru = J(D5("POST", "/map/dm", {"op": "move", "name": "Ash", "cell": "C3"})); _in = J(D5("POST", "/map/dm", {"op": "move", "name": "Ash", "cell": "C4"})); time.sleep(.3)
ok("doors: shut hides the room; no walking through; stepping in opens it", _h0 and not _thru.get("ok") and _in.get("ok") and "opens the door" in _in.get("msg", "") and not _hid(), (_h0, _thru, _in))
D5("POST", "/map/dm", {"op": "move", "name": "Ash", "cell": "C5"}); _sh = J(D5("POST", "/map/dm", {"op": "door", "cell": "C4", "open": False})); time.sleep(.3)
ok("doors: the DM can shut one, and the room is hidden again", _sh.get("ok") and _hid() and J(D5("POST", "/map/dm", {"op": "door", "cell": "A1", "open": True})).get("ok") is not True, _sh)
# a hidden foe must not leave a hole in a player's reach; walking into it is stopped without naming it
D5("POST", "/map/dm", {"op": "load", "map": {"name": "reachtest", "grid": ["........", "..#.....", "..#.....", "..#.....", "........"]}})
D5("POST", "/map/dm", {"op": "place", "name": "Ash", "cell": "A3", "kind": "pc"}); D5("POST", "/map/dm", {"op": "place", "name": "Corner Ghoul", "cell": "D3"}); time.sleep(.3)
_rp = J(G(a, "GET", "/map/reach?token=Ash")); _rd = J(D5("GET", "/map/reach?token=Ash"))
_mv = J(G(a, "POST", "/map/move", {"character": "Ash", "token": "Ash", "x": 3, "y": 2}))
ok("a hero's action on the map reaches the table", G(a, "POST", "/map/act", {"character": "Ash", "token": "Ash", "slot": "action", "name": "Dodge"})[0] != 403)
ok("line of sight: no reach hole where an unseen foe stands", [3, 2] in [c[:2] for c in _rp.get("cells", [])] and [3, 2] not in [c[:2] for c in _rd.get("cells", [])]
   and not _mv.get("ok") and "unseen" in json.dumps(_mv) and "Ghoul" not in json.dumps(_mv), (_rp, _mv))
# the DM runs other creatures' turns without moving the pointer, then names the same hero again: that is a new turn
def _ash():
    return next(t for t in J(T("GET", "/map/state"))["tokens"] if t["id"] == "ash")
T("POST", "/stats", {"turn_order": {"current": "Ash", "round": 1}}); time.sleep(.2); _a0 = _ash()["left"]
G(a, "POST", "/map/endturn", {"character": "Ash", "token": "Ash"}); _a1 = _ash()["left"]
D5("POST", "/map/dm", {"op": "move", "name": "Corner Ghoul", "cell": "E3"})
T("POST", "/stats", {"turn_order": {"current": "Ash", "round": 1}}); time.sleep(.2); _a2 = _ash()
ok("same hero named again after others' turns: fresh movement and actions", _a0 == 30 and _a1 == 0 and _a2["left"] == 30 and not _a2["turn"]["ended"], (_a0, _a1, _a2.get("turn")))
G(a, "POST", "/map/move", {"character": "Ash", "token": "Ash", "x": 1, "y": 2}); _a3 = _ash()["left"]
T("POST", "/stats", {"turn_order": {"current": "Ash", "round": 1}}); time.sleep(.2); _a4 = _ash()["left"]
ok("the same hero named again mid-turn: nothing resets", _a3 == 25 and _a4 == 25, (_a3, _a4))
T("POST", "/stats", {"players": [{"name": "Ash", "conditions": ["Restrained (web)"]}]}); time.sleep(.2)
_wb = J(G(a, "POST", "/map/move", {"character": "Ash", "token": "Ash", "x": 1, "y": 3})); _a5 = _ash()
ok("restrained: speed 0, the move is refused and says why", not _wb.get("ok") and "Restrained" in json.dumps(_wb) and _a5["left"] == 0 and _a5["turn"]["held"] == "Restrained", (_wb, _a5.get("turn")))
T("POST", "/stats", {"players": [{"name": "Ash", "conditions": []}]}); time.sleep(.2)
ok("free again: movement comes back", _ash()["left"] == 25, _ash().get("turn"))
T("POST", "/stats", {"turn_order": None})
T("POST", "/game/save", {"map_vision": "off", "map_style": "classic"}); D5("POST", "/map/dm", {"op": "clear"})
ok("line of sight off: everything shows again", "vision" not in J(G(a, "GET", "/map/state")))
ok("the DM pass still opens nothing else", all(D5(m, p, {} if m == "POST" else None)[0] == 403 for m, p in [("POST", "/game/start"), ("GET", "/invites"), ("POST", "/game/apikey"), ("POST", "/device/approve"), ("GET", "/game?admin=1")]))
T("POST", "/game/save", {"claude_cap": .5}); k = len(open(H + "/fake_prompts.log").readlines())
import base64
JPG = base64.b64decode("/9j/4AAQSkZJRgABAQAAAQABAAD/2wBDAAMCAgICAgMCAgIDAwMDBAYEBAQEBAgGBgUGCQgKCgkICQkKDA8MCgsOCwkJDRENDg8QEBEQCgwSExIQEw8QEBD/yQALCAABAAEBAREA/8wABgAQEAX/2gAIAQEAAD8A0s8g/9k=")
EXIF = JPG[:2] + b"\xff\xe1\x00\x10GPS-SECRET-PLC" + JPG[2:]
ph = lambda ck, raw: G(ck, "POST", "/me/photo", raw=raw, h={"Content-Type": "image/jpeg"})
ok("photo saved", ph(b, EXIF)[0] == 200); r = G(b, "GET", "/me/photo"); ok("photo back to its owner without hidden data", r[0] == 200 and b"SECRET" not in r[1] and r[1][:3] == b"\xff\xd8\xff")
ok("nobody else sees it", G(a, "GET", "/me/photo")[0] == 404 and G(v, "GET", "/me/photo")[0] == 404 and G(None, "GET", "/me/photo")[0] == 401)
ok("not a picture refused", ph(b, b"<svg onload=alert(1)>")[0] == 400 and ph(b, b"\xff\xd8\xff" + b"x" * 700000)[0] in (400, 413))
ok("TV cannot add a photo", ph(v, JPG)[0] == 404); ok("redraw is not public", G(b, "POST", "/game/portrait/redraw", {})[0] == 404)
import glob as _g
ok("photo file is private", [oct(os.stat(x).st_mode & 0o777) for x in _g.glob(H + "/.config/claude-dnd/photos/*")] == ["0o600"])
ok("photo deleted", G(b, "POST", "/me/photo/delete", {})[0] == 200 and G(b, "GET", "/me/photo")[0] == 404 and not _g.glob(H + "/.config/claude-dnd/photos/*.jpg"))
outs = []
for i in range(16):
    o = []; outs.append(o); threading.Thread(target=feed, args=(b, "/stream?character=Bea", 12, o), daemon=True).start(); time.sleep(.15)
time.sleep(2); ok("a new feed is never refused", all(o and o[0] == ("status", 200) for o in outs), [o[:1] for o in outs]); time.sleep(12)
o = []; threading.Thread(target=feed, args=(b, "/stream?character=Bea", 8, o), daemon=True).start(); time.sleep(2); T("POST", "/chunk", {"text": "after many feeds"}); time.sleep(2)
ok("feed works after many closed ones", any("after many feeds" in str(x) for x in o))
# removal closes everything at once
iid = next(i["id"] for i in J(T("GET", "/invites"))["invites"] if i["name"] == "Ann" and not i["revoked"] and i["devices"])
for i in J(T("GET", "/invites"))["invites"]:
    if i["name"] == "Ann": T("POST", "/invites", {"op": "revoke", "id": i["id"]})
ok("removed player is out", G(a, "GET", "/game")[0] == 401 and G(None, "POST", "/i/redeem", {"token": ta})[0] == 403); T("POST", "/game/notice", {"text": "tick"}); th.join(25)
ok("removed player's live feed closes", ("closed", 1) in ev, ev[-1][0])
# ending still works over the cap; next session starts clean with the transcript
T("POST", "/game/end", {"save": True}); time.sleep(7); ok("ended, closing save ran", J(T("GET", "/game"))["status"] == "ended" and len(open(H + "/fake_prompts.log").readlines()) == k + 1, J(T("GET", "/game"))["status"])
ok("players stay on their page at the end", not hello(b, ["Bea"]).get("rejoin"))
ok("ended: feed closed to players", G(b, "GET", "/stream")[0] == 409)
T("POST", "/game/start", {"campaign_mode": "continue", "campaign": "testcamp", "heroes": ["Ash", "Bea"], "claude_cap": 15}); T("POST", "/game/begin"); time.sleep(6)
last = [json.loads(l) for l in open(H + "/fake_prompts.log")][-1]
ok("new session: clean conversation + transcript", not last["resume"] and last["sess"] != pr[0]["sess"] and "transcript/session-001.md" in last["p"], last["p"][:200])
T("POST", "/game/start", {"campaign_mode": "new", "new_name": "Other World", "name": "O", "auto_host": False}); time.sleep(2.5)
g2 = G(b, "GET", "/game"); ok("old game's player learns nothing of the new game", J(g2)["status"] == "none" and b"Other" not in g2[1], g2[1])
ok("old game's player cannot enter the new game", G(b, "POST", "/game/join", {})[0] == 404 and G(b, "GET", "/stream")[0] == 409 and G(b, "GET", "/portraits")[0] == 409 and not hello(b, ["Ben"])["ok"])
ok("new game starts with no players", J(T("GET", "/game?admin=1"))["players"] == [] and J(T("GET", "/invites"))["invites"] == [])
ok("cannot begin with nobody", T("POST", "/game/begin")[0] == 400)
T("POST", "/game/save", {"players": ["Ghost"]}); ok("form cannot add players", J(T("GET", "/game?admin=1"))["players"] == [])
zz = J(T("POST", "/invites", {"op": "add", "name": "Zoe", "role": "player"})); ok("invite adds the player", J(T("GET", "/game?admin=1"))["players"] == ["Zoe"])
T("POST", "/invites", {"op": "delete", "id": J(T("GET", "/invites"))["invites"][0]["id"]}); ok("delete removes the player", J(T("GET", "/game?admin=1"))["players"] == [])
z1, _ = enter(invite("Zoe", "player")); invite("Max", "player"); time.sleep(2.5)
gz = J(G(z1, "POST", "/game/join", {})).get("gen"); J(G(z1, "POST", "/game/hello", {"device": "z", "seat": "hero", "heroes": ["Zoe"], "gen": gz}))
T("POST", "/game/begin"); time.sleep(1); gw = json.load(open(H + "/.local/state/dnd-table/table_game.json"))
ok("Begin welcomes only who has joined", gw.get("welcomed") == ["Zoe"], gw.get("welcomed"))
ok("live campaign cannot be deleted", T("POST", "/game/campaign/delete", {"campaign": "other-world"})[0] in (404, 409))
T("POST", "/game/end"); time.sleep(3)
ok("campaign without heroes can be continued", T("POST", "/game/start", {"campaign_mode": "continue", "campaign": "secretcamp", "heroes": [], "auto_host": False})[0] == 200)
ok("no such campaign refused", T("POST", "/game/start", {"campaign_mode": "continue", "campaign": "nope", "heroes": []})[0] == 400)
T("POST", "/game/end"); time.sleep(3)
ok("campaign deleted with its invites", T("POST", "/game/campaign/delete", {"campaign": "testcamp"})[0] == 200 and G(b, "GET", "/game")[0] == 401)
codes = [G(None, "POST", "/i/redeem", {"token": "y" * 43})[0] for _ in range(15)]; ok("invite guessing limited", 429 in codes)
print("\n%d failed" % len(fails), fails)
