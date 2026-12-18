#!/usr/bin/env python3
"""Draw character portraits with OpenAI's image API for the table display.

Uses the key, model, picture style and content rating saved in the game console.
Pictures go to <campaign>/portraits/<slug>.png, where the TV and iPads look for them.

    python3 portrait.py <campaign> "<Name>" "<what they look like>"
    python3 portrait.py <campaign> --batch <<'EOF'        (one per line: Name | what they look like)
    python3 portrait.py <campaign> --scene "Caption" "what happens in the picture" --background
        a wide scene picture; the TV shows it as soon as it's drawn. At most one scene every
        3 minutes, unless --asked (the owner asked for this picture).
    add --background to return at once and draw in the background (used by the DM)
    add --force to redraw a picture that already exists
"""
import base64
import json
import os
import re
import subprocess
import sys
import time
import urllib.error
import urllib.request

DATA = os.path.realpath(os.environ.get("DND_CAMPAIGN_ROOT", os.path.expanduser("~/.claude/dnd")))
RT = os.path.realpath(os.environ.get("DND_RUNTIME_DIR", "").strip() or os.path.join(DATA, ".runtime"))
LOG = os.path.join(RT, "table_portraits.log")

RATING = {             # every rating stays non-explicit; the lower ones keep people plainly dressed
    "kids": "Friendly and suitable for young children: no weapons drawn, no blood, nothing scary. No nudity: people are clothed.",
    "pg": "Family friendly: no blood or gore. No nudity: people are clothed.",
    "pg13": "No gore. Dress and draw people as their description says, with no nudity.",
    "r": "Gritty and adult in tone is fine. Dress and draw people as their description says; nothing sexually explicit and no nudity.",
}


def log(msg: str) -> None:
    with open(LOG, "a", encoding="utf-8") as f:
        f.write(time.strftime("%Y-%m-%d %H:%M:%S ") + msg + "\n")


def tell_display(path: str, payload: dict) -> None:
    """POST to the running display (to show a picture or report a problem). Best effort."""
    import ssl
    try:
        disp = os.path.dirname(os.path.abspath(__file__))
        scheme = open(os.path.join(disp, ".scheme"), encoding="utf-8").read().strip() or "http"
        token = open(os.path.join(RT, ".token"), encoding="utf-8").read().strip()
        ctx = None
        if scheme == "https":
            ctx = ssl.create_default_context()
            ctx.check_hostname = False
            ctx.verify_mode = ssl.CERT_NONE
        req = urllib.request.Request(f"{scheme}://localhost:5001{path}", data=json.dumps(payload).encode(),
                                     method="POST", headers={"X-DND-Token": token, "Content-Type": "application/json"})
        urllib.request.urlopen(req, timeout=5, context=ctx)
    except Exception:
        pass


def friendly(msg: str) -> str:
    m = msg.lower()
    if "no credits" in m or "billing" in m or "quota" in m:
        return "OpenAI says the account is out of credits. Add credits at platform.openai.com > Settings > Billing."
    if "does not exist" in m and "model" in m:
        mm = re.search(r"model '([^']+)'", msg)
        return f"OpenAI doesn't know the image model {mm.group(1) + ' ' if mm else ''}(it may have been retired). Set the model in the console's Pictures settings, for example gpt-image-2."
    if "401" in m or "invalid api key" in m or "incorrect api key" in m:
        return "OpenAI rejected the API key. Save a new one in the console."
    if "safety" in m or "moderation" in m or "rejected" in m:
        return "OpenAI refused that picture as against its rules. Try describing it differently."
    return msg


def slug(name: str) -> str:
    # must match table.py's /portrait/<name> lookup
    return "".join(c if c.isalnum() else "-" for c in name.lower()).strip("-")[:60]


# Image models OpenAI has withdrawn, and what to use instead (saved games may still name them).
RETIRED = {"chatgpt-image-latest": "gpt-image-2"}


def settings() -> dict:
    try:
        g = json.load(open(os.path.join(RT, "table_game.json"), encoding="utf-8"))
    except Exception:
        g = {}
    try:
        key = json.load(open(os.path.join(RT, "table_secrets.json"), encoding="utf-8")).get("openai_api_key", "")
    except Exception:
        key = ""
    return {"key": key or os.environ.get("OPENAI_API_KEY", ""),
            "model": RETIRED.get(m, m) if (m := os.environ.get("PORTRAIT_MODEL") or g.get("image_model") or "gpt-image-2") else m,
            "style": g.get("image_style") or "Storybook watercolor illustration",
            "quality": g.get("image_quality") if g.get("image_quality") in ("low", "medium", "high") else "medium",
            "rating": g.get("rating") or "kids",
            "enabled": g.get("portraits", True),
            "scenes": g.get("scene_pics", "key")}


