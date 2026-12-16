#!/usr/bin/env python3
"""bmap.py — DM control for the battle map on the table display (DND-MODS add-on).

  bmap.py maps                         list map files in ~/.claude/dnd/maps
  bmap.py build <plan file>            make a map from a layout plan (see layout.py): writes <name>.json beside
                                       it and prints the map as text to check; change the plan and build again
  bmap.py load <map> [--keep]          put a map on the TV (places the party + any enemies in the file)
  bmap.py show                         ASCII picture: terrain, tokens, movement left, distances
  bmap.py place "Thug 1" F3 [--ally|--pc] [--speed 30] [--label T1]
  bmap.py move "Thug 1" E5 [--force]   move by the rules (speed, walls, no walking through foes)
  bmap.py reach "Thug 1"               which squares it can reach this turn
  bmap.py dash "Thug 1"                double movement this turn (Dash action)
  bmap.py down|up "Thug 1"             knocked out / back up
  bmap.py remove "Thug 1"
  bmap.py undo "Isamu"                 put a token back where its turn started
  bmap.py newturn                      fresh movement for all (only needed with no initiative running)
  bmap.py wall C3-F3 n [wall|door|open|none]   a thin wall (or a door) along that side of those squares: takes no floor
  bmap.py door C4 open|close            open or shut a door (+ closed, / open in the map; a hero walking in opens it)
  bmap.py hide | unhide | clear

Fight state (heroes' HP and conditions come from push_stats.py; these are for monsters and friends):
  bmap.py hp "Thug 1" 11 [11]          set hit points (current, max): an HP bar shows over the token
  bmap.py hit "Thug 1" 7               damage: the number floats up, the token shakes; at 0 it goes down
  bmap.py heal "Thug 1" 4
  bmap.py cond "Thug 1" "Prone, Poisoned"   conditions (glow + letter badges); "" clears them
  bmap.py float "Isamu" "Nat 20!" [--tone crit|roll|dmg|heal|fumble] [--delay 2.4]

Cover, props and turns:
  bmap.py cover "Isamu" "Thug 1"       cover the target has against an attacker, from walls, props and height
  bmap.py prop barrel C4 | prop none C4   put (or clear) a prop: its cover comes with it (see DM-MAP-RULES.md)
  bmap.py endturn "Thug 1"             the token's turn is over (no more moving)

Spells and effects (everyone's screen plays them at the same moment):
  bmap.py cast "Isamu" "Fireball" --at F6           shape and colour come from the spell's rules
  bmap.py cast "Isamu" "Ray of Frost" --target "Thug 1"
  bmap.py cast "Thug 1" "Spit" --target Isamu --shape projectile+burst --type acid    (anything not in the rules)
      --on "fire"  waits until the TV's narration says that word, and lands the effect on it (send the cast
                   BEFORE the narration beat that has the word; if the word never comes it plays after 25 s)
      --delay 2.4  or: lands it 2.4 s from now

Turns come from the normal initiative tracker: push_stats.py --turn-order / --turn-current.
Each token gets its speed in feet once per turn. Squares are 5 ft; difficult terrain costs 10 ft.
"""
import argparse
import json
import os
import ssl
import sys
import urllib.error
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from runtime_paths import rt  # noqa: E402

try:
    sys.path.insert(0, os.path.join(HERE, os.pardir, "scripts"))
    from paths import campaigns_dir
    MAPS_DIR = str(campaigns_dir().parent / "maps")
except Exception:
    MAPS_DIR = os.path.expanduser("~/.claude/dnd/maps")

_sf = os.path.join(HERE, ".scheme")
SCHEME = open(_sf).read().strip() if os.path.exists(_sf) else "http"
BASE = f"{SCHEME}://localhost:5001"
CTX = None
if SCHEME == "https":
    CTX = ssl.create_default_context()
    CTX.check_hostname = False
    CTX.verify_mode = ssl.CERT_NONE


def _token():
    try:
        return open(rt(".token"), encoding="utf-8").read().strip()
    except FileNotFoundError:
        return ""


def call(path, body=None):
    h = {"Content-Type": "application/json", "X-DND-Token": _token()}
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(BASE + path, data=data, headers=h, method="POST" if body is not None else "GET")
    try:
        with urllib.request.urlopen(req, timeout=5, context=CTX) as r:
            return json.loads(r.read().decode() or "{}")
    except urllib.error.HTTPError as e:
        try:
            return json.loads(e.read().decode())
        except Exception:
            return {"ok": False, "error": f"HTTP {e.code}"}
    except Exception as e:
        return {"ok": False, "error": f"display not reachable ({e})"}


