"""battlemap.py — grid battle map for the DnD display (DND-MODS add-on).

Installed next to dnd-display-app.py by dnd-kit/patch_display.py and wired in
with one call:  battlemap.register(app, token_ok=..., get_stats=..., ...)

Rules enforced on the SERVER (so a tablet cannot cheat):
  * 1 square = 5 ft; diagonals cost 5 ft (PHB default); difficult terrain
    (water, roof tiles, bushes...) costs 10 ft per square.
  * walls / trees / anything "blocked" cannot be entered; no squeezing
    diagonally between two blocked squares.
  * you may pass through a friend's square but not an enemy's, and you can
    never END your move on an occupied square.
  * players move only their own hero (when the tablet is bound with ?char=)
    and only on that hero's turn when an initiative order is running;
    each turn gives `speed` feet (x2 after the DM grants a Dash).
  * each turn also has one action, one bonus action and one reaction; a
    player chooses them on their screen (Dash doubles movement) and ends the
    turn with End turn, which drops movement to zero until the next turn.
  * Undo takes back the last step of the turn (a move or a choice) until the
    turn is ended.
  * cover is worked out from the map (walls, trees, props, other creatures,
    heights) when an attack is chosen, and handed to the DM as fact.
  * the DM (bmap.py with the LAN token) moves enemies — the same rules apply
    unless the DM passes force.
"""

from __future__ import annotations

import heapq
import json
import math
import os
import queue
import re
import threading
import time
from typing import Callable, Optional

from flask import Response, jsonify, render_template, request, send_from_directory

# ── terrain ──────────────────────────────────────────────────────────────────
# cost: feet per square to ENTER (None = cannot enter)
# cover: what the square gives a creature behind it — "half", "three_quarters" or "total"
# height: how tall what stands on it is, in feet (None = reaches the sky: walls)
TERRAIN = {
    "grass":  {"cost": 5,    "color": "#4f7a3a"},
    "floor":  {"cost": 5,    "color": "#8a7356"},
    "wood":   {"cost": 5,    "color": "#9b6b3d"},
    "stone":  {"cost": 5,    "color": "#8d8b85"},
    "street": {"cost": 5,    "color": "#7a6f5f"},
    "sand":   {"cost": 5,    "color": "#c9b27c"},
    "mud":    {"cost": 10,   "color": "#5e4a2e"},
    "water":  {"cost": 10,   "color": "#2f6f9f"},
    "roof":   {"cost": 10,   "color": "#7a3b2e"},
    "bush":   {"cost": 10,   "color": "#2f5a2a"},
    "rubble": {"cost": 10,   "color": "#6b6258"},
    "deep":   {"cost": None, "color": "#1d4466"},
    "wall":   {"cost": None, "color": "#2b2520", "cover": "total", "height": None},
    "tree":   {"cost": None, "color": "#1f3d1a", "cover": "three_quarters", "height": 30},
    "void":   {"cost": None, "color": "#000000", "cover": "total", "height": None},
    "door":   {"cost": 5,    "color": "#6b4423", "cover": "total", "height": None},   # closed: blocks sight; walking in opens it
    "opendoor": {"cost": 5,  "color": "#8a7356"},
    "lowwall": {"cost": 10,  "color": "#5d5850", "cover": "half", "height": 3},     # a waist-high wall you can climb over
}

# Props stand on a square and bring their rules with them, so a map (or the DM) only names them.
# Later the prop kit's 3D models use the same names.
PROPS = {
    "barrel":  {"cover": "half",           "cost": 10,   "height": 4},
    "crate":   {"cover": "half",           "cost": 10,   "height": 4},
    "table":   {"cover": "half",           "cost": 10,   "height": 3},
    "fence":   {"cover": "half",           "cost": 10,   "height": 4},
    "lowwall": {"cover": "half",           "cost": 10,   "height": 3},
    "sacks":   {"cover": "half",           "cost": 10,   "height": 3},
    "cart":    {"cover": "three_quarters", "cost": None, "height": 5},
    "rock":    {"cover": "three_quarters", "cost": None, "height": 5},
    "statue":  {"cover": "three_quarters", "cost": None, "height": 8},
    "pillar":  {"cover": "three_quarters", "cost": None, "height": 15},
    "bookcase": {"cover": "total",         "cost": None, "height": 7},
    "chest":   {"cover": "half",           "cost": 10,   "height": 3},
    "pedestal": {"cover": "half",          "cost": None, "height": 4},
    "log":     {"cover": "half",           "cost": 10,   "height": 2},
    "chair":   {"cover": None,             "cost": 10,   "height": 3},
    "vase":    {"cover": None,             "cost": 10,   "height": 2},
    "stump":   {"cover": None,             "cost": 10,   "height": 2},
    "campfire": {"cover": None,            "cost": 10,   "height": 1},
    "brazier": {"cover": None,             "cost": None, "height": 4},
}
COVER_LEVELS = (None, "half", "three_quarters", "total")
COVER_AC = {"half": 2, "three_quarters": 5}
COVER_WORDS = {"half": "half cover", "three_quarters": "three-quarters cover", "total": "total cover"}
CREATURE_HEIGHT = 6                                   # a creature in the way gives half cover (PHB) up to this high
ACTION_SLOTS = ("action", "bonus", "reaction")

# ── spell effects ────────────────────────────────────────────────────────────
# A small set of reusable effects: a spell is tagged by shape and damage type, from its rules text,
# so most spells need no choice at all; the DM picks only for odd ones (bmap.py cast --shape/--type).
FX_SHAPES = ("projectile", "beam", "burst", "cone", "line", "aura", "touch", "glow")
FX_TYPES = ("acid", "bludgeoning", "cold", "fire", "force", "lightning", "necrotic", "piercing", "poison",
            "psychic", "radiant", "slashing", "thunder", "healing", "arcane")
_SRD: dict = {}


def srd_spell(name: str) -> Optional[dict]:
    if not _SRD:
        here = os.path.dirname(os.path.abspath(__file__))
        for p in (os.path.join(here, "..", "data", "dnd5e_srd.json"),
                  os.path.join(here, "..", "dm-plugin", "skills", "dnd", "data", "dnd5e_srd.json")):
            try:
                with open(p, encoding="utf-8") as f:
                    for x in json.load(f).get("spells", []):
                        _SRD[re.sub(r"[^a-z]", "", x["name"].lower())] = x
                break
            except (OSError, ValueError, KeyError):
                continue
    return _SRD.get(re.sub(r"[^a-z]", "", (name or "").lower()))