# Image models turn any named character into a person. Say plainly that animals stay animals.
KIND = ("Draw every creature as exactly the kind of being the description says. An animal or beast is a real animal "
        "with its natural body and proportions, standing on its own legs or paws, not a person with an animal's head, "
        "and wears no clothes unless the description says so. ")


def scene_prompt(caption: str, desc: str, s: dict) -> str:
    return (f"Art style, above all else: {s['style']}. "
            f"Illustration of a moment from a tabletop adventure, titled \"{caption}\": {desc.strip()}. "
            f"Wide composition, expressive characters. "
            f"No text, letters, captions or watermarks. {KIND}{RATING.get(s['rating'], RATING['kids'])}")


def prompt_for(name: str, desc: str, s: dict) -> str:
    return (f"Art style, above all else: {s['style']}. "
            f"Character portrait of {name}: {desc.strip()}. "
            f"Head and shoulders (for an animal, its head and upper body), one character, centered, plain softly lit background. "
            f"No text, letters, captions or watermarks. {KIND}{RATING.get(s['rating'], RATING['kids'])}")


def record_cost(s: dict, res: dict, scene: bool):
    """Add this picture to the spend record; None when the model's prices aren't known."""
    u = res.get("usage") or {}
    cost = None
    if s["model"] == "gpt-image-2" and u.get("output_tokens"):      # list prices, per million
        cost = (((u.get("input_tokens_details") or {}).get("image_tokens") or 0) * 3 + (u.get("input_tokens") or 0) * 5 + u["output_tokens"] * 32) / 1e6
    try:
        import openai_voice
        openai_voice.record("scene" if scene else "portrait", cost, s["model"])
    except Exception as e:
        log(f"cost not recorded: {e}")
    return cost


def named(who: str, text: str) -> bool:
    """Is this character named in the text (full name, or first name)?"""
    first = who.split()[0]
    return bool(re.search(r"\b(" + re.escape(who.lower()) + "|" + re.escape(first.lower()) + r")\b", text))


def photo_refs(camp: str, name: str, desc: str, scene: bool) -> list:
    """[(name, file, kind)] reference pictures for this drawing, at most 4: the players' own photos ("photo"),
    and for a scene, the saved picture of each named character who has one ("portrait": uploaded or drawn)."""
    try:
        import invites
        have = invites.photos(camp)
    except Exception as e:
        log(f"photos not read: {e}")
        have = {}
    if not scene:
        return [(name, have[name.lower()], "photo")] if name.lower() in have else []
    text, out = f"{name} {desc}".lower(), []
    pdir = os.path.join(DATA, "campaigns", camp, "portraits")
    try:
        idx = json.load(open(os.path.join(pdir, "index.json"), encoding="utf-8"))
    except Exception:
        idx = {}
    for who, v in idx.items():               # a saved picture shows exactly how they look
        f = os.path.join(pdir, (v or {}).get("file", "")) if isinstance(v, dict) else ""
        if f and os.path.isfile(f) and named(who, text):
            out.append((who, f, "portrait"))
    for who, p in have.items():               # a player's photo, when their hero has no picture yet
        if named(who, text) and not any(named(n, who.lower()) or n.lower() == who for n, _, _ in out) and p not in [x[1] for x in out]:
            out.append((who.title(), p, "photo"))
    return out[:4]


def photo_prompt(refs: list) -> str:
    out = ""
    pics = [(i, n) for i, (n, _, k) in enumerate(refs, 1) if k == "portrait"]
    photos = [(i, n) for i, (n, _, k) in enumerate(refs, 1) if k == "photo"]
    if pics:
        who = "; ".join(f"reference image {i} is {n}" for i, n in pics)
        out += (f" Character references: {who}. Draw each of these characters so they are clearly the same person as in "
                "their reference image: same face, hair, build, skin tone and usual outfit. Where the description disagrees about "
                "their looks, follow the reference image; the description decides what they are doing and where. Use the "
                "illustration style above, not the reference's style, and leave out any frames, text or watermarks from it.")
    if photos:
        who = "; ".join(f"reference photo {i} is the player of {n}" for i, n in photos)
        out += (f" Reference photos of real people: {who}. Draw each of those characters with a recognisable likeness of their player's face "
                "(face shape, features, skin tone, hair), as the fantasy character described and in the same illustration style. Where the "
                "description contradicts the photo (species, age, hair, armour), follow the description. Do not copy the photo's clothes or "
                "background.")
    if photos:                                # a real person's likeness: always modest, whatever the game's rating
        out += " Show these people respectfully: fully clothed, never sexual, never gravely injured or humiliated."
    return out