def dm(op, **kw):
    r = call("/map/dm", {"op": op, **kw})
    print(("OK  " + r.get("msg", "")) if r.get("ok") else ("NO  " + r.get("error", "failed")))
    return r


def cell(x, y):
    return chr(65 + x) + str(y + 1)


def show():
    s = call("/map/state")
    m = s.get("map")
    if not m:
        print("No map loaded.  bmap.py maps / bmap.py load <name>")
        return
    sym = {"grass": ".", "floor": "_", "wood": "=", "stone": ":", "street": ",", "sand": "s", "mud": "m",
           "water": "~", "roof": "^", "bush": "*", "rubble": "r", "deep": "D", "wall": "#", "tree": "T", "void": " ",
           "door": "+", "opendoor": "/"}
    toks = {(t["x"], t["y"]): t for t in s["tokens"]}
    print(f"{m['title']}  ({m['cols']}x{m['rows']} squares, 5 ft each)  — map {'ON the TV' if s['active'] else 'hidden'}")
    print("    " + "".join(f"{chr(65 + x):>3}" for x in range(m["cols"])))
    for y in range(m["rows"]):
        row = m["grid"][y] if y < len(m["grid"]) else ""
        line = []
        for x in range(m["cols"]):
            t = toks.get((x, y))
            if t:
                line.append(f"{t['label'][:3]:>3}")
            else:
                ch = row[x] if x < len(row) else "."
                line.append(f"{sym.get(m['legend'].get(ch, 'grass'), '.'):>3}")
        print(f"{y + 1:>3} " + "".join(line))
    print("Legend: . grass  ~ water(difficult)  ^ roof(difficult)  * bush(difficult)  = wood  : stone  # wall  T tree  + door  / open door")
    if s.get("turn"):
        print((f"Round {s['round']} — " if s.get("round") else "") + f"{s['turn']}'s turn")
    print("Tokens:")
    for t in s["tokens"]:
        mine = not s.get("turn") or s["turn"].lower() == t["name"].lower()
        left = f"{t['left']} ft left{' (dashing)' if t.get('dash') else ''}" if mine else "waiting"
        print(f"  {t['label']:>3} {t['name']:<18} {t['kind']:<5} at {t['cell']:<4} speed {t['speed']} ft, "
              f"{left}{'  DOWN' if t['down'] else ''}")
    pcs = [t for t in s["tokens"] if t["kind"] == "pc"]
    foes = [t for t in s["tokens"] if t["kind"] == "enemy" and not t["down"]]
    if pcs and foes:
        print("Distances (ft; 5 ft = adjacent / melee):")
        for p in pcs:
            ds = ", ".join(f"{f['label']} {5 * max(abs(p['x'] - f['x']), abs(p['y'] - f['y']))}" for f in foes)
            print(f"  {p['name']}: {ds}")
    for line in s.get("log", [])[-4:]:
        print("  · " + line)


