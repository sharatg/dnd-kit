#!/usr/bin/env python3
"""bmap.py — DM control for the battle map on the table display (DND-MODS add-on).

  bmap.py maps                         list map files in ~/.claude/dnd/maps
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
  bmap.py door C4 open|close            open or shut a door (+ closed, / open in the map; a hero walking in opens it)
  bmap.py hide | unhide | clear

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
            m["tokens"].append(tk)
    if not rows:
        raise SystemExit("map has no grid: put the line 'grid:' and then the rows")
    w = max(len(r) for r in rows)
    m["grid"] = [r.ljust(w, ".") for r in rows]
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
        dm("place", name=args[0], cell=args[1], kind=kind, speed=a.speed, label=a.label)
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