def multipart(fields: dict, files: list) -> tuple:
    b = "----dnd" + os.urandom(12).hex()
    out = b"".join(f'--{b}\r\nContent-Disposition: form-data; name="{k}"\r\n\r\n{v}\r\n'.encode() for k, v in fields.items())
    for i, p in enumerate(files):
        ext = os.path.splitext(p)[1].lower().lstrip(".")
        ext, mime = {"png": ("png", "image/png"), "webp": ("webp", "image/webp")}.get(ext, ("jpg", "image/jpeg"))
        out += (f'--{b}\r\nContent-Disposition: form-data; name="image[]"; filename="p{i}.{ext}"\r\nContent-Type: {mime}\r\n\r\n').encode()
        out += open(p, "rb").read() + b"\r\n"
    return out + f"--{b}--\r\n".encode(), "multipart/form-data; boundary=" + b


SCENE_GAP = 180      # seconds between scenes the DM draws on its own (keeps the OpenAI bill sane)


def draw(camp: str, name: str, desc: str, force: bool = False, scene: bool = False, asked: bool = False) -> str:
    s = settings()
    if not s["enabled"] and not scene:      # scenes have their own setting
        return "skipped: portraits are turned off in the console"
    if not s["key"]:
        return "skipped: no OpenAI key saved in the console"
    try:
        import openai_voice
        gm = json.load(open(os.path.join(RT, "table_game.json"), encoding="utf-8"))
        cap = float(gm.get("spend_cap", 10) or 0)
        if cap and gm.get("started_at") and openai_voice.spend(gm["started_at"])["usd"] >= cap:
            return "skipped: this game's OpenAI spending limit is reached (change it in the console)"
    except Exception as e:
        log(f"spending limit not checked: {e}")
    cdir = os.path.realpath(os.path.join(DATA, "campaigns", camp))
    if not cdir.startswith(os.path.join(DATA, "campaigns") + os.sep) or not os.path.isdir(cdir):
        return f"error: no campaign called {camp}"
    out_dir = os.path.join(cdir, "scenes" if scene else "portraits")
    if scene and not asked and os.path.isdir(out_dir):
        newest = max((os.path.getmtime(os.path.join(out_dir, f)) for f in os.listdir(out_dir) if f.endswith(".png")), default=0)
        if time.time() - newest < SCENE_GAP:
            return f"skipped: a scene was drawn {int(time.time() - newest)} s ago (at most one every {SCENE_GAP // 60} min)"
    if scene and settings().get("scenes") == "off" and not asked:
        return "skipped: scene pictures are turned off in the console"
    os.makedirs(out_dir, exist_ok=True)
    out = os.path.join(out_dir, slug(name) + ".png")
    try:                                     # the owner's own illustrations are never redrawn
        if (json.load(open(os.path.join(out_dir, "index.json"), encoding="utf-8")).get(name) or {}).get("source") == "uploaded":
            return "exists: the owner uploaded this picture"
    except Exception:
        pass
    for ext in ("png", "jpg", "webp"):      # any existing picture counts
        have = os.path.join(out_dir, slug(name) + "." + ext)
        if os.path.exists(have) and not force:
            return f"exists: {have}"
    ask = {"model": s["model"], "prompt": scene_prompt(name, desc, s) if scene else prompt_for(name, desc, s),
           "quality": s["quality"], "size": "1536x1024" if scene else "1024x1024", "n": 1}
    api = os.environ.get("DND_IMAGE_API", "https://api.openai.com/v1/images")
    refs, res = photo_refs(camp, name, desc, scene), None
    if refs:
        try:
            log(f"{camp} / {name}: references " + ", ".join(f"{n} ({k})" for n, _, k in refs))
            body, ct = multipart(dict(ask, prompt=ask["prompt"] + photo_prompt(refs)), [p for _, p, _ in refs])
            with urllib.request.urlopen(urllib.request.Request(api + "/edits", data=body, method="POST", headers={
                    "Authorization": "Bearer " + s["key"], "Content-Type": ct}), timeout=240) as r:
                res = json.load(r)
        except Exception as e:                # refused or not supported: draw it the ordinary way
            why = e.read()[:300].decode("utf-8", "replace") if isinstance(e, urllib.error.HTTPError) else str(e)
            log(f"{camp} / {name}: photo not used ({why})")
            refs = []
    req = urllib.request.Request(api + "/generations", data=json.dumps(ask).encode(), method="POST",
                                 headers={"Authorization": "Bearer " + s["key"], "Content-Type": "application/json"})
    try:
        if res is None:
            with urllib.request.urlopen(req, timeout=180) as r:
                res = json.load(r)
    except urllib.error.HTTPError as e:
        try:
            why = json.load(e).get("error", {}).get("message", "")
        except Exception:
            why = ""
        msg = f"error: OpenAI said {e.code} {why}".strip()
        log(f"{camp} / {name}: {msg}")
        tell_display("/game/notice", {"text": f"Couldn't draw \"{name}\": " + friendly(f"{e.code} {why}")})
        return msg
    except Exception as e:      # network, timeout
        log(f"{camp} / {name}: error {e}")
        tell_display("/game/notice", {"text": f"Couldn't draw \"{name}\": couldn't reach OpenAI ({e})."})
        return f"error: {e}"
    cost = record_cost(s, res, scene)
    item = (res.get("data") or [{}])[0]
    if item.get("b64_json"):
        png = base64.b64decode(item["b64_json"])
    elif item.get("url"):
        png = urllib.request.urlopen(item["url"], timeout=60).read()
    else:
        log(f"{camp} / {name}: error no image in reply")
        return "error: OpenAI sent no image"
    with open(out + ".tmp", "wb") as f:
        f.write(png)
    os.replace(out + ".tmp", out)
    idx_path = os.path.join(out_dir, "index.json")
    try:
        idx = json.load(open(idx_path, encoding="utf-8"))
    except Exception:
        idx = {}
    idx[name] = {"file": os.path.basename(out), "description": desc.strip(), "model": s["model"],
                 "drawn": time.strftime("%Y-%m-%d %H:%M")}
    with open(idx_path, "w", encoding="utf-8") as f:
        json.dump(idx, f, indent=2)
    log(f"{camp} / {name}: drew {out} ({s['quality']}, {'$%.3f' % cost if cost is not None else 'cost unknown'})")
    if scene:
        tell_display("/game/show", {"campaign": os.path.basename(cdir), "name": name})
    return f"ok: {out}"