def spell_fx(sp: dict) -> dict:
    """{"shape", "then", "type", "size"} for a spell, read from its SRD text (size in squares)."""
    d = (sp.get("description") or "").lower()
    rng = (sp.get("range") or "").lower()
    kinds = re.findall(r"\b(" + "|".join(FX_TYPES[:-2]) + r") damage", d)
    kinds = [k for k in kinds if k not in ("bludgeoning", "piercing", "slashing")] or kinds   # the magic one shows
    typ = kinds[0] if kinds else ("healing" if re.search(r"regains? (a number of )?hit points|regain hit points", d) else "arcane")
    size = 0
    a = re.search(r"(\d+)-foot[- ](radius|cone|line|cube|square|sphere|emanation)", d + " " + rng)
    if a:
        size = max(1, int(a.group(1)) // 5)
    else:
        a = re.search(r"line (\d+) feet long|(\d+) feet long and \d+ feet wide", d)
        if a:
            size = max(1, int(a.group(1) or a.group(2)) // 5)
    shape, then = "glow", None
    if re.search(r"\d+-foot cone|in a cone", d + " " + rng):
        shape = "cone"
    elif re.search(r"\d+-foot line|line \d+ feet|a line ", d + " " + rng):
        shape = "line"
    elif rng.startswith("self") and re.search(r"radius|sphere|cube|aura|around you|emanat", d + " " + rng):
        shape = "aura"
    elif re.search(r"radius|sphere|cube|cylinder", d) and not rng.startswith("self"):
        shape, then = ("projectile", "burst") if re.search(r"streak|bead|flashes|hurl|ball", d) else ("burst", None)
    elif "ray" in d.split("spell attack")[0][-200:] or re.search(r"\bbeam\b|\bray\b", d):
        shape = "beam"
    elif rng.startswith("touch"):
        shape = "touch"
    elif "spell attack" in d or re.search(r"\bdart|\bbolt|\bmote|\bhurl", d):
        shape = "projectile"
    elif rng.startswith("touch"):
        shape = "touch"
    return {"shape": shape, "then": then, "type": typ, "size": size or (4 if shape in ("burst", "aura") else 3)}
MOODS = ("day", "dusk", "night", "snow", "fog")
DEFAULT_LEGEND = {
    ".": "grass", "_": "floor", "=": "wood", ":": "stone", ",": "street",
    "s": "sand", "m": "mud", "~": "water", "^": "roof", "*": "bush",
    "r": "rubble", "D": "deep", "#": "wall", "T": "tree", " ": "void",
    "+": "door", "/": "opendoor", "w": "lowwall",
}
COLS = "ABCDEFGHIJKLMNOPQRSTUVWXYZ"


def cell_name(x: int, y: int) -> str:
    col = COLS[x] if x < 26 else COLS[x // 26 - 1] + COLS[x % 26]
    return f"{col}{y + 1}"


def parse_cell(s: str) -> Optional[tuple[int, int]]:
    m = re.fullmatch(r"\s*([A-Za-z]{1,2})\s*(\d{1,3})\s*", s or "")
    if not m:
        return None
    letters, num = m.group(1).upper(), int(m.group(2))
    x = COLS.index(letters) if len(letters) == 1 else (COLS.index(letters[0]) + 1) * 26 + COLS.index(letters[1])
    return x, num - 1


# 5e conditions that make speed 0 (the first word of a condition counts: "Restrained (web)" is Restrained)
SPEED_ZERO = {"grappled", "restrained", "paralyzed", "paralysed", "petrified", "stunned", "unconscious"}


class Battlemap:
    def __init__(self, state_file: str, maps_dir: str,
                 get_turn: Callable[[], tuple[Optional[str], Optional[int]]]):
        self.state_file = state_file
        self.maps_dir = maps_dir
        self.get_turn = get_turn
        self.get_push = lambda: None          # changes on every turn push, even one naming the same creature again
        self.lock = threading.RLock()
        self.clients: list[queue.Queue] = []
        self.clients_lock = threading.Lock()
        self.on_pc_moved: Optional[Callable[[str], None]] = None
        self.get_players: Callable[[], list] = lambda: []
        self.get_order: Callable[[], list] = lambda: []
        self.s = self._blank()
        self._load()

    # ── persistence ──────────────────────────────────────────────────────────
    @staticmethod
    def _blank() -> dict:
        return {"active": False, "map": None, "tokens": [], "turns": {},
                "free_epoch": 0, "rev": 0, "log": []}

    def _load(self) -> None:
        try:
            with open(self.state_file, encoding="utf-8") as f:
                data = json.load(f)
            if isinstance(data, dict) and "tokens" in data:
                self.s = self._blank() | data
        except Exception:
            pass

    def _save(self) -> None:
        try:
            tmp = self.state_file + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(self.s, f)
            os.replace(tmp, self.state_file)
        except Exception:
            pass

    # ── helpers ──────────────────────────────────────────────────────────────
    def token(self, ref: str) -> Optional[dict]:
        ref = (ref or "").strip().lower()
        for t in self.s["tokens"]:
            if t["id"].lower() == ref or t["name"].lower() == ref:
                return t
        # unique prefix match ("thug" → "Thug 1" if it is the only thug)
        cands = [t for t in self.s["tokens"] if t["name"].lower().startswith(ref)] if ref else []
        if not cands and ref:                # "stalker" → "The Stalker"
            cands = [t for t in self.s["tokens"] if ref in t["name"].lower()]
        return cands[0] if len(cands) == 1 else None

    def terrain_at(self, x: int, y: int) -> str:
        m = self.s["map"]
        if not m or not (0 <= x < m["cols"] and 0 <= y < m["rows"]):
            return "void"
        row = m["grid"][y] if y < len(m["grid"]) else ""
        ch = row[x] if x < len(row) else "."
        return m["legend"].get(ch, "grass")

    def set_door(self, x: int, y: int, open_: bool) -> bool:
        """Open or close the door on a square. False if there is no door there."""
        m = self.s["map"]
        if self.terrain_at(x, y) not in ("door", "opendoor"):
            return False
        want = "opendoor" if open_ else "door"
        ch = next((k for k, v in m["legend"].items() if v == want), None)
        if ch is None:
            ch = "/" if open_ else "+"
            m["legend"][ch] = want
        while len(m["grid"]) <= y:
            m["grid"].append("")
        row = m["grid"][y].ljust(x + 1, ".")
        m["grid"][y] = row[:x] + ch + row[x + 1:]
        return True

    # ── thin walls: on the lines between squares ─────────────────────────────
    # map["edges"] = {"v": rows strings of cols+1 marks, "h": rows+1 strings of cols marks}. v[y][x] is the line on
    # the west side of square (x, y); h[y][x] the line on its north side. Marks: "." nothing, "#" wall, "+" a closed
    # door, "/" an open door. A wall here takes no floor space: both squares beside it can be stood on.
    SIDES = {"n": (0, -1), "e": (1, 0), "s": (0, 1), "w": (-1, 0)}

    def edge(self, x: int, y: int, side: str) -> str:
        e = (self.s["map"] or {}).get("edges")
        if not e:
            return "."
        rows, (r, c) = (e["h"], (y + (side == "s"), x)) if side in "ns" else (e["v"], (y, x + (side == "e")))
        return rows[r][c] if 0 <= r < len(rows) and 0 <= c < len(rows[r]) else "."

    def set_edge(self, x: int, y: int, side: str, mark: str) -> bool:
        m = self.s["map"]
        if not m or side not in self.SIDES or not (0 <= x < m["cols"] and 0 <= y < m["rows"]):
            return False
        e = m.get("edges") or _edges({}, m["cols"], m["rows"], force=True)
        m["edges"] = e
        rows, (r, c) = (e["h"], (y + (side == "s"), x)) if side in "ns" else (e["v"], (y, x + (side == "e")))
        rows[r] = rows[r][:c] + mark + rows[r][c + 1:]
        return True

    def _step_sides(self, x: int, y: int, nx: int, ny: int) -> list:
        """The lines a step crosses or brushes: one for a straight step, the four round the corner for a diagonal."""
        dx, dy = nx - x, ny - y
        sx, sy = ("e" if dx > 0 else "w"), ("s" if dy > 0 else "n")
        if dx and dy:
            return [(x, y, sx), (x, y, sy), (nx, ny, "w" if dx > 0 else "e"), (nx, ny, "n" if dy > 0 else "s")]
        return [(x, y, sx if dx else sy)]

    def step_blocked(self, x: int, y: int, nx: int, ny: int) -> bool:
        """A wall on the line stops a step. A closed door does not (walking through opens it), except on a
        diagonal: nobody slips round a door post or the end of a wall."""
        if not (self.s["map"] or {}).get("edges"):
            return False
        sides = self._step_sides(x, y, nx, ny)
        stop = "#+" if len(sides) > 1 else "#"
        return any(self.edge(a, b, sd) in stop for a, b, sd in sides)

    def ray_blocked(self, ax: float, ay: float, bx: float, by: float) -> bool:
        """Does the straight line between two points cross a wall or a closed door on a grid line?"""
        e = (self.s["map"] or {}).get("edges")
        if not e:
            return False
        v, h = e["v"], e["h"]
        if bx != ax:
            for k in range(int(math.floor(min(ax, bx))) + 1, int(math.ceil(max(ax, bx)))):
                r = int(math.floor(ay + (k - ax) / (bx - ax) * (by - ay)))
                if 0 <= r < len(v) and 0 <= k < len(v[r]) and v[r][k] in "#+":
                    return True
        if by != ay:
            for k in range(int(math.floor(min(ay, by))) + 1, int(math.ceil(max(ay, by)))):
                c = int(math.floor(ax + (k - ay) / (by - ay) * (bx - ax)))
                if 0 <= k < len(h) and 0 <= c < len(h[k]) and h[k][c] in "#+":
                    return True
        return False

    def prop_at(self, x: int, y: int) -> Optional[dict]:
        m = self.s["map"]
        if not m:
            return None
        for p in m.get("props") or []:
            if p["x"] == x and p["y"] == y:
                return p
        return None

    def ground(self, x: int, y: int) -> int:
        """Height of the ground on a square, in feet (map "heights": one digit per square, 5 ft a step)."""
        m = self.s["map"]
        hs = (m or {}).get("heights") or []
        if not (0 <= y < len(hs)) or not (0 <= x < len(hs[y])):
            return 0
        ch = hs[y][x]
        return int(ch) * 5 if ch.isdigit() else 0

    def enter_cost(self, x: int, y: int) -> Optional[int]:
        c = TERRAIN.get(self.terrain_at(x, y), TERRAIN["grass"])["cost"]
        p = self.prop_at(x, y)
        if c is not None and p:
            pc = PROPS.get(p["kind"], {}).get("cost", 5)
            c = None if pc is None else max(c, pc)
        return c

    def turn_key(self) -> tuple[str, Optional[str], Optional[int]]:
        cur, rnd = self.get_turn()
        if cur:
            # Count every change of "whose turn" ourselves — push_stats --turn-current
            # often omits the round, so (round, name) alone can repeat.
            mark = f"{rnd}|{cur.lower()}"
            push = self.get_push()
            again = (push is not None and push != self.s.get("last_push") and self.s.get("last_turn") == mark
                     and self._turn_moved_on(cur))
            if self.s.get("last_turn") != mark or again:
                self.s["last_turn"] = mark
                self.s["turn_seq"] = int(self.s.get("turn_seq", 0)) + 1
                self.s["last_push"] = push
                self._save()
            elif push is not None and push != self.s.get("last_push"):
                self.s["last_push"] = push
                self._save()
            return f"t{self.s['turn_seq']}|{cur.lower()}", cur, rnd
        return f"free{self.s.get('free_epoch', 0)}", None, None

    def _turn_moved_on(self, cur: str) -> bool:
        """The DM named the same creature again: is this a new turn? Yes if its turn was over, or if anyone
        else has moved or acted since it began (the DM ran other turns without moving the pointer).
        A repeat in the middle of its own turn changes nothing. Reactions don't count: they happen on others' turns."""
        key = f"t{self.s.get('turn_seq', 0)}|{cur.lower()}"
        mine = {t["id"] for t in self.s["tokens"] if t["name"].lower() == cur.lower()}
        for tid, rec in self.s["turns"].items():
            if rec.get("key") != key:
                continue
            if tid in mine:
                if rec.get("ended"):
                    return True
            elif rec.get("spent") or rec.get("action") or rec.get("bonus") or rec.get("steps"):
                return True
        return False

    def turn_rec(self, t: dict) -> dict:
        """Movement record for this token's current turn (resets when the turn changes)."""
        key, _, _ = self.turn_key()
        rec = self.s["turns"].get(t["id"])
        if not rec or rec.get("key") != key:
            rec = {"key": key, "start": [t["x"], t["y"]], "spent": 0, "dash": False,
                   "action": None, "bonus": None, "reaction": None, "ended": False, "steps": []}
            self.s["turns"][t["id"]] = rec
        for k, v in (("steps", []), ("action", None), ("bonus", None), ("reaction", None), ("ended", False)):
            rec.setdefault(k, v)                    # records saved before turn budgets existed
        return rec

    def held(self, t: dict) -> str:
        """A condition that makes this creature's speed 0 (5e), or "". Heroes and friends: their sheet's
        conditions; monsters: the ones the DM set with bmap.py cond."""
        names = list(t.get("conds") or [])
        try:
            for p in self.get_players() or []:
                if isinstance(p, dict) and str(p.get("name", "")).lower() == t["name"].lower():
                    names += [c if isinstance(c, str) else str((c or {}).get("name", "")) for c in p.get("conditions") or []]
        except Exception:
            pass
        for c in names:
            w = str(c).strip().split(" ")[0].split("(")[0].strip(" :,.").lower()
            if w in SPEED_ZERO:
                return w.capitalize()
        return ""

    def budget(self, t: dict) -> int:
        rec = self.turn_rec(t)
        if rec.get("ended"):
            return 0                                # End turn: no more moving until the next turn
        if self.held(t):
            return 0                                # Restrained, Grappled, Paralyzed...: speed 0
        speed = int(t.get("speed", 30))
        return max(0, speed * (2 if rec.get("dash") else 1) - int(rec.get("spent", 0)))

    def turn_view(self, t: dict) -> dict:
        """What a screen shows of this token's turn: movement, the three choices, and whether it is over."""
        rec = self.turn_rec(t)
        speed = int(t.get("speed", 30))
        return {"speed": speed * (2 if rec.get("dash") else 1), "left": self.budget(t), "held": self.held(t),
                "action": rec.get("action"), "bonus": rec.get("bonus"), "reaction": rec.get("reaction"),
                "ended": bool(rec.get("ended")), "steps": len(rec.get("steps") or []),
                "disengaged": bool(rec.get("disengaged")),
                "targets": [{"id": st["target"], "cover": (st.get("cover") or {}).get("cover")}
                            for st in rec.get("steps") or [] if st.get("target")]}

    def side(self, t: dict) -> str:
        return "enemy" if t["kind"] == "enemy" else "party"

    def unseen_ids(self) -> set:
        """Foes the party can't see (with line of sight on). Call with the lock."""
        if not self.s.get("map") or not self.vision_on():
            return set()
        v = self.vision()
        return {o["id"] for o in self.s["tokens"] if o.get("kind") == "enemy" and (o["x"], o["y"]) not in v["vis"]} if v else set()

    def threats(self, t: dict, ignore: frozenset = frozenset()) -> list:
        """Foes standing up who could take an opportunity attack at this token (each threatens 5 ft, or its reach)."""
        return [o for o in self.s["tokens"] if o["id"] != t["id"] and not o.get("hidden") and not o.get("down")
                and o["id"] not in ignore and self.side(o) != self.side(t)]

    @staticmethod
    def _in_reach(o: dict, x: int, y: int) -> bool:
        r = max(1, int(o.get("reach", 5)) // 5)
        return max(abs(o["x"] - x), abs(o["y"] - y)) <= r

    def provokers(self, t: dict, path: list, ignore: frozenset = frozenset()) -> list:
        """Names of foes this path leaves the reach of: each may take an opportunity attack (unless Disengaged)."""
        out = []
        for o in self.threats(t, ignore):
            for (ax, ay), (bx, by) in zip(path, path[1:]):
                if self._in_reach(o, ax, ay) and not self._in_reach(o, bx, by):
                    out.append(o["name"])
                    break
        return out

    def reach(self, t: dict, limit: int, ignore: frozenset = frozenset(), paths: Optional[dict] = None) -> dict[tuple[int, int], int]:
        """Dijkstra: every square this token can end on within `limit` feet → cost.
        Among equally short ways it takes the one that leaves foes' reach least (fewest opportunity attacks).
        `ignore`: tokens to treat as absent (what a player's screen shows must not outline unseen foes).
        `paths`: if given, filled with square → the squares walked to get there."""
        m = self.s["map"]
        if not m:
            return {}
        occupied = {(o["x"], o["y"]): o for o in self.s["tokens"]
                    if o["id"] != t["id"] and not o.get("hidden") and o["id"] not in ignore}
        foes = self.threats(t, ignore)
        start = (t["x"], t["y"])
        best = {start: (0, 0)}
        prev: dict = {}
        pq = [(0, 0, start)]
        while pq:
            d, pv, (x, y) = heapq.heappop(pq)
            if (d, pv) > best.get((x, y), (1 << 30, 0)):
                continue
            if (x, y) != start and self.terrain_at(x, y) == "door":
                continue      # a closed door: you can step into it (and open it) but not through it in one go
            for dx in (-1, 0, 1):
                for dy in (-1, 0, 1):
                    if not dx and not dy:
                        continue
                    nx, ny = x + dx, y + dy
                    c = self.enter_cost(nx, ny)
                    if c is None or self.step_blocked(x, y, nx, ny):
                        continue
                    if dx and dy and self.enter_cost(x + dx, y) is None and self.enter_cost(x, y + dy) is None:
                        continue      # no squeezing between two walls
                    o = occupied.get((nx, ny))
                    if o and not o.get("down") and self.side(o) != self.side(t):
                        continue      # can't walk through an enemy
                    nd = d + c
                    npv = pv + sum(1 for f in foes if self._in_reach(f, x, y) and not self._in_reach(f, nx, ny))
                    if nd <= limit and (nd, npv) < best.get((nx, ny), (1 << 30, 0)):
                        best[(nx, ny)] = (nd, npv)
                        prev[(nx, ny)] = (x, y)
                        heapq.heappush(pq, (nd, npv, (nx, ny)))
        out = {p: c[0] for p, c in best.items() if p == start or p not in occupied}   # can't END on an occupied square
        if paths is not None:
            for p in out:
                walk, q = [p], p
                while q in prev:
                    q = prev[q]
                    walk.append(q)
                paths[p] = walk[::-1]
        return out

    # ── cover ────────────────────────────────────────────────────────────────
    def _obstacle(self, x: int, y: int, skip: set) -> tuple[int, Optional[int]]:
        """(cover level 0-3, top of it in feet; None = no top) of whatever is on a square."""
        best, top = 0, 0
        tr = TERRAIN.get(self.terrain_at(x, y), {})
        g = self.ground(x, y)
        if tr.get("cover"):
            best, top = COVER_LEVELS.index(tr["cover"]), (None if tr.get("height") is None else g + tr["height"])
        p = self.prop_at(x, y)
        if p and PROPS.get(p["kind"], {}).get("cover"):
            lv = COVER_LEVELS.index(PROPS[p["kind"]]["cover"])
            if lv > best:
                best, top = lv, g + PROPS[p["kind"]]["height"]
        if not best:
            for o in self.s["tokens"]:
                if o["x"] == x and o["y"] == y and o["id"] not in skip and not o.get("hidden") and not o.get("down"):
                    best, top = 1, g + CREATURE_HEIGHT
        return best, top

    def cover(self, a: dict, b: dict) -> dict:
        """Cover the target `b` has against an attack from `a`, as the DMG's grid rule: from the attacker's best
        corner, draw lines to the target square's four corners; walls blocking 1-2 lines give half cover, 3 give
        three-quarters, all 4 total. Anything lower (a barrel, a creature) gives its own cover, unless the line
        passes over it (heights: a hero on a balcony shoots over the barrel)."""
        skip = {a["id"], b["id"]}
        za, zb = self.ground(a["x"], a["y"]), self.ground(b["x"], b["y"])
        eye, aim = za + 5, zb + 3
        e = 0.08
        corners = lambda x, y: [(x + e, y + e), (x + 1 - e, y + e), (x + e, y + 1 - e), (x + 1 - e, y + 1 - e)]
        cache: dict = {}
        best_lv, best_why = 4, ""
        for ax, ay in corners(a["x"], a["y"]):
            walls, objs, why = 0, [], set()
            for bx, by in corners(b["x"], b["y"]):
                n = int(max(abs(bx - ax), abs(by - ay)) * 6) + 2
                wall_hit, obj = self.ray_blocked(ax, ay, bx, by), 0
                if wall_hit:
                    why.add("wall")
                for i in range(0 if wall_hit else 1, 0 if wall_hit else n):
                    f = i / n
                    cx, cy = int(ax + (bx - ax) * f), int(ay + (by - ay) * f)
                    if (cx, cy) in ((a["x"], a["y"]), (b["x"], b["y"])):
                        continue
                    if (cx, cy) not in cache:
                        cache[(cx, cy)] = self._obstacle(cx, cy, skip)
                    lv, top = cache[(cx, cy)]
                    h = eye * (1 - f) + aim * f
                    if self.ground(cx, cy) > h:                     # the ground itself rises in the way: a cliff edge
                        lv, top = 3, None
                    if not lv or (top is not None and top <= h):
                        continue
                    if lv == 3:
                        wall_hit = True
                        why.add("wall")
                        break
                    if lv > obj:
                        obj = lv
                    why.add(self._what(cx, cy, skip))
                walls += wall_hit
                objs.append(0 if wall_hit else obj)
            lv = {0: 0, 1: 1, 2: 1, 3: 2, 4: 3}[walls]
            if walls < 4 and objs:
                tq = sum(1 for o in objs if o >= 2)
                lv = max(lv, 2 if tq >= 3 else (1 if any(objs) else 0))
            if lv < best_lv:
                best_lv, best_why = lv, ", ".join(sorted(why)) if lv else ""
        name = COVER_LEVELS[best_lv]
        dx, dy = abs(a["x"] - b["x"]), abs(a["y"] - b["y"])
        return {"cover": name, "ac": COVER_AC.get(name, 0), "by": best_why,
                "feet": max(dx, dy) * 5, "above": za - zb}

    def _what(self, x: int, y: int, skip: set) -> str:
        p = self.prop_at(x, y)
        if p:
            return p["kind"]
        for o in self.s["tokens"]:
            if o["x"] == x and o["y"] == y and o["id"] not in skip:
                return o["name"]
        return self.terrain_at(x, y)

    @staticmethod
    def cover_words(c: dict) -> str:
        bits = []
        if c.get("cover"):
            bits.append(COVER_WORDS[c["cover"]] + (f" +{c['ac']} AC" if c.get("ac") else "") + (f" from {c['by']}" if c.get("by") else ""))
        if c.get("above"):
            bits.append(f"{abs(c['above'])} ft {'above' if c['above'] > 0 else 'below'} the target")
        bits.append(f"{c['feet']} ft away")
        return ", ".join(bits)

    # ── public snapshot ──────────────────────────────────────────────────────
    def snapshot(self) -> dict:
        try:
            sheets = {str(p.get("name", "")).lower(): p for p in self.get_players() or [] if isinstance(p, dict)}
        except Exception:
            sheets = {}
        with self.lock:
            key, cur, rnd = self.turn_key()
            toks = []
            for t in self.s["tokens"]:
                if t.get("hidden"):
                    continue
                d = {k: t[k] for k in ("id", "name", "kind", "x", "y", "label", "speed") if k in t}
                d["down"] = bool(t.get("down"))
                d["cell"] = cell_name(t["x"], t["y"])
                d["left"] = self.budget(t)
                d["dash"] = bool(self.turn_rec(t).get("dash"))
                d["z"] = self.ground(t["x"], t["y"])
                p = sheets.get(t["name"].lower())
                if p and isinstance(p.get("hp"), dict) and p["hp"].get("max"):
                    d["hp"] = [int(p["hp"].get("current") or 0), int(p["hp"]["max"]), int(p["hp"].get("temp") or 0)]
                    d["conds"] = [c if isinstance(c, str) else c.get("name", "") for c in p.get("conditions") or []][:6]
                else:
                    if t.get("hp"):
                        d["hp"] = list(t["hp"]) + [0]
                    d["conds"] = list(t.get("conds") or [])[:6]
                if t["kind"] in ("pc", "ally"):
                    d["turn"] = self.turn_view(t)
                toks.append(d)
            m = self.s["map"]
            ct = self.token(cur) if cur else None
            plan = self.plan_text(ct) if ct and ct.get("kind") in ("pc", "ally") else []
            return {"active": bool(self.s["active"] and m), "map": m, "tokens": toks, "style": self.style(), "fx_mode": self.fx(), "plan": plan,
                    "turn": cur, "round": rnd, "rev": self.s["rev"], "now": time.time(),
                    "fx": self.s.get("fx", [])[-12:], "order": self._order(),
                    "log": self.s["log"][-6:]}

    def _order(self) -> list:
        """The fight's turn order for the initiative strip: [{"name", "init"}] (init when the DM gave it)."""
        out = []
        try:
            for o in self.get_order() or []:
                if isinstance(o, str):
                    out.append({"name": o})
                elif isinstance(o, dict) and o.get("name"):
                    v = o.get("init", o.get("initiative"))
                    out.append({"name": str(o["name"]), **({"init": v} if v is not None else {})})
        except Exception:
            pass
        return out[:24]

    def _game(self) -> dict:
        """The table's game settings (re-read only when the file changes)."""
        p = os.path.join(os.path.dirname(self.state_file), "table_game.json")
        try:
            mt = os.path.getmtime(p)
            if mt != getattr(self, "_game_mt", None):
                with open(p, encoding="utf-8") as f:
                    self._game_cache, self._game_mt = json.load(f), mt
            return self._game_cache
        except Exception:
            return {}

    def style(self) -> str:
        """How screens draw the map, a per-game setting: "classic" (flat) or "painted" (textures and light)."""
        v = self._game().get("map_style")
        return v if v in ("classic", "painted") else "classic"

    def fx(self) -> str:
        """Spell effects on the painted map, a per-game setting: "simple" (the map's own) or "engine" (ultra-elements)."""
        return "engine" if self._game().get("map_fx") == "engine" else "simple"

    def vision_on(self) -> bool:
        """Line of sight, a per-game setting: players only see what their party can see."""
        return self._game().get("map_vision") == "party"

    # ── line of sight ────────────────────────────────────────────────────────
    OPAQUE = ("wall", "roof", "void", "door")  # trees give cover but don't hide what's behind them

    def _clear(self, opaque, ax: float, ay: float, bx: float, by: float, tx: int, ty: int) -> bool:
        """Nothing opaque between two points (the target square itself may be a wall: you see its face)."""
        if self.ray_blocked(ax, ay, bx, by):
            return False
        dx, dy = bx - ax, by - ay
        n = int(max(abs(dx), abs(dy)) * 5) + 1
        sx, sy = int(ax), int(ay)
        for i in range(1, n):
            cx, cy = int(ax + dx * i / n), int(ay + dy * i / n)
            if (cx, cy) == (tx, ty) or (cx, cy) == (sx, sy):
                continue
            if opaque[cy][cx]:
                return False
        return True

    def vision(self) -> Optional[dict]:
        """What the party sees: {"vis": set of visible squares, "seen": all squares seen on this map}. Call with the lock."""
        m = self.s["map"]
        if not m:
            return None
        cols, rows = m["cols"], m["rows"]
        eyes = [(t["x"], t["y"]) for t in self.s["tokens"] if t.get("kind") in ("pc", "ally") and not t.get("hidden")
                and not t.get("down")] or [(t["x"], t["y"]) for t in self.s["tokens"] if t.get("kind") == "pc"]
        mood = m.get("mood") or "day"
        lights = [c for c in (parse_cell(str(x)) for x in m.get("lights") or []) if c]
        ed = m.get("edges") or {}
        key = (m.get("name"), tuple(m["grid"]), tuple(sorted(eyes)), mood, tuple(lights), tuple(ed.get("v", ())), tuple(ed.get("h", ())))
        if getattr(self, "_vis_key", None) == key:
            return self._vis
        opaque = [[self.terrain_at(x, y) in self.OPAQUE for x in range(cols)] for y in range(rows)]
        reach_sq = {"night": 6, "dusk": 12, "fog": 12}.get(mood)       # squares a hero can see without other light
        lit = set()
        if reach_sq:
            for lx, ly in lights:
                for y in range(max(0, ly - 4), min(rows, ly + 5)):
                    for x in range(max(0, lx - 4), min(cols, lx + 5)):
                        if max(abs(x - lx), abs(y - ly)) <= 4 and self._clear(opaque, lx + .5, ly + .5, x + .5, y + .5, x, y):
                            lit.add((x, y))
        vis = set()
        for ex, ey in eyes:
            for y in range(rows):
                for x in range(cols):
                    if (x, y) in vis:
                        continue
                    if reach_sq and max(abs(x - ex), abs(y - ey)) > reach_sq and (x, y) not in lit:
                        continue
                    if max(abs(x - ex), abs(y - ey)) <= 1 and not ed:
                        vis.add((x, y)); continue
                    for ox, oy in ((.5, .5), (.15, .15), (.85, .15), (.15, .85), (.85, .85)):
                        if self._clear(opaque, ex + .5, ey + .5, x + ox, y + oy, x, y):
                            vis.add((x, y)); break
        seen = self.s.setdefault("seen", {})
        mk = str(m.get("name"))
        had = set(tuple(c) for c in seen.get(mk, []))
        if not vis <= had:
            seen.clear()                                                 # only the map on the table is remembered
            seen[mk] = sorted(had | vis)
        self._vis_key, self._vis = key, {"vis": vis, "seen": set(tuple(c) for c in seen[mk])}
        return self._vis

    def for_players(self, snap: dict) -> dict:
        """The snapshot as players may see it: only foes in sight, and squares marked seen or not."""
        if not snap.get("map") or not self.vision_on():
            return snap
        with self.lock:
            v = self.vision()
        if not v:
            return snap
        m = snap["map"]
        hidden = [t for t in snap["tokens"] if t.get("kind") == "enemy" and (t["x"], t["y"]) not in v["vis"]]
        out = dict(snap)
        out["tokens"] = [t for t in snap["tokens"] if t not in hidden]
        out["plan"] = [p for p in snap.get("plan") or [] if not any(n in p.lower() for n in [t["name"].lower() for t in hidden])]
        hid = {t["id"] for t in hidden}
        out["order"] = [o if o["name"].lower() not in names else {"name": "?"} for o in snap.get("order") or []]
        fx = []
        for e in snap.get("fx") or []:               # an unseen foe's effect lands, but doesn't show where it came from
            if e.get("tok") in hid or e.get("tgt") in hid:
                continue
            if e.get("src") in hid:
                e = dict(e, src=None, **{"from": e.get("to")})
                if e.get("shape") in ("projectile", "beam"):
                    e["shape"], e["then"] = (e.get("then") or "glow"), None
            fx.append(e)
        out["fx"] = fx
        names = [t["name"].lower() for t in hidden]
        out["log"] = [ln for ln in snap.get("log") or [] if not any(n in ln.lower() for n in names)]
        if snap.get("turn") and str(snap["turn"]).lower() in names:
            out["turn"] = "Someone unseen"
        out["vision"] = "".join("2" if (x, y) in v["vis"] else "1" if (x, y) in v["seen"] else "0"
                                for y in range(m["rows"]) for x in range(m["cols"]))
        return out

    def broadcast(self) -> None:
        snap = self.snapshot()
        view = None
        with self.clients_lock:
            for q in list(self.clients):
                if getattr(q, "players", False) and view is None:
                    view = self.for_players(snap)
                try:
                    q.put_nowait(view if getattr(q, "players", False) else snap)
                except queue.Full:
                    self.clients.remove(q)

    def _changed(self, note: Optional[str] = None) -> None:
        self.s["rev"] += 1
        if note:
            self.s["log"] = (self.s["log"] + [note])[-30:]
        self._save()
        self.broadcast()

    # ── effects and floating numbers ─────────────────────────────────────────
    # ── effects that wait for a word of the narration ────────────────────────
    CUE_WAIT = 25.0                                    # seconds a cued effect waits for its word before playing anyway

    def cue(self, ev: dict, word: str) -> str:
        """Hold an effect until the TV speaks `word` (a word or a short phrase from the narration to come)."""
        key = re.sub(r"[^a-z0-9 ]", "", word.lower()).strip()
        with self.lock:
            self.cues = [c for c in getattr(self, "cues", []) if time.time() - c["t"] < self.CUE_WAIT]
            self.cues.append({"ev": ev, "word": key, "t": time.time()})
        tm = threading.Timer(self.CUE_WAIT, self._late_cues)
        tm.daemon = True
        tm.start()
        return key

    def _late_cues(self) -> None:
        with self.lock:
            late = [c for c in getattr(self, "cues", []) if time.time() - c["t"] >= self.CUE_WAIT - 0.5]
            self.cues = [c for c in getattr(self, "cues", []) if c not in late]
            for c in late:                             # the word never came: play it now rather than never
                self.event(c["ev"])

    def spoken(self, text: str, dur: float) -> int:
        """The TV has just started speaking `text`, a clip `dur` seconds long. Effects cued on a word in it are set
        to land when that word is said: from the voice's own word timings when it gives them, otherwise from how far
        into the sentence the word is. Returns how many were set."""
        low = re.sub(r"[^a-z0-9 ]", "", (text or "").lower())
        n = 0
        with self.lock:
            for c in list(getattr(self, "cues", [])):
                i = low.find(c["word"]) if c["word"] else -1
                if i < 0:
                    continue
                self.cues.remove(c)
                at = None
                if self.word_time:
                    try:
                        at = self.word_time(text, c["word"])
                    except Exception:
                        at = None
                if at is None:
                    at = max(0.0, float(dur or 0)) * i / max(1, len(low))
                ev = c["ev"]
                if ev.get("k") == "spell" and ev.get("shape") == "projectile":
                    at -= 0.45                         # it has to fly first, so the hit is what lands on the word
                self.event(ev, max(0.0, at - 0.15), lead=0.15)
                n += 1
        return n

    word_time = None                                   # (text, word) -> seconds into the clip, when the voice knows

    def event(self, ev: dict, delay: float = 0.0, lead: float = 0.5) -> dict:
        """Something every screen plays at the same moment: `at` is server time (a little ahead, so slow screens
        catch up; or later, to land on a word of the narration). Screens sync their clocks with /map/time."""
        with self.lock:
            self.s["fx_seq"] = int(self.s.get("fx_seq", 0)) + 1
            ev = dict(ev, id=self.s["fx_seq"], at=round(time.time() + lead + max(0.0, min(float(delay or 0), 120.0)), 3))
            self.s["fx"] = (self.s.get("fx", []) + [ev])[-30:]
            self._changed()
            return ev

    def cast(self, caster: dict, spell: str, *, at: Optional[tuple] = None, target: Optional[dict] = None,
             shape: str = "", typ: str = "", delay: float = 0.0, on: str = "") -> tuple[bool, str]:
        sp = srd_spell(spell)
        fx = spell_fx(sp) if sp else {"shape": "projectile", "then": None, "type": "arcane", "size": 3}
        if shape:
            parts = [p for p in re.split(r"[+,> ]+", shape.lower()) if p in FX_SHAPES]
            if parts:
                fx["shape"], fx["then"] = parts[0], (parts[1] if len(parts) > 1 else None)
        if typ and typ.lower() in FX_TYPES:
            fx["type"] = typ.lower()
        to = [target["x"], target["y"]] if target else (list(at) if at else [caster["x"], caster["y"]])
        if fx["shape"] in ("aura",) and not at and not target:
            to = [caster["x"], caster["y"]]
        ev = {"k": "spell", "name": sp["name"] if sp else spell, "from": [caster["x"], caster["y"]], "to": to,
              "src": caster["id"], "tgt": target["id"] if target else None, **fx}
        when = ""
        if on.strip():
            when = f"; waits for the narration to say “{self.cue(ev, on)}”"
        else:
            self.event(ev, delay)
        return True, (f"{ev['name']}: {fx['shape']}" + (f" then {fx['then']}" if fx["then"] else "") +
                      f", {fx['type']}, from {cell_name(caster['x'], caster['y'])} to {cell_name(*to)}" + when)

    # ── moves ────────────────────────────────────────────────────────────────
    def move(self, t: dict, x: int, y: int, *, who: str, force: bool = False) -> tuple[bool, str]:
        with self.lock:
            if (x, y) == (t["x"], t["y"]):
                return False, "Already there."
            if t.get("down") and not force:
                return False, f"{t['name']} is down and can't move."
            rec = self.turn_rec(t)
            if rec.get("ended") and not force:
                return False, f"{t['name']}'s turn is over: no more moving until the next turn."
            held = self.held(t)
            if held and not force:
                return False, f"{t['name']} is {held}: speed 0, so no moving."
            left = self.budget(t)
            if force:
                cost = 0
                occ = any(o["x"] == x and o["y"] == y and o["id"] != t["id"] and not o.get("hidden")
                          for o in self.s["tokens"])
                if self.enter_cost(x, y) is None or occ:
                    return False, f"{cell_name(x, y)} is blocked or taken."
            else:
                paths: dict = {}
                r = self.reach(t, left, paths=paths)
                if (x, y) not in r and who == "player":
                    unseen = frozenset(self.unseen_ids())
                    if unseen and (x, y) in self.reach(t, left, unseen):
                        return False, "Something unseen is in the way."
                if (x, y) not in r:
                    full = self.reach(t, 10_000)
                    if (x, y) in full:
                        return False, (f"Too far — {cell_name(x, y)} needs {full[(x, y)]} ft, "
                                       f"{t['name']} has {left} ft left.")
                    return False, f"{t['name']} can't get to {cell_name(x, y)} (blocked or taken)."
                cost = r[(x, y)]
            provoked = []
            if not force and not rec.get("disengaged"):
                provoked = self.provokers(t, paths.get((x, y)) or [(t["x"], t["y"]), (x, y)])
            frm = cell_name(t["x"], t["y"])
            step = {"t": "move", "from": [t["x"], t["y"]], "to": [x, y], "cost": cost, "provoked": provoked}
            t["x"], t["y"] = x, y
            rec["spent"] = int(rec.get("spent", 0)) + cost
            left = self.budget(t)
            note = f"{t['name']} {frm}→{cell_name(x, y)}" + (f" ({cost} ft, {left} left)" if not force else " (DM)")
            if self.terrain_at(x, y) == "door" and self.set_door(x, y, True):
                note += ", opens the door"
                step["door"] = [x, y]
            walk = ([] if force else paths.get((x, y))) or []
            for (px, py), (qx, qy) in zip(walk, walk[1:]):          # a closed door on a line crossed: it opens
                for a, b, sd in self._step_sides(px, py, qx, qy):
                    if self.edge(a, b, sd) == "+" and self.set_edge(a, b, sd, "/"):
                        step.setdefault("edoors", []).append([a, b, sd])
            if step.get("edoors") and not step.get("door"):
                note += ", opens the door"
                step["door"] = step.get("door") or True
            if provoked:
                note += " — provokes an opportunity attack from " + " and ".join(provoked)
            step["text"] = f"Move {frm}→{cell_name(x, y)}, {cost} ft" + (", opens the door" if step.get("door") else "") + \
                (" — provokes an opportunity attack from " + " and ".join(provoked) if provoked else "")
            rec["steps"].append(step)
            self._changed(note)
            if t["kind"] == "pc" and self.on_pc_moved:
                try:
                    self.on_pc_moved(t["name"])
                except Exception:
                    pass
            return True, note

    def _tell(self, t: dict) -> None:
        if t["kind"] == "pc" and self.on_pc_moved:
            try:
                self.on_pc_moved(t["name"])
            except Exception:
                pass

    def undo(self, t: dict) -> tuple[bool, str]:
        """Take back the last step of this turn (a move or a choice). Not once the turn is ended."""
        with self.lock:
            rec = self.turn_rec(t)
            if rec.get("ended"):
                return False, "The turn is over: it can't be undone now."
            steps = rec["steps"]
            if not steps:
                sx, sy = rec["start"]                # an older record with no steps: back to the start
                if (sx, sy) == (t["x"], t["y"]) and not rec.get("spent"):
                    return False, "Nothing to undo."
                steps = [{"t": "move", "from": [sx, sy], "cost": int(rec.get("spent", 0)), "text": ""}]
            st = steps[-1]
            if st["t"] == "move":
                sx, sy = st["from"]
                if any(o["x"] == sx and o["y"] == sy and o["id"] != t["id"] and not o.get("hidden") for o in self.s["tokens"]):
                    return False, "Someone is standing where you came from."
                t["x"], t["y"] = sx, sy
                rec["spent"] = max(0, int(rec.get("spent", 0)) - int(st.get("cost", 0)))
                if isinstance(st.get("door"), list):
                    self.set_door(st["door"][0], st["door"][1], False)
                for a, b, sd in st.get("edoors") or []:
                    self.set_edge(a, b, sd, "+")
                msg = f"{t['name']} went back to {cell_name(sx, sy)}"
            else:
                rec[st["slot"]] = None
                if st.get("dash"):
                    rec["dash"] = False
                if st.get("disengage"):
                    rec["disengaged"] = False
                msg = f"{t['name']} took back: {st['name']}"
            if rec["steps"]:
                rec["steps"].pop()
            self._changed(msg)
            self._tell(t)
            return True, msg

    def choose(self, t: dict, slot: str, name: str, target: Optional[dict] = None, *, who: str = "player",
               area: Optional[dict] = None) -> tuple[bool, str]:
        """Spend the action, bonus action or reaction on something, maybe at a target (cover worked out now)."""
        with self.lock:
            rec = self.turn_rec(t)
            if slot not in ACTION_SLOTS:
                return False, "Pick an action, bonus action or reaction."
            if rec.get("ended") and slot != "reaction":
                return False, "Your turn is over."
            if rec.get(slot):
                return False, f"Already used your {'bonus action' if slot == 'bonus' else slot} this turn: {rec[slot]}."
            name = re.sub(r"\s+", " ", str(name or "")).strip()[:60] or slot
            step = {"t": "act", "slot": slot, "name": name}
            text = name
            if target:
                c = self.cover(t, target)
                if c["cover"] == "total":
                    return False, f"{target['name']} is behind total cover: you can't target them from here."
                step.update({"target": target["id"], "cover": c})
                text = f"{name} → {target['name']} at {cell_name(target['x'], target['y'])} ({self.cover_words(c)})"
            if area:
                if not area["ok"]:
                    return False, area["why"] or "Can't aim it there."
                step["area"] = {"shape": area["shape"], "at": area["at"], "hits": [h["id"] for h in area["hits"]]}
                text = f"{name} — {self.area_words(area)}"
            low = name.lower()
            if low in ("dash",) or low.startswith("dash ") or low == "cunning action: dash":
                rec["dash"] = step["dash"] = True
            if "disengage" in low:
                rec["disengaged"] = step["disengage"] = True
            rec[slot] = text
            step["text"] = ({"action": "Action", "bonus": "Bonus action", "reaction": "Reaction"}[slot]) + ": " + text
            rec["steps"].append(step)
            self._changed(f"{t['name']}: {step['text']}")
            self._tell(t)
            return True, step["text"]

    # ── spell areas ──────────────────────────────────────────────────────────
    def spell_shape(self, spell: str) -> Optional[dict]:
        """{"shape", "size" (squares), "range" (ft), "type"} when the spell covers an area, else None."""
        sp = srd_spell(spell)
        if not sp:
            return None
        fx = spell_fx(sp)
        shape = fx["then"] or fx["shape"]
        if shape not in ("burst", "cone", "line", "aura"):
            return None
        rng = (sp.get("range") or "").lower()
        m = re.search(r"(\d+)\s*(feet|foot|ft)", rng)
        feet = 0 if rng.startswith("self") else (int(m.group(1)) if m else (5 if "touch" in rng else 60))
        if "mile" in rng:
            feet = 5280
        return {"shape": shape, "size": fx["size"], "range": feet, "type": fx["type"], "name": sp["name"]}

    def spell_area(self, t: dict, spell: str, x: int, y: int, hide: Optional[set] = None) -> Optional[dict]:
        """The squares a spell covers when the caster `t` aims it at square (x, y), and who is caught in it.
        burst: a circle round that square · aura: a circle round the caster · cone and line: from the caster towards
        it. Walls stop it: a creature with total cover from where the spell starts is not caught, and lesser cover
        is reported (it adds to Dexterity saves)."""
        sh = self.spell_shape(spell)
        m = self.s.get("map")
        if not sh or not m:
            return None
        shape, size = sh["shape"], sh["size"]
        cx, cy = t["x"], t["y"]
        if shape == "aura":
            x, y = cx, cy
        ox, oy = (x, y) if shape == "burst" else (cx, cy)
        dx, dy = x - cx, y - cy
        dist = math.hypot(dx, dy)
        if shape in ("cone", "line") and dist == 0:
            return dict(sh, cells=[], hits=[], ok=False, why="Tap a square away from you to point it.", at=[x, y])
        ux, uy = (dx / dist, dy / dist) if dist else (0.0, 0.0)
        origin = t if (ox, oy) == (cx, cy) else {"id": "_spell", "name": "", "x": ox, "y": oy}
        cells = []
        for yy in range(max(0, oy - size - 1), min(m["rows"], oy + size + 2)):
            for xx in range(max(0, ox - size - 1), min(m["cols"], ox + size + 2)):
                ex, ey = xx - ox, yy - oy
                d = math.hypot(ex, ey)
                if shape in ("burst", "aura"):
                    inside = d <= size + 0.5 and not (shape == "aura" and d == 0)
                elif shape == "cone":                       # as wide at any point as it is far from the caster
                    inside = 0 < d <= size + 0.5 and (ex * ux + ey * uy) / d >= 0.88
                else:                                       # line: 5 ft wide
                    along, across = ex * ux + ey * uy, abs(ex * uy - ey * ux)
                    inside = 0 < along <= size + 0.5 and across <= 0.5
                if inside and TERRAIN.get(self.terrain_at(xx, yy), {}).get("cover") != "total" \
                        and not self.ray_blocked(ox + .5, oy + .5, xx + .5, yy + .5):
                    cells.append([xx, yy])
        inside = {(c[0], c[1]) for c in cells}
        hits = []
        for o in self.s["tokens"]:
            if (o["x"], o["y"]) not in inside or o.get("hidden") or (hide and o["id"] in hide):
                continue
            c = {"cover": None, "ac": 0} if (o["x"], o["y"]) == (ox, oy) else self.cover(origin, o)
            if c["cover"] == "total":
                continue
            hits.append({"id": o["id"], "name": o["name"], "kind": o["kind"], "x": o["x"], "y": o["y"],
                         "cover": c["cover"], "save": c["ac"], "down": bool(o.get("down"))})
        ok, why = True, ""
        if shape == "burst":
            feet = 5 * max(abs(dx), abs(dy))
            if feet > sh["range"]:
                ok, why = False, f"Too far: {feet} ft away, range {sh['range']} ft."
            elif (x, y) != (cx, cy) and (TERRAIN.get(self.terrain_at(x, y), {}).get("cover") == "total"
                                         or self.cover(t, origin)["cover"] == "total"):
                ok, why = False, "You can't see that spot."
        return dict(sh, cells=cells, hits=hits, ok=ok, why=why, at=[x, y])

    def area_words(self, a: dict) -> str:
        feet = a["size"] * 5
        what = {"burst": f"{feet}-ft radius at {cell_name(*a['at'])}", "aura": f"{feet} ft around the caster",
                "cone": f"{feet}-ft cone towards {cell_name(*a['at'])}", "line": f"{feet}-ft line towards {cell_name(*a['at'])}"}[a["shape"]]
        who = [h["name"] + (f" ({COVER_WORDS.get(h['cover'], h['cover'])}: +{h['save']} to a Dex save)" if h["cover"] else "")
               for h in a["hits"] if not h["down"]]
        return what + ": " + ("catches " + ", ".join(who) if who else "catches nobody")

    def end_turn(self, t: dict) -> tuple[bool, str]:
        with self.lock:
            rec = self.turn_rec(t)
            if rec.get("ended"):
                return False, "Already ended."
            rec["ended"] = True
            self._changed(f"{t['name']} ends their turn")
            self._tell(t)
            return True, "Turn ended."

    def plan_text(self, t: dict) -> list:
        """This turn's steps in order, as the DM reads them."""
        rec = self.turn_rec(t)
        return [s.get("text") or "" for s in rec.get("steps") or [] if s.get("text")]

    def annotation(self, character: str) -> str:
        """Short note appended to a player's typed action so the DM knows where they are."""
        with self.lock:
            if not (self.s["active"] and self.s["map"]):
                return ""
            t = self.token(character)
            if not t or t["kind"] != "pc":
                return ""
            rec = self.turn_rec(t)
            here = cell_name(t["x"], t["y"])
            plan = self.plan_text(t)
            if plan:
                tail = " · turn ended" if rec.get("ended") else f" · {self.budget(t)} ft left"
                return (f" [map: turn plan, in order (cover and distances are from the map; use them): "
                        + "; ".join(f"{i + 1}. {p}" for i, p in enumerate(plan)) + f"; now at {here}{tail}]")
            if rec.get("spent"):
                return f" [map: moved {cell_name(*rec['start'])}→{here}, {self.budget(t)} ft left]"
            return f" [map: at {here}" + (" · turn ended" if rec.get("ended") else "") + "]"

    # ── DM operations ────────────────────────────────────────────────────────
    def load_map(self, mdef: dict, keep_tokens: bool = False, party: Optional[list] = None) -> None:
        legend = dict(DEFAULT_LEGEND)
        legend.update(mdef.get("legend") or {})
        grid = [str(r) for r in (mdef.get("grid") or [])]
        rows = int(mdef.get("rows") or len(grid) or 10)
        cols = int(mdef.get("cols") or max((len(r) for r in grid), default=10))
        m = {"name": mdef.get("name", "map"), "title": mdef.get("title", mdef.get("name", "Battle map")),
             "cols": cols, "rows": rows, "grid": grid, "legend": legend,
             "image": mdef.get("image"), "labels": mdef.get("labels") or [],
             "mood": mdef.get("mood") if mdef.get("mood") in MOODS else "day",
             "lights": [c for c in (mdef.get("lights") or []) if parse_cell(str(c))][:12],
             "props": _props(mdef.get("props")),
             "heights": [str(r) for r in (mdef.get("heights") or [])],
             "edges": _edges(mdef, cols, rows),
             "terrain": {k: v["color"] for k, v in TERRAIN.items()},
             "costs": {k: v["cost"] for k, v in TERRAIN.items()},
             "propinfo": PROPS}
        with self.lock:
            self.s["map"] = m
            self.s["seen"] = {}
            if not keep_tokens:
                self.s["tokens"] = []
            self.s["turns"] = {}
            self.s["active"] = True
            starts = [parse_cell(c) for c in (mdef.get("party_start") or [])]
            for i, pname in enumerate(party or []):
                if i < len(starts) and starts[i] and not (keep_tokens and self.token(pname)):
                    self.place(pname, starts[i][0], starts[i][1], kind="pc", quiet=True)
            for tk in mdef.get("tokens") or []:
                c = parse_cell(tk.get("cell", ""))
                if c:
                    nt = self.place(tk["name"], c[0], c[1], kind=tk.get("kind", "enemy"),
                                    speed=tk.get("speed"), label=tk.get("label"), quiet=True)
                    hp = tk.get("hp")
                    if isinstance(hp, (list, tuple)) and hp and str(hp[0]).isdigit():
                        nt["hp"] = [int(hp[0]), int(hp[1] if len(hp) > 1 else hp[0])]
                    elif isinstance(hp, int):
                        nt["hp"] = [hp, hp]
            self._changed(f"Map: {m['title']}")

    def place(self, name: str, x: int, y: int, *, kind: str = "enemy", speed=None,
              label=None, quiet: bool = False) -> dict:
        with self.lock:
            t = next((o for o in self.s["tokens"] if o["name"].lower() == name.lower()), None)
            if t is None:
                base = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-") or "tok"
                tid, n = base, 2
                while any(o["id"] == tid for o in self.s["tokens"]):
                    tid, n = f"{base}-{n}", n + 1
                t = {"id": tid, "name": name, "kind": kind, "x": x, "y": y,
                     "speed": int(speed or 30), "label": label or _initials(name)}
                self.s["tokens"].append(t)
            else:
                t.update({"x": x, "y": y, "kind": kind or t["kind"]})
                if speed:
                    t["speed"] = int(speed)
                if label:
                    t["label"] = label
                t.pop("hidden", None)
            self.s["turns"].pop(t["id"], None)
            if not quiet:
                self._changed(f"{name} placed at {cell_name(x, y)}")
            return t


EDGE_MARK = {"wall": "#", "door": "+", "open": "/", "none": ".", "clear": "."}


def _edges(mdef: dict, cols: int, rows: int, force: bool = False) -> Optional[dict]:
    """Thin walls for a map. From "edges" (already as marks) and/or "walls": a list like "C3-F3 n" (a wall along the
    north side of C3 to F3), "D3 n door", "F3-F6 e", "D3 n open". None when the map has none (old maps: unchanged)."""
    raw, specs = mdef.get("edges") or {}, mdef.get("walls") or []
    if not raw and not specs and not force:
        return None
    v = [str(r).ljust(cols + 1, ".")[:cols + 1] for r in (raw.get("v") or [])][:rows]
    h = [str(r).ljust(cols, ".")[:cols] for r in (raw.get("h") or [])][:rows + 1]
    v += ["." * (cols + 1)] * (rows - len(v))
    h += ["." * cols] * (rows + 1 - len(h))
    for spec in specs:
        w = str(spec).replace(",", " ").split()
        if len(w) < 2 or w[1].lower()[:1] not in "nesw":
            continue
        a, _, b = w[0].partition("-")
        ca, cb = parse_cell(a), parse_cell(b or a)
        if not ca or not cb:
            continue
        side, mark = w[1].lower()[0], EDGE_MARK.get(w[2].lower() if len(w) > 2 else "wall", "#")
        for y in range(min(ca[1], cb[1]), max(ca[1], cb[1]) + 1):
            for x in range(min(ca[0], cb[0]), max(ca[0], cb[0]) + 1):
                if not (0 <= x < cols and 0 <= y < rows):
                    continue
                if side in "ns":
                    r = y + (side == "s"); h[r] = h[r][:x] + mark + h[r][x + 1:]
                else:
                    c = x + (side == "e"); v[y] = v[y][:c] + mark + v[y][c + 1:]
    return {"v": v, "h": h}


def _props(items) -> list:
    """Map props: [{"kind": "barrel", "cell": "C4"}] or ["barrel@C4"]. Unknown kinds are kept but give no cover."""
    out = []
    for it in items or []:
        if isinstance(it, str) and "@" in it:
            kind, cell = it.split("@", 1)
        elif isinstance(it, dict):
            kind, cell = it.get("kind") or it.get("name") or "", it.get("cell") or ""
        else:
            continue
        c = parse_cell(str(cell))
        kind = re.sub(r"[^a-z]", "", str(kind).lower())
        if c and kind:
            out.append({"kind": kind, "x": c[0], "y": c[1]})
    return out[:200]


def _initials(name: str) -> str:
    words = [w for w in re.split(r"\s+", name.strip()) if w]
    if not words:
        return "?"
    if len(words) >= 2 and words[-1].isdigit():          # "Thug 2" → "T2"
        return (words[0][0] + words[-1]).upper()[:3]
    if len(words) >= 2:                                   # "Laserkick Vince" → "LV"
        return (words[0][0] + words[1][0]).upper()
    return words[0][0].upper()                            # "Isamu" → "I"


# ── Flask wiring ─────────────────────────────────────────────────────────────

def register(app, *, token_ok: Callable[[], bool], get_stats: Callable[[], dict],
             state_file: str, maps_dir: str, lan_token: Optional[str]) -> Battlemap:

    def get_turn():
        to = (get_stats() or {}).get("turn_order") or {}
        cur = to.get("current")
        return (str(cur) if cur else None), to.get("round")

    os.makedirs(maps_dir, exist_ok=True)
    bm = Battlemap(state_file, maps_dir, get_turn)
    bm.get_push = lambda: ((get_stats() or {}).get("turn_order") or {}).get("pushed")
    bm.get_players = lambda: (get_stats() or {}).get("players") or []
    def get_order():
        # Names in turn order, with the rolled initiative when the DM pushed it ("init": {"Name": 17}). Updates that
        # only move the turn pointer may drop the list, so the last one seen is kept until the fight is cleared.
        to = (get_stats() or {}).get("turn_order")
        if not to:
            bm.order_seen = []
            return []
        if to.get("order"):
            init = to.get("init") if isinstance(to.get("init"), dict) else {}
            low = {str(k).lower(): v for k, v in init.items()}
            old = {o["name"].lower(): o.get("init") for o in getattr(bm, "order_seen", [])}
            bm.order_seen = [{"name": str(n), "init": low.get(str(n).lower(), old.get(str(n).lower()))}
                             for n in to["order"] if isinstance(n, str)]
        return getattr(bm, "order_seen", [])
    bm.get_order = get_order

    def _err(msg, code=400):
        return jsonify({"ok": False, "error": msg}), code

    @app.route("/map")
    def bm_page():
        return render_template("battlemap.html", lan_token="")   # players use the token from joining

    @app.route("/map/state")
    def bm_state():
        snap = bm.snapshot()
        return jsonify(bm.for_players(snap) if request.headers.get("X-DND-Gateway") == "1" else snap)

    three_dir = os.path.join(os.path.dirname(os.path.abspath(__file__)), "three")

    @app.route("/map/three/<name>")
    def bm_three(name):
        """three.js, the painter and the prop models for the painted map: these files only."""
        if name in ("kit.json", "kit.bin"):                # the prop models, baked by kit/bake.py
            return send_from_directory(three_dir, name, max_age=3600,
                                       mimetype="application/json" if name.endswith(".json") else "application/octet-stream")
        if name not in ("three.module.js", "three.core.js", "painted.js", "spellfx.js"):
            return "Not found", 404
        return send_from_directory(three_dir, name, mimetype="text/javascript", max_age=0 if name in ("painted.js", "spellfx.js") else 86400)

    @app.route("/map/time")
    def bm_time():
        """The table's clock, so every screen starts an effect (or the narration) at the same moment."""
        return jsonify({"t": time.time()})

    @app.route("/map/img/<path:fn>")
    def bm_img(fn):
        return send_from_directory(maps_dir, fn)

    @app.route("/map/stream")
    def bm_stream():
        q: queue.Queue = queue.Queue(maxsize=64)
        q.players = request.headers.get("X-DND-Gateway") == "1"        # players' screens see only what the party sees
        with bm.clients_lock:
            bm.clients.append(q)
        snap = bm.snapshot()
        q.put_nowait(bm.for_players(snap) if q.players else snap)

        def gen():
            try:
                while True:
                    try:
                        yield f"data: {json.dumps(q.get(timeout=10))}\n\n"
                    except queue.Empty:
                        yield ": keepalive\n\n"
            except GeneratorExit:
                with bm.clients_lock:
                    if q in bm.clients:
                        bm.clients.remove(q)
        resp = Response(gen(), mimetype="text/event-stream",
                        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})
        resp.headers["Connection"] = "keep-alive"
        return resp

    def _player_check(data, off_turn_ok: bool = False):
        """Return (token, error-response). Enforces whose hero and whose turn (a reaction may come on anyone's turn)."""
        t = bm.token(str(data.get("token", "")))
        if not t:
            return None, _err("No such token.", 404)
        if t["kind"] != "pc":
            return None, _err("Only the DM moves monsters and friends.", 403)
        ch = str(data.get("character", "") or "").strip()
        if ch and ch.lower() not in ("everybody", "party", "player") and ch.lower() != t["name"].lower():
            return None, _err(f"This tablet plays {ch}, not {t['name']}.", 403)
        _, cur, _ = bm.turn_key()
        if cur and cur.lower() != t["name"].lower() and not off_turn_ok:
            return None, _err(f"It's {cur}'s turn — wait for {t['name']}'s turn.", 409)
        return t, None

    @app.route("/map/reach")
    def bm_reach():
        with bm.lock:
            t = bm.token(request.args.get("token", ""))
            if not t:
                return _err("No such token.", 404)
            hide = frozenset(bm.unseen_ids()) if request.headers.get("X-DND-Gateway") == "1" else frozenset()
            r = bm.reach(t, bm.budget(t), hide)
            return jsonify({"ok": True, "left": bm.budget(t),
                            "cells": [[x, y, c] for (x, y), c in r.items()]})

    @app.route("/map/move", methods=["POST"])
    def bm_move():
        if not token_ok():
            return "Forbidden", 403
        data = request.get_json(force=True, silent=True) or {}
        with bm.lock:
            t, err = _player_check(data)
            if err:
                return err
            try:
                x, y = int(data["x"]), int(data["y"])
            except Exception:
                return _err("Bad square.")
            ok, msg = bm.move(t, x, y, who="player")
        return (jsonify({"ok": True, "msg": msg}) if ok else _err(msg, 409))

    @app.route("/map/path")
    def bm_path():
        """The way a hero would walk to a square, its cost, and who it would provoke (for the drag preview)."""
        with bm.lock:
            t = bm.token(request.args.get("token", ""))
            if not t:
                return _err("No such token.", 404)
            try:
                x, y = int(request.args["x"]), int(request.args["y"])
            except Exception:
                return _err("Bad square.")
            hide = frozenset(bm.unseen_ids()) if request.headers.get("X-DND-Gateway") == "1" else frozenset()
            paths: dict = {}
            r = bm.reach(t, bm.budget(t), hide, paths=paths)
            if (x, y) not in r:
                return jsonify({"ok": False, "error": "Out of reach."})
            prov = [] if bm.turn_rec(t).get("disengaged") else bm.provokers(t, paths[(x, y)], hide)
            return jsonify({"ok": True, "cost": r[(x, y)], "path": paths[(x, y)], "provokes": prov})

    @app.route("/map/targets")
    def bm_targets():
        """Everyone a hero could aim at, with distance, cover and height (only those the party can see)."""
        with bm.lock:
            t = bm.token(request.args.get("token", ""))
            if not t:
                return _err("No such token.", 404)
            try:
                rng = int(request.args.get("range") or 5)
                far = int(request.args.get("long") or 0)
            except ValueError:
                return _err("Bad range.")
            hide = bm.unseen_ids() if request.headers.get("X-DND-Gateway") == "1" else set()
            out = []
            for o in bm.s["tokens"]:
                if o["id"] == t["id"] or o.get("hidden") or o["id"] in hide:
                    continue
                c = bm.cover(t, o)
                d = c["feet"]
                out.append({"id": o["id"], "name": o["name"], "kind": o["kind"], "x": o["x"], "y": o["y"],
                            "feet": d, "cover": c["cover"], "ac": c["ac"], "by": c["by"], "above": c["above"],
                            "ok": d <= rng and c["cover"] != "total", "long": rng < d <= far and c["cover"] != "total"})
            return jsonify({"ok": True, "targets": out})

    @app.route("/map/act", methods=["POST"])
    def bm_act():
        if not token_ok():
            return "Forbidden", 403
        data = request.get_json(force=True, silent=True) or {}
        slot = str(data.get("slot", ""))
        with bm.lock:
            t, err = _player_check(data, off_turn_ok=(slot == "reaction"))
            if err:
                return err
            tg = None
            if data.get("target"):
                tg = bm.token(str(data["target"]))
                hide = bm.unseen_ids() if request.headers.get("X-DND-Gateway") == "1" else set()
                if not tg or tg.get("hidden") or tg["id"] in hide:
                    return _err("Can't see that target.", 404)
            area = None
            if data.get("spell") and data.get("cell"):
                c = parse_cell(str(data["cell"]))
                hide = bm.unseen_ids() if request.headers.get("X-DND-Gateway") == "1" else set()
                area = bm.spell_area(t, str(data["spell"])[:60], c[0], c[1], hide) if c else None
                if not area:
                    return _err("That spell has no area to aim.", 400)
            ok, msg = bm.choose(t, slot, str(data.get("name", "")), tg, area=area)
        return (jsonify({"ok": True, "msg": msg}) if ok else _err(msg, 409))

    @app.route("/map/area")
    def bm_area():
        """A spell's area for the preview: with only `spell`, its shape, size and range; with a hero and a square,
        the squares it covers and who is caught."""
        with bm.lock:
            spell = request.args.get("spell", "")[:60]
            if not request.args.get("token"):
                return jsonify({"ok": True, "area": bm.spell_shape(spell)})
            t = bm.token(request.args.get("token", ""))
            try:
                x, y = int(request.args.get("x", "")), int(request.args.get("y", ""))
            except ValueError:
                return _err("Bad square.")
            if not t:
                return _err("No such token.", 404)
            hide = bm.unseen_ids() if request.headers.get("X-DND-Gateway") == "1" else set()
            return jsonify({"ok": True, "area": bm.spell_area(t, spell, x, y, hide)})

    @app.route("/map/endturn", methods=["POST"])
    def bm_endturn():
        if not token_ok():
            return "Forbidden", 403
        data = request.get_json(force=True, silent=True) or {}
        with bm.lock:
            t, err = _player_check(data)
            if err:
                return err
            ok, msg = bm.end_turn(t)
            plan = bm.plan_text(t)
        return (jsonify({"ok": True, "msg": msg, "plan": plan}) if ok else _err(msg, 409))

    @app.route("/map/undo", methods=["POST"])
    def bm_undo():
        if not token_ok():
            return "Forbidden", 403
        data = request.get_json(force=True, silent=True) or {}
        with bm.lock:
            t, err = _player_check(data)
            if err:
                return err
            ok, msg = bm.undo(t)
        return (jsonify({"ok": True, "msg": msg}) if ok else _err(msg, 409))

    @app.route("/map/dm", methods=["POST"])
    def bm_dm():
        """DM control (bmap.py). Always token-checked, and only from this PC."""
        if not token_ok() or request.remote_addr not in ("127.0.0.1", "::1"):
            return "Forbidden", 403
        d = request.get_json(force=True, silent=True) or {}
        op = d.get("op")
        players = [p for p in (get_stats() or {}).get("players", []) if isinstance(p, dict) and p.get("name")]
        side = {p["name"].lower(): ("ally" if p.get("companion") else "pc") for p in players}

        def fix_sides():
            """A hero on the map is always a hero, a companion always an ally, however the DM placed them."""
            for t in bm.s["tokens"]:
                k = side.get(t["name"].lower())
                if k and t.get("kind") != k:
                    t["kind"] = k
        with bm.lock:
            if op == "load":
                party = [p["name"] for p in players if not p.get("companion")]
                bm.load_map(d["map"], keep_tokens=bool(d.get("keep_tokens")), party=party)
                fix_sides(); bm._changed()
                return jsonify({"ok": True, "msg": f"Loaded {d['map'].get('title', d['map'].get('name'))}"})
            if op in ("show", "hide"):
                bm.s["active"] = (op == "show")
                bm._changed()
                return jsonify({"ok": True, "msg": f"Map {'shown' if op == 'show' else 'hidden'}."})
            if op == "clear":
                bm.s = bm._blank()
                bm._changed()
                return jsonify({"ok": True, "msg": "Map cleared."})
            if op == "newturn":
                bm.s["free_epoch"] = int(bm.s.get("free_epoch", 0)) + 1
                bm._changed("Everyone has fresh movement")
                return jsonify({"ok": True, "msg": "Fresh movement for everyone (no initiative running)."})
            if op == "place":
                c = parse_cell(d.get("cell", ""))
                if not c:
                    return _err("Bad cell (use like C4).")
                t = bm.place(d["name"], c[0], c[1], kind=side.get(str(d["name"]).lower()) or d.get("kind", "enemy"),
                             speed=d.get("speed"), label=d.get("label"))
                return jsonify({"ok": True, "msg": f"{t['name']} ({t['label']}) at {cell_name(t['x'], t['y'])}"})
            if op == "prop":
                c = parse_cell(d.get("cell", ""))
                if not c or not bm.s.get("map"):
                    return _err("Bad cell (use like C4), or no map.")
                kind = re.sub(r"[^a-z]", "", str(d.get("kind", "")).lower())
                props = [p for p in bm.s["map"].setdefault("props", []) if (p["x"], p["y"]) != c]
                if kind and kind != "none":
                    props.append({"kind": kind, "x": c[0], "y": c[1]})
                bm.s["map"]["props"] = props
                bm._changed()
                info = PROPS.get(kind)
                return jsonify({"ok": True, "msg": (f"{kind} at {cell_name(*c)}" + (f" ({info['cover'] or 'no'} cover)" if info else " (unknown prop: no rules)"))
                                if kind and kind != "none" else f"Cleared {cell_name(*c)}."})
            if op in ("hit", "heal", "hp", "cond", "float", "cast", "fx"):
                t = bm.token(d.get("name", ""))
                if not t:
                    return _err(f"No token called {d.get('name')!r}.", 404)
                hero = t["name"].lower() in side
                if op in ("hit", "heal", "hp") and hero:
                    return _err(f"{t['name']} is a hero: change their HP with push_stats.py (the map follows it).", 409)
                if op in ("hit", "heal"):
                    n = max(0, int(d.get("amount") or 0))
                    if not t.get("hp"):
                        return _err(f"Give {t['name']} hit points first: bmap.py hp \"{t['name']}\" 7 7", 409)
                    cur, mx = t["hp"]
                    cur = max(0, cur - n) if op == "hit" else min(mx, cur + n)
                    t["hp"] = [cur, mx]
                    if op == "hit" and cur == 0:
                        t["down"] = True
                    bm._changed(f"{t['name']} {'takes ' + str(n) if op == 'hit' else 'heals ' + str(n)} ({cur}/{mx})")
                    return jsonify({"ok": True, "msg": f"{t['name']} {cur}/{mx} HP" + (" — down!" if cur == 0 else "")})
                if op == "hp":
                    cur, mx = int(d.get("cur") or 0), int(d.get("max") or d.get("cur") or 1)
                    t["hp"] = [max(0, cur), max(1, mx)]
                    bm._changed()
                    return jsonify({"ok": True, "msg": f"{t['name']} {t['hp'][0]}/{t['hp'][1]} HP"})
                if op == "cond":
                    if hero:
                        return _err(f"{t['name']} is a hero: set conditions with push_stats.py (the map follows it).", 409)
                    t["conds"] = [c.strip().title() for c in str(d.get("conds", "")).split(",") if c.strip()][:6]
                    bm._changed()
                    return jsonify({"ok": True, "msg": f"{t['name']}: {', '.join(t['conds']) or 'no conditions'}"})
                if op == "float":
                    ev = {"k": "float", "tok": t["id"], "text": str(d.get("text", ""))[:40], "tone": d.get("tone") or "roll"}
                    if str(d.get("on") or "").strip():
                        return jsonify({"ok": True, "msg": f"Over {t['name']} when the narration says “{bm.cue(ev, str(d['on']))}”: {ev['text']}"})
                    bm.event(ev, float(d.get("delay") or 0))
                    return jsonify({"ok": True, "msg": f"Shown over {t['name']}: {ev['text']}"})
                tgt = bm.token(d.get("target", "")) if d.get("target") else None
                at = parse_cell(d.get("cell", "")) if d.get("cell") else None
                ok, msg = bm.cast(t, str(d.get("spell", "") or d.get("shape", "effect")), at=at, target=tgt,
                                  shape=str(d.get("shape", "")), typ=str(d.get("type", "")), delay=float(d.get("delay") or 0),
                                  on=str(d.get("on") or "")[:60])
                return jsonify({"ok": ok, "msg": msg})
            if op == "cover":
                a, b = bm.token(d.get("name", "")), bm.token(d.get("target", ""))
                if not a or not b:
                    return _err("Name two tokens.", 404)
                c = bm.cover(a, b)
                return jsonify({"ok": True, "msg": f"{b['name']} vs {a['name']}: " + (bm.cover_words(c) if c["cover"] or c["above"] else "no cover, " + f"{c['feet']} ft away"), **c})
            if op == "endturn":
                t = bm.token(d.get("name", ""))
                if not t:
                    return _err(f"No token called {d.get('name')!r}.", 404)
                ok, msg = bm.end_turn(t)
                return (jsonify({"ok": True, "msg": msg}) if ok else _err(msg, 409))
            if op == "wall":                               # a thin wall or door on the side of a square, or a run of them
                side, kind = str(d.get("side", "")).lower()[:1], str(d.get("kind") or "wall").lower()
                if side not in bm.SIDES or kind not in EDGE_MARK:
                    return _err("Use: wall C3-F3 n [wall|door|open|none].")
                a, _, b = str(d.get("cell", "")).partition("-")
                ca, cb = parse_cell(a), parse_cell(b or a)
                if not ca or not cb:
                    return _err("Bad cell (use like C4 or C3-F3).")
                with bm.lock:
                    for yy in range(min(ca[1], cb[1]), max(ca[1], cb[1]) + 1):
                        for xx in range(min(ca[0], cb[0]), max(ca[0], cb[0]) + 1):
                            bm.set_edge(xx, yy, side, EDGE_MARK[kind])
                    bm._changed(f"Wall {d.get('cell')} {side}: {kind}")
                return jsonify({"ok": True, "msg": f"{kind} on the {side} side of {d.get('cell')}."})
            if op == "door":
                c = parse_cell(d.get("cell", ""))
                if not c:
                    return _err("Bad cell (use like C4).")
                if not bm.set_door(c[0], c[1], bool(d.get("open"))):
                    return _err(f"No door at {d.get('cell')}.", 404)
                bm._changed(f"Door at {cell_name(*c)} {'opens' if d.get('open') else 'closes'}")
                return jsonify({"ok": True, "msg": f"Door at {cell_name(*c)} {'open' if d.get('open') else 'closed'}."})
            t = bm.token(d.get("name", ""))
            if not t:
                return _err(f"No token called {d.get('name')!r}.", 404)
            if op == "move":
                c = parse_cell(d.get("cell", ""))
                if not c:
                    return _err("Bad cell (use like C4).")
                ok, msg = bm.move(t, c[0], c[1], who="dm", force=bool(d.get("force")))
                return (jsonify({"ok": True, "msg": msg}) if ok else _err(msg, 409))
            if op == "undo":
                ok, msg = bm.undo(t)
                return (jsonify({"ok": True, "msg": msg}) if ok else _err(msg, 409))
            if op == "remove":
                bm.s["tokens"] = [o for o in bm.s["tokens"] if o["id"] != t["id"]]
                bm._changed(f"{t['name']} removed")
                return jsonify({"ok": True, "msg": f"Removed {t['name']}."})
            if op in ("down", "up"):
                t["down"] = (op == "down")
                bm._changed(f"{t['name']} {'is down' if op == 'down' else 'is back up'}")
                return jsonify({"ok": True, "msg": f"{t['name']} {'down' if op == 'down' else 'up'}."})
            if op == "dash":
                bm.turn_rec(t)["dash"] = True
                bm._changed(f"{t['name']} dashes")
                return jsonify({"ok": True, "msg": f"{t['name']} can move {bm.budget(t)} ft this turn."})
            if op == "speed":
                t["speed"] = int(d.get("speed", 30))
                bm._changed()
                return jsonify({"ok": True, "msg": f"{t['name']} speed {t['speed']} ft."})
            if op == "reach":
                r = bm.reach(t, int(d.get("feet") or bm.budget(t)))
                return jsonify({"ok": True, "left": bm.budget(t),
                                "cells": sorted(cell_name(x, y) for (x, y) in r)})
        return _err(f"Unknown op {op!r}.")

    try:                                               # ElevenLabs gives the time of every word; other voices don't
        import eleven_voice as _ev
        bm.word_time = _ev.word_time
    except Exception:
        pass

    @app.after_request
    def _bm_spoken(resp):
        # The TV says which sentence it has just started, and how long the clip is: effects cued on its words land.
        if request.path == "/game/spoken" and request.method == "POST" and resp.status_code == 200:
            try:
                b = request.get_json(force=True, silent=True) or {}
                if b.get("text") and getattr(bm, "cues", None):
                    bm.spoken(str(b["text"])[:2000], max(0.0, min(120.0, float(b.get("dur") or 0) / 1000.0)))
            except Exception:
                pass
        return resp

    @app.after_request
    def _bm_dice(resp):
        # A hero's roll floats up over their piece on every screen, like a damage number: gold for a natural 20,
        # grey for a natural 1.
        if request.path == "/player-input/dice" and request.method == "POST" and resp.status_code == 200 and bm.s.get("map"):
            try:
                r = resp.get_json(silent=True) or {}
                t = bm.token(str(r.get("character") or ""))
                if t and not t.get("hidden") and r.get("total") is not None:
                    nat = (r.get("kept") or [None])[0] if str(r.get("spec", "")).lower() in ("1d20", "d20") else None
                    tone = "crit" if nat == 20 else "fumble" if nat == 1 else "roll"
                    bm.event({"k": "float", "tok": t["id"], "text": f"🎲 {r['total']}" + ("!" if nat == 20 else ""), "tone": tone})
            except Exception:
                pass
        return resp

    @app.after_request
    def _bm_after(resp):
        # A turn change (/stats) changes who may move and how far — refresh maps.
        if request.path == "/stats" and request.method == "POST":
            try:
                bm.s["rev"] += 1          # hit points and conditions live in the stats: screens must redraw
                bm.broadcast()
            except Exception:
                pass
        return resp

    return bm