def parse_text_map(text: str) -> dict:
    """A map written as plain text (the hosted DM can't save JSON through its tools):
        title: Mother Ember Ward Courtyard
        mood: night                       (optional: day, dusk, night, snow, fog)
        light: C3 H7                      (optional: torches or fires that light the painted map)
        start: F6 G6                      (where the heroes stand)
        label: G4 Well                    (one per line; no secrets)
        enemy: Ice Mephit 1 at G3, speed 30
        ally: Garrow at C5
        grid:                             (every line after this is a row of the grid)
        ################
        #::::::##::::::#
    """
    m, rows, in_grid = {"labels": [], "tokens": []}, [], False
    for raw in text.splitlines():
        line = raw.rstrip()
        if in_grid:
            if line.strip():
                rows.append(line.strip())
            continue
        key, _, val = line.partition(":")
        key, val = key.strip().lower(), val.strip()
        if key == "grid":
            in_grid = True
        elif key == "title":
            m["title"] = val
        elif key in ("start", "party_start"):
            m["party_start"] = val.replace(",", " ").split()
        elif key == "mood" and val:
            m["mood"] = val.split()[0].lower()
        elif key in ("light", "lights") and val:
            m["lights"] = m.get("lights", []) + val.replace(",", " ").split()
        elif key == "label" and val:
            c, _, t = val.partition(" ")
            m["labels"].append({"cell": c.strip(), "text": t.strip()})
        elif key in ("prop", "props") and val:             # prop: barrel C4 E5   (several squares, one kind)
            w = val.replace(",", " ").split()
            m.setdefault("props", []).extend(f"{w[0].lower()}@{c}" for c in w[1:])
        elif key in ("wall", "walls") and val:             # wall: C3-F3 n, F3-F6 e   (thin walls on the sides of squares)
            for part in val.split(","):
                if part.strip():
                    m.setdefault("walls", []).append(part.strip())
        elif key == "door" and val and len(val.split()) >= 2:   # door: D3 n   (a door on that side; "open" to leave it open)
            w = val.split()
            m.setdefault("walls", []).append(f"{w[0]} {w[1]} {'open' if 'open' in w[2:] else 'door'}")
        elif key == "height" and val:                       # height: 10 C3 D3 E3   (feet above the ground)
            w = val.replace(",", " ").split()
            if w and w[0].isdigit():
                m.setdefault("_heights", []).extend((int(w[0]), c) for c in w[1:])
        elif key in ("enemy", "ally") and " at " in val:
            name, _, rest = val.rpartition(" at ")
            parts = [x.strip() for x in rest.split(",")]
            tk = {"name": name.strip(), "cell": parts[0].split()[0], "kind": key}
            for x in parts[1:]:
                w = x.split()
                if len(w) == 2 and w[0].lower() == "speed" and w[1].isdigit():
                    tk["speed"] = int(w[1])
                elif len(w) == 2 and w[0].lower() == "label":
                    tk["label"] = w[1]
                elif len(w) == 2 and w[0].lower() == "hp":
                    cur, _, mx = w[1].partition("/")
                    if cur.isdigit():
                        tk["hp"] = [int(cur), int(mx) if mx.isdigit() else int(cur)]
            m["tokens"].append(tk)
    if not rows:
        raise SystemExit("map has no grid: put the line 'grid:' and then the rows")
    w = max(len(r) for r in rows)
    m["grid"] = [r.ljust(w, ".") for r in rows]
    if m.get("_heights"):                                    # rows of digits, one per 5 ft, as the map file takes them
        hs = [["0"] * w for _ in rows]
        for ft, c in m.pop("_heights"):
            x, y = ord(c[0].upper()) - 65, int(c[1:]) - 1 if c[1:].isdigit() else -1
            if 0 <= y < len(rows) and 0 <= x < w:
                hs[y][x] = str(max(0, min(9, ft // 5)))
        m["heights"] = ["".join(r) for r in hs]
    return m


def read_map(p: str) -> dict:
    text = open(p, encoding="utf-8").read()
    return json.loads(text) if text.lstrip().startswith("{") else parse_text_map(text)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("cmd")
    ap.add_argument("args", nargs="*")
    ap.add_argument("--force", action="store_true")
    ap.add_argument("--keep", action="store_true", help="load: keep current tokens")
    ap.add_argument("--ally", action="store_true")
    ap.add_argument("--pc", action="store_true")
    ap.add_argument("--speed", type=int)
    ap.add_argument("--label")
    ap.add_argument("--hp", help="place: hit points, e.g. 11 or 11/11")
    ap.add_argument("--at", help="cast: the square the effect lands on")
    ap.add_argument("--target", help="cast: the token it hits")
    ap.add_argument("--shape", help="cast: projectile, beam, burst, cone, line, aura, touch (a+b = a then b)")
    ap.add_argument("--type", help="cast: damage type (fire, cold, radiant, necrotic, lightning, acid, ...)")
    ap.add_argument("--tone", default="roll", help="float: roll, crit, fumble, dmg, heal")
    ap.add_argument("--delay", type=float, default=0.0, help="cast/float: seconds from now")
    ap.add_argument("--on", default="", help="cast/float: wait until the narration says this word or phrase")
    a = ap.parse_args()
    c, args = a.cmd, a.args

    if c == "maps":
        os.makedirs(MAPS_DIR, exist_ok=True)
        for f in sorted(os.listdir(MAPS_DIR)):
            if f.endswith((".json", ".map")):
                try:
                    t = read_map(os.path.join(MAPS_DIR, f)).get("title", "")
                except (Exception, SystemExit):
                    t = "(unreadable)"
                print(f"  {f:<28} {t}")
        print(f"(folder: {MAPS_DIR})")
    elif c == "build":
        import layout
        p = args[0] if os.path.exists(args[0]) else os.path.join(MAPS_DIR, args[0])
        if not os.path.isfile(p):
            p = next((p + e for e in (".plan", ".txt") if os.path.isfile(p + e)), p)
        mdef, picture = layout.build(open(p, encoding="utf-8").read())
        out = os.path.splitext(p)[0] + ".json"
        mdef["name"] = os.path.splitext(os.path.basename(p))[0]
        with open(out, "w", encoding="utf-8") as f:
            json.dump(mdef, f, ensure_ascii=False, indent=1)
        print(picture)
        print(f"Saved {out}. If something is off, add a line to the plan (set: C4 #, clear: D5, or move the feature) "
              f"and build again; then: bmap.py load {mdef['name']}")
    elif c == "load":
        name = args[0]
        p = name if os.path.exists(name) else next((os.path.join(MAPS_DIR, name + e) for e in ("", ".map", ".json")
                                                    if os.path.isfile(os.path.join(MAPS_DIR, name + e))), name)
        mdef = read_map(p)
        mdef.setdefault("name", os.path.splitext(os.path.basename(p))[0])
        dm("load", map=mdef, keep_tokens=a.keep)
        show()
    elif c == "show":
        show()
    elif c == "place":
        kind = "ally" if a.ally else "pc" if a.pc else "enemy"
        r = dm("place", name=args[0], cell=args[1], kind=kind, speed=a.speed, label=a.label)
        if a.hp and r.get("ok"):
            cur, _, mx = a.hp.partition("/")
            dm("hp", name=args[0], cur=int(cur), max=int(mx or cur))
    elif c == "hp":
        if len(args) < 2:
            sys.exit('usage: bmap.py hp "Thug 1" 11 [11]')
        dm("hp", name=args[0], cur=int(args[1]), max=int(args[2] if len(args) > 2 else args[1]))
    elif c in ("hit", "heal"):
        if len(args) < 2:
            sys.exit(f'usage: bmap.py {c} "Thug 1" 7')
        dm(c, name=args[0], amount=int(args[1]))
    elif c == "cond":
        dm("cond", name=args[0], conds=args[1] if len(args) > 1 else "")
    elif c == "float":
        dm("float", name=args[0], text=args[1] if len(args) > 1 else "", tone=a.tone, delay=a.delay, on=a.on)
    elif c == "cover":
        dm("cover", name=args[0], target=args[1])
    elif c == "prop":
        if len(args) < 2:
            sys.exit("usage: bmap.py prop barrel C4   (or: prop none C4)")
        dm("prop", kind=args[0], cell=args[1])
    elif c == "endturn":
        dm("endturn", name=args[0])
    elif c == "cast":
        if len(args) < 2:
            sys.exit('usage: bmap.py cast "Caster" "Spell name" [--at F6 | --target "Thug 1"]')
        dm("cast", name=args[0], spell=args[1], cell=a.at or "", target=a.target or "", shape=a.shape or "",
           type=a.type or "", delay=a.delay, on=a.on)
    elif c == "move":
        dm("move", name=args[0], cell=args[1], force=a.force)
    elif c == "reach":
        r = call("/map/dm", {"op": "reach", "name": args[0]})
        print(f"{args[0]}: {r.get('left')} ft left → " + " ".join(r.get("cells", [])) if r.get("ok") else "NO  " + r.get("error", ""))
    elif c in ("dash", "down", "up", "remove", "undo"):
        dm(c, name=args[0])
    elif c == "speed":
        dm("speed", name=args[0], speed=int(args[1]))
    elif c in ("hide", "clear", "newturn"):
        dm(c)
    elif c == "wall":
        if len(args) < 2 or args[1].lower()[:1] not in "nesw" or (len(args) > 2 and args[2] not in ("wall", "door", "open", "none")):
            sys.exit("usage: bmap.py wall C3-F3 n [wall|door|open|none]   (the side of those squares: n e s w)")
        dm("wall", cell=args[0], side=args[1].lower()[:1], kind=args[2] if len(args) > 2 else "wall")
    elif c == "door":
        if len(args) < 2 or args[1] not in ("open", "close"):
            sys.exit("usage: bmap.py door C4 open|close")
        dm("door", cell=args[0], open=args[1] == "open")
    elif c == "unhide":
        dm("show")
    else:
        ap.print_help()
        sys.exit(2)


if __name__ == "__main__":
    main()