def via_table() -> int:
    """Run by the DM, who has no OpenAI key: ask the table to draw it."""
    argv = sys.argv[1:]
    plain = [a for a in argv if not a.startswith("--")]
    stdin = sys.stdin.read() if ("--batch" in argv or len(plain) < 3) and sys.stdin is not None and not sys.stdin.isatty() else ""
    try:
        token = open(os.path.join(RT, ".token"), encoding="utf-8").read().strip()
        req = urllib.request.Request("http://localhost:5001/dm/portrait", data=json.dumps({"argv": argv, "stdin": stdin}).encode(),
                                     method="POST", headers={"X-DND-Token": token, "Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=30) as r:
            j = json.loads(r.read().decode() or "{}")
    except urllib.error.HTTPError as e:
        try:
            j = json.loads(e.read().decode() or "{}")
        except Exception:
            j = {"error": str(e)}
    except Exception as e:
        j = {"error": str(e)}
    print((j.get("out") or j.get("error") or "no answer from the table").strip())
    return 0 if j.get("ok") else 1


def main() -> int:
    if os.environ.get("DND_DM_VIA_TABLE") == "1":
        return via_table()
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    flags = {a for a in sys.argv[1:] if a.startswith("--")}
    force = "--force" in flags
    if not args:
        print(__doc__)
        return 2
    camp = os.path.basename(args[0].rstrip("/"))      # a full campaign path works too
    scene = "--scene" in flags
    asked = "--asked" in flags
    if scene and len(args) < 3 and "--batch" not in flags and not any(a.startswith("--spool=") for a in sys.argv):
        print(__doc__)
        return 2
    if "--batch" in flags or (len(args) < 3 and not any(a.startswith("--spool=") for a in sys.argv)):
        jobs = []
        for line in sys.stdin.read().splitlines():
            if "|" in line:
                n, d = line.split("|", 1)
                if n.strip():
                    jobs.append((n.strip()[:80], d.strip()[:600]))
    elif len(args) >= 3:
        jobs = [(args[1][:80], args[2][:600])]
    else:
        print(__doc__)
        return 2
    if "--background" in flags:
        # hand the work to a detached copy of this script and return right away
        spool = os.path.join(RT, f"portraits-{os.getpid()}-{int(time.time())}.txt")
        with open(spool, "w", encoding="utf-8") as f:
            f.write("\n".join(f"{n} | {d}" for n, d in jobs))
        cmd = [sys.executable, os.path.abspath(__file__), camp, "--batch", "--spool=" + spool] + \
              (["--force"] if force else []) + (["--scene"] if scene else []) + (["--asked"] if asked else [])
        subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                         start_new_session=True)
        print(f"ok: drawing {len(jobs)} portrait(s) in the background: {', '.join(n for n, _ in jobs)}")
        return 0
    spool = next((a.split("=", 1)[1] for a in sys.argv[1:] if a.startswith("--spool=")), None)
    if spool:
        try:
            jobs = [(l.split("|", 1)[0].strip(), l.split("|", 1)[1].strip())
                    for l in open(spool, encoding="utf-8").read().splitlines() if "|" in l]
        finally:
            try:
                os.remove(spool)
            except OSError:
                pass
    for n, d in jobs:
        print(f"{n}: {draw(camp, n, d, force or scene, scene, asked)}", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
