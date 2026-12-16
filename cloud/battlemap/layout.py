#!/usr/bin/env python3
"""layout.py — turn a layout plan the DM writes in a few lines into an exact battle map.

The DM says what is where ("ruined cottage north-east, river north to south, dense trees on the west edge, two
barrels by the cottage door"); this places it on the grid, scatters what should be scattered, snaps walls together,
and makes sure the heroes can walk to everything that matters. The same plan always gives the same map, so the DM
can look at the result, add a line to nudge something, and build again.

A plan is `key: value` lines:

    title: Ruined cottage by the river
    size: 16x12                       (squares; default 16x12)
    ground: grass                     (grass, floor, stone, street, sand, wood, mud)
    mood: dusk                        (day, dusk, night, snow, fog)
    building: cottage NE 6x5 ruined door S     (name, where, size, ruined = gaps in the walls, which side the door is;
                                               walls run along the grid lines and take no floor; add "thick" for walls a square wide)
    river: N to S at F width 2 bridge at 7     (or W to E at 6; ford instead of bridge; 3+ wide is deep in the middle)
    road: W to E at 9
    pond: SW 3
    ledge: N 5x2 height 10            (raised ground, feet)
    trees: W edge dense               (dense, sparse, or a number; a place or "scattered")
    bushes: scattered 5
    rubble: in cottage 3
    props: 2 barrel by cottage door   (kinds: barrel crate sacks table fence lowwall cart rock statue pillar bookcase
    props: 4 rock scattered            chest pedestal log chair vase stump campfire brazier; places: by <building> door, in <building>, a region, at C4 D4)
    light: in cottage                 (a torch; or: light: at C4)
    start: SW                         (where the heroes stand; a region or squares)
    enemy: Goblin x3 near cottage, hp 7, speed 30
    ally: Garrow in cottage
    label: G4 Well
    set: C4 #                         (nudge: force a square to a grid character)
    clear: D5 D6                      (nudge: nothing but ground here)
    seed: 3                           (a different scatter)

Places: N S E W NE NW SE SW center, "W edge", "scattered", "in <building>", "near <building>", "by <building> door",
"at C4 D4".
"""
from __future__ import annotations

import heapq
import random
import re
import zlib

GROUND = {"grass": ".", "floor": "_", "wood": "=", "stone": ":", "street": ",", "sand": "s", "mud": "m"}
BLOCKS = set("#TD ")                                    # squares nobody walks through
SLOW = set("m~^*rw")                                    # difficult terrain
PROP_KINDS = ("barrel", "crate", "sacks", "table", "fence", "lowwall", "cart", "rock", "statue", "pillar",
              "bookcase", "chest", "pedestal", "log", "chair", "vase", "stump", "campfire", "brazier")
PROP_BLOCKS = {"cart", "rock", "statue", "pillar", "bookcase", "pedestal", "brazier"}
REGIONS = ("nw", "n", "ne", "w", "center", "e", "sw", "s", "se")
WORDS = {"north": "n", "south": "s", "east": "e", "west": "w", "northeast": "ne", "northwest": "nw", "southeast": "se",
         "southwest": "sw", "north-east": "ne", "north-west": "nw", "south-east": "se", "south-west": "sw",
         "centre": "center", "middle": "center", "top": "n", "bottom": "s", "left": "w", "right": "e"}
COLS = "ABCDEFGHIJKLMNOPQRSTUVWXYZ"


def cell_name(x, y):
    return f"{COLS[x]}{y + 1}"


def parse_cell(s):
    m = re.fullmatch(r"([A-Za-z])(\d{1,2})", s.strip())
    return (ord(m.group(1).upper()) - 65, int(m.group(2)) - 1) if m else None


class Layout:
    def __init__(self, text: str):
        self.lines = []
        for raw in text.splitlines():
            line = raw.split("(")[0] if raw.strip().startswith(("#", "//")) else raw
            k, sep, v = line.partition(":")
            if sep and k.strip() and not k.strip().startswith(("#", "//")):
                self.lines.append((k.strip().lower(), v.strip()))
        get = lambda k, d="": next((v for kk, v in self.lines if kk == k), d)
        self.title = get("title", "Battle map")
        m = re.match(r"(\d+)\s*[x×]\s*(\d+)", get("size", "16x12"))
        self.w = max(8, min(26, int(m.group(1)) if m else 16))
        self.h = max(6, min(20, int(m.group(2)) if m else 12))
        self.ground = GROUND.get(get("ground", "grass").split()[0].lower() if get("ground") else "grass", ".")
        self.mood = (get("mood", "day").split() or ["day"])[0].lower()
        seed = get("seed")
        self.rng = random.Random(int(seed) if seed.isdigit() else zlib.crc32(self.title.encode()))
        self.g = [[self.ground] * self.w for _ in range(self.h)]
        # thin walls, on the lines between squares: ev[y][x] is the line west of (x, y), eh[y][x] the line north of it
        self.ev = [["."] * (self.w + 1) for _ in range(self.h)]
        self.eh = [["."] * self.w for _ in range(self.h + 1)]
        self.props: dict = {}                            # (x, y) -> kind
        self.heights: dict = {}                          # (x, y) -> feet
        self.lights, self.labels, self.tokens, self.start = [], [], [], []
        self.buildings: dict = {}                        # name -> {"rect", "door", "out"}
        self.keep: set = set()                           # squares scatter must leave alone (doors, roads, starts)
        self.notes: list = []                            # what the builder decided or fixed, for the review

    # ── places ───────────────────────────────────────────────────────────────
    def inside(self, x, y):
        return 0 <= x < self.w and 0 <= y < self.h

    def region(self, name: str) -> list:
        """Squares of a ninth of the map (N, SW, center...), or of an edge band ("W edge")."""
        name = WORDS.get(name, name)
        xs = {"w": (0, self.w // 3), "e": (self.w - self.w // 3, self.w), "": (self.w // 3, self.w - self.w // 3)}
        ys = {"n": (0, self.h // 3), "s": (self.h - self.h // 3, self.h), "": (self.h // 3, self.h - self.h // 3)}
        if name == "center":
            v, hz = "", ""
        else:
            v = "n" if "n" in name else "s" if "s" in name else ""
            hz = "w" if "w" in name else "e" if "e" in name else ""
            if len(name) == 1:                           # a whole side: N is the top third, full width
                if v:
                    return [(x, y) for y in range(*ys[v]) for x in range(self.w)]
                return [(x, y) for y in range(self.h) for x in range(*xs[hz])]
        return [(x, y) for y in range(*ys[v]) for x in range(*xs[hz])]

    def place_of(self, words: list) -> tuple[list, list]:
        """(squares the words name, the words left over). An empty list of squares means "anywhere"."""
        w = [WORDS.get(x.lower(), x.lower()) for x in words]
        rest = list(w)

        def take(*idx):
            for i in sorted(idx, reverse=True):
                rest.pop(i)

        for i, x in enumerate(w):
            nxt = w[i + 1] if i + 1 < len(w) else ""
            if x == "at":
                cells = [c for c in (parse_cell(t.strip(",")) for t in w[i + 1:]) if c]
                take(*range(i, len(w)))
                return [c for c in cells if self.inside(*c)], rest
            if x in ("in", "inside", "near", "by", "around", "outside") and nxt in self.buildings:
                b = self.buildings[nxt]
                x0, y0, bw, bh = b["rect"]
                door = i + 2 < len(w) and w[i + 2] == "door"
                take(*([i, i + 1, i + 2] if door else [i, i + 1]))
                if x in ("in", "inside"):
                    k = 1 if b.get("thick") else 0
                    return [(xx, yy) for yy in range(y0 + k, y0 + bh - k) for xx in range(x0 + k, x0 + bw - k)], rest
                if door and b["out"]:
                    ox, oy = b["out"]
                    return [(xx, yy) for yy in range(oy - 1, oy + 2) for xx in range(ox - 1, ox + 2)
                            if self.inside(xx, yy) and (xx, yy) != (ox, oy)
                            and not (x0 <= xx < x0 + bw and y0 <= yy < y0 + bh)], rest
                return [(xx, yy) for yy in range(y0 - 2, y0 + bh + 2) for xx in range(x0 - 2, x0 + bw + 2)
                        if self.inside(xx, yy) and not (x0 <= xx < x0 + bw and y0 <= yy < y0 + bh)], rest
            if x in REGIONS:
                if nxt == "edge" and len(x) == 1:
                    take(i, i + 1)
                    band = max(1, min(self.w, self.h) // 6)
                    return [(xx, yy) for yy in range(self.h) for xx in range(self.w)
                            if (x == "w" and xx < band) or (x == "e" and xx >= self.w - band)
                            or (x == "n" and yy < band) or (x == "s" and yy >= self.h - band)], rest
                take(i)
                return self.region(x), rest
            if x in ("scattered", "anywhere", "everywhere", "around"):
                take(i)
                return [], rest
        return [], rest

    def free(self, x, y, walk_only=True):
        if not self.inside(x, y) or (x, y) in self.props or (x, y) in self.keep:
            return False
        if any((t["x"], t["y"]) == (x, y) for t in self.tokens) or (x, y) in self.start:
            return False
        ch = self.g[y][x]
        return ch not in BLOCKS and ch not in "+/~" if walk_only else True

    def pick(self, cells: list, n: int, spread=True) -> list:
        """n free squares out of `cells` (anywhere when empty), chosen by the plan's own dice."""
        if not cells:                                    # "anywhere" means outdoors: indoors only when the plan says so
            indoors = {(xx, yy) for b in self.buildings.values() for yy in range(b["rect"][1], b["rect"][1] + b["rect"][3])
                       for xx in range(b["rect"][0], b["rect"][0] + b["rect"][2])}
            cells = [(x, y) for y in range(self.h) for x in range(self.w) if (x, y) not in indoors]
        pool = [c for c in cells if self.free(*c)]
        self.rng.shuffle(pool)
        out = []
        for c in pool:
            if len(out) >= n:
                break
            if spread and any(abs(c[0] - o[0]) + abs(c[1] - o[1]) < 2 for o in out) and len(pool) > n * 3:
                continue
            out.append(c)
        return out

    # ── features ─────────────────────────────────────────────────────────────
    def building(self, v: str):
        w = v.split()
        if not w:
            return
        name = w[0].lower()
        m = re.search(r"(\d+)\s*[x×]\s*(\d+)", v)
        bw, bh = (int(m.group(1)), int(m.group(2))) if m else (6, 5)
        thick = "thick" in w                              # the old way: walls that fill whole squares
        bw, bh = max(3 if thick else 2, min(self.w - 2, bw)), max(3 if thick else 2, min(self.h - 2, bh))
        cells, _ = self.place_of([t for t in w[1:] if not re.match(r"\d+[x×]\d+", t)])
        cells = cells or self.region("center")
        cx = sum(c[0] for c in cells) / len(cells)
        cy = sum(c[1] for c in cells) / len(cells)
        x0 = int(max(0, min(self.w - bw, round(cx - bw / 2 + 0.01))))
        y0 = int(max(0, min(self.h - bh, round(cy - bh / 2 + 0.01))))
        fl = next((GROUND[t] for t in w if t in ("wood", "stone", "floor")), "_")
        for yy in range(y0, y0 + bh):
            for xx in range(x0, x0 + bw):
                edge = xx in (x0, x0 + bw - 1) or yy in (y0, y0 + bh - 1)
                self.g[yy][xx] = "#" if edge and thick else fl
                self.props.pop((xx, yy), None)
                if not thick:                                # a wall on each outside line of the footprint
                    if yy == y0: self.eh[yy][xx] = "#"
                    if yy == y0 + bh - 1: self.eh[yy + 1][xx] = "#"
                    if xx == x0: self.ev[yy][xx] = "#"
                    if xx == x0 + bw - 1: self.ev[yy][xx + 1] = "#"
        side = ""
        if "door" in w and w.index("door") + 1 < len(w):
            side = WORDS.get(w[w.index("door") + 1].lower(), w[w.index("door") + 1].lower())[:1]
        if side not in ("n", "s", "e", "w"):             # by default the door faces the middle of the map
            dx, dy = self.w / 2 - (x0 + bw / 2), self.h / 2 - (y0 + bh / 2)
            side = ("e" if dx > 0 else "w") if abs(dx) > abs(dy) else ("s" if dy > 0 else "n")
        door, out = {"n": ((x0 + bw // 2, y0), (x0 + bw // 2, y0 - 1)), "s": ((x0 + bw // 2, y0 + bh - 1), (x0 + bw // 2, y0 + bh)),
                     "w": ((x0, y0 + bh // 2), (x0 - 1, y0 + bh // 2)), "e": ((x0 + bw - 1, y0 + bh // 2), (x0 + bw, y0 + bh // 2))}[side]
        if not self.inside(*out):                        # the door would open off the map: use the opposite wall
            side = {"n": "s", "s": "n", "e": "w", "w": "e"}[side]
            door, out = {"n": ((x0 + bw // 2, y0), (x0 + bw // 2, y0 - 1)), "s": ((x0 + bw // 2, y0 + bh - 1), (x0 + bw // 2, y0 + bh)),
                         "w": ((x0, y0 + bh // 2), (x0 - 1, y0 + bh // 2)), "e": ((x0 + bw - 1, y0 + bh // 2), (x0 + bw, y0 + bh // 2))}[side]
        if thick:
            self.g[door[1]][door[0]] = "+"
        else:
            self.set_edge(door[0], door[1], side, "+")
        if self.g[out[1]][out[0]] in BLOCKS or self.g[out[1]][out[0]] == "~":
            self.g[out[1]][out[0]] = self.ground
        self.keep.update((door, out))
        if "ruined" in w or "ruin" in w:                 # gaps where the wall has fallen, never a corner
            walls = [(xx, yy) for yy in range(y0, y0 + bh) for xx in range(x0, x0 + bw)
                     if self.g[yy][xx] == "#" and not (xx in (x0, x0 + bw - 1) and yy in (y0, y0 + bh - 1))]
            for c in (self.rng.sample(walls, max(1, len(walls) // 5)) if walls else []):
                self.g[c[1]][c[0]] = "r"
            if not thick:                                # fallen stretches of the outline, with rubble lying inside
                rim = [(xx, yy, sd) for yy in range(y0, y0 + bh) for xx in range(x0, x0 + bw)
                       for sd, on in (("n", yy == y0), ("s", yy == y0 + bh - 1), ("w", xx == x0), ("e", xx == x0 + bw - 1))
                       if on and (xx, yy) != door]
                for xx, yy, sd in self.rng.sample(rim, max(1, len(rim) // 6)):
                    self.set_edge(xx, yy, sd, ".")
                    if (xx, yy) not in self.keep:
                        self.g[yy][xx] = "r"
        self.buildings[name] = {"rect": (x0, y0, bw, bh), "door": door, "out": out, "thick": thick, "side": side}
        self.notes.append(f"{name}: {cell_name(x0, y0)}–{cell_name(x0 + bw - 1, y0 + bh - 1)}, door at {cell_name(*door)}")

    def band(self, v: str, kind: str):
        """A river or a road right across the map."""
        w = v.lower().split()
        ns = not (w[:1] and WORDS.get(w[0], w[0]) in ("w", "e"))
        length, across = (self.h, self.w) if ns else (self.w, self.h)
        at = across // 2
        if "at" in w and w.index("at") + 1 < len(w):
            t = w[w.index("at") + 1]
            at = (ord(t[0].upper()) - 65) if t[0].isalpha() and ns else (int(re.sub(r"\D", "", t) or 1) - 1)
        width = 1
        if "width" in w and w.index("width") + 1 < len(w) and w[w.index("width") + 1].isdigit():
            width = max(1, min(4, int(w[w.index("width") + 1])))
        at = max(0, min(across - width, at))
        pos, cells = at, []
        for i in range(length):
            if kind == "river" and i and self.rng.random() < 0.35:       # a river wanders, a road does not
                pos = max(0, min(across - width, max(at - 2, min(at + 2, pos + self.rng.choice((-1, 1))))))
            for k in range(width):
                x, y = (pos + k, i) if ns else (i, pos + k)
                if self.g[y][x] in "#+_=" and any(b["rect"][0] <= x < b["rect"][0] + b["rect"][2] and
                                                  b["rect"][1] <= y < b["rect"][1] + b["rect"][3] for b in self.buildings.values()):
                    continue                             # never through a building
                deep = kind == "river" and width >= 3 and 0 < k < width - 1
                wet = self.g[y][x] in "~D="
                self.g[y][x] = ("D" if deep else "~") if kind == "river" else ("=" if wet else ",")   # a road bridges water
                self.props.pop((x, y), None)
                cells.append((x, y, i))
                if kind == "road":
                    self.keep.add((x, y))
        if kind == "river":
            how = "bridge" if "bridge" in w else "ford" if "ford" in w else ("bridge" if width >= 3 else "")
            if how:
                j = length // 2
                key = how if how in w else ""
                if key and w.index(key) + 2 < len(w) and w[w.index(key) + 1] == "at":
                    t = w[w.index(key) + 2]
                    j = (int(re.sub(r"\D", "", t) or 1) - 1) if ns else (ord(t[0].upper()) - 65 if t[0].isalpha() else j)
                j = max(0, min(length - 1, j))
                for x, y, i in cells:
                    if i == j:
                        self.g[y][x] = "=" if how == "bridge" else "~"
                        self.keep.add((x, y))
                self.notes.append(f"river crossing ({how}) at {'row ' + str(j + 1) if ns else 'column ' + COLS[j]}")

    def pond(self, v: str):
        w = v.split()
        cells, rest = self.place_of(w)
        cells = cells or self.region("center")
        r = next((int(t) for t in rest if t.isdigit()), 2)
        cx, cy = self.rng.choice([c for c in cells if self.free(*c)] or cells)
        for yy in range(cy - r, cy + r + 1):
            for xx in range(cx - r, cx + r + 1):
                d = ((xx - cx) ** 2 + (yy - cy) ** 2) ** 0.5
                if self.inside(xx, yy) and d <= r + 0.3 and self.g[yy][xx] not in "#+_=" and (xx, yy) not in self.keep:
                    self.g[yy][xx] = "D" if d < r - 1 else "~"

    def ledge(self, v: str):
        w = v.lower().split()
        m = re.search(r"(\d+)\s*[x×]\s*(\d+)", v)
        feet = next((int(w[i + 1]) for i, t in enumerate(w[:-1]) if t == "height" and w[i + 1].isdigit()), 10)
        cells, _ = self.place_of([t for t in w if not re.match(r"\d+[x×]\d+", t)])
        cells = cells or self.region("n")
        if m:
            lw, lh = int(m.group(1)), int(m.group(2))
            x0 = (min(c[0] for c in cells) + max(c[0] for c in cells) + 1 - lw) // 2      # in the middle of the place named
            y0 = (min(c[1] for c in cells) + max(c[1] for c in cells) + 1 - lh) // 2
            cells = [(x, y) for y in range(y0, y0 + lh) for x in range(x0, x0 + lw) if self.inside(x, y)]
        cells = [c for c in cells if self.g[c[1]][c[0]] not in "~D"]      # raised ground, not raised water
        for c in cells:
            self.heights[c] = feet
        if cells:
            self.notes.append(f"ledge {feet} ft: {cell_name(*min(cells))}–{cell_name(*max(cells))}")

    def scatter(self, v: str, what: str):
        """trees / bushes / rubble: a grid character on free squares. `what` is the character."""
        w = v.lower().split()
        cells, rest = self.place_of(w)
        area = len([c for c in (cells or [(x, y) for y in range(self.h) for x in range(self.w)]) if self.free(*c)])
        n = next((int(t) for t in rest if t.isdigit()), None)
        if n is None:
            n = round(area * (0.6 if "dense" in rest else 0.12 if "sparse" in rest else 0.3 if cells else 0.06))
        for x, y in self.pick(cells, n, spread="dense" not in rest):
            self.g[y][x] = what

    def prop(self, v: str):
        w = v.replace(",", " ").split()
        n = int(w[0]) if w and w[0].isdigit() else 1
        w = w[1:] if w and w[0].isdigit() else w
        if not w:
            return
        kind = re.sub(r"s$", "", w[0].lower()) if w[0].lower() not in PROP_KINDS else w[0].lower()
        kind = {"boulder": "rock", "stone": "rock", "box": "crate", "sack": "sacks", "fire": "campfire", "wagon": "cart",
                "column": "pillar", "shelf": "bookcase", "shelve": "bookcase"}.get(kind, kind)
        if kind not in PROP_KINDS:
            self.notes.append(f"unknown prop {w[0]!r}: skipped (kinds: {', '.join(PROP_KINDS)})")
            return
        cells, _ = self.place_of(w[1:])
        exact = "at" in [t.lower() for t in w[1:]]
        got = [c for c in cells if self.inside(*c)][:max(n, len(cells))] if exact else self.pick(cells, n)
        for c in got:
            self.props[c] = kind
            if kind in ("campfire", "brazier"):
                self.lights.append(c)
        if len(got) < n and not exact:
            self.notes.append(f"only room for {len(got)} of {n} {kind}")

    def creature(self, v: str, kind: str):
        head, *extra = [p.strip() for p in v.split(",")]
        w = head.split()
        stop = next((i for i, t in enumerate(w) if t.lower() in ("in", "inside", "near", "by", "at", "around", "outside")
                     or WORDS.get(t.lower(), t.lower()) in REGIONS or re.fullmatch(r"x\d+", t.lower())), len(w))
        name = " ".join(w[:stop]) or kind.title()
        rest = w[stop:]
        n = 1
        if rest and re.fullmatch(r"x\d+", rest[0].lower()):
            n, rest = max(1, min(12, int(rest[0][1:]))), rest[1:]
        cells, _ = self.place_of(rest)
        stats = {}
        for x in extra:
            p = x.split()
            if len(p) == 2 and p[0].lower() in ("hp", "speed") and p[1].isdigit():
                stats[p[0].lower()] = int(p[1])
        got = self.pick(cells, n)
        for i, (x, y) in enumerate(got):
            self.tokens.append({"name": name if n == 1 else f"{name} {i + 1}", "kind": kind, "x": x, "y": y, **stats})
        if len(got) < n:
            self.notes.append(f"only room for {len(got)} of {n} {name}")

    # ── the walk check ───────────────────────────────────────────────────────
    def edge(self, x, y, side):
        rows, (r, c) = (self.eh, (y + (side == "s"), x)) if side in "ns" else (self.ev, (y, x + (side == "e")))
        return rows[r][c] if 0 <= r < len(rows) and 0 <= c < len(rows[r]) else "."

    def set_edge(self, x, y, side, mark):
        rows, (r, c) = (self.eh, (y + (side == "s"), x)) if side in "ns" else (self.ev, (y, x + (side == "e")))
        rows[r][c] = mark

    def walled(self, x, y, nx, ny):
        """A wall on the line stops a step; a door does not, except on a diagonal (as the game counts it)."""
        dx, dy = nx - x, ny - y
        sx, sy = ("e" if dx > 0 else "w"), ("s" if dy > 0 else "n")
        if dx and dy:
            return any(self.edge(a, b, sd) in "#+" for a, b, sd in
                       ((x, y, sx), (x, y, sy), (nx, ny, "w" if dx > 0 else "e"), (nx, ny, "n" if dy > 0 else "s")))
        return self.edge(x, y, sx if dx else sy) == "#"

    def passable(self, x, y):
        return self.g[y][x] not in BLOCKS and self.props.get((x, y)) not in PROP_BLOCKS

    def reachable(self, src: list) -> set:
        seen, todo = set(src), list(src)
        while todo:
            x, y = todo.pop()
            for dx in (-1, 0, 1):
                for dy in (-1, 0, 1):
                    c = (x + dx, y + dy)
                    if c not in seen and self.inside(*c) and self.passable(*c) and not self.walled(x, y, *c):
                        seen.add(c)
                        todo.append(c)
        return seen

    def open_way(self, src: list, dst: tuple):
        """Cut the cheapest way through whatever is between: move a rock, fell a tree, bridge deep water, and only
        if nothing else works, break a wall."""
        price = {"#": 60, "D": 12, "T": 6, " ": 80}
        best, prev = {c: 0 for c in src}, {}
        q = [(0, c) for c in src]
        while q:
            d, c = heapq.heappop(q)
            if c == dst:
                break
            if d > best.get(c, 1e9):
                continue
            for dx, dy in ((1, 0), (-1, 0), (0, 1), (0, -1)):
                n = (c[0] + dx, c[1] + dy)
                if not self.inside(*n):
                    continue
                step = 1 + price.get(self.g[n[1]][n[0]], 0) + (5 if self.props.get(n) in PROP_BLOCKS else 0) \
                    + (60 if self.walled(c[0], c[1], *n) else 0)
                if d + step < best.get(n, 1e9):
                    best[n], prev[n] = d + step, c
                    heapq.heappush(q, (d + step, n))
        c = dst
        while c in prev:
            x, y = c
            if self.props.get(c) in PROP_BLOCKS:
                self.notes.append(f"moved the {self.props.pop(c)} off {cell_name(x, y)} to keep a way through")
            ch = self.g[y][x]
            if ch in price:
                self.g[y][x] = {"#": "+", "D": "=", "T": self.ground, " ": self.ground}[ch]
                self.notes.append(f"{cell_name(x, y)}: " + {"#": "added a door", "D": "bridged the deep water", "T": "cleared a tree",
                                                           " ": "filled a gap"}[ch] + " so everyone can be reached")
            px, py = prev[c]
            if self.walled(px, py, x, y):
                self.set_edge(px, py, {(1, 0): "e", (-1, 0): "w", (0, 1): "s", (0, -1): "n"}[(x - px, y - py)], "+")
                self.notes.append(f"{cell_name(x, y)}: added a door so everyone can be reached")
            c = prev[c]

    # ── build ────────────────────────────────────────────────────────────────
    def build(self) -> dict:
        order = ("building", "river", "road", "pond", "ledge")          # big things first, scatter round them
        for key in order:
            for k, v in self.lines:
                if k == key:
                    {"building": self.building, "pond": self.pond, "ledge": self.ledge,
                     "river": lambda s: self.band(s, "river"), "road": lambda s: self.band(s, "road")}[k](v)
        for k, v in self.lines:                                         # the heroes' squares are kept clear
            if k in ("start", "party_start"):
                cells, _ = self.place_of(v.replace(",", " ").split())
                cells = cells or [c for c in (parse_cell(t) for t in v.replace(",", " ").split()) if c]
                mid = sorted(cells, key=lambda c: (c[0] - sum(x for x, _ in cells) / len(cells)) ** 2 +
                             (c[1] - sum(y for _, y in cells) / len(cells)) ** 2) if cells else []
                self.start = [c for c in mid if self.inside(*c) and self.g[c[1]][c[0]] not in BLOCKS and self.g[c[1]][c[0]] != "~"][:6]
        if not self.start:
            self.start = [c for c in sorted(self.region("sw"), key=lambda c: (c[0], -c[1])) if self.g[c[1]][c[0]] not in BLOCKS][:6]
        self.keep.update(self.start)
        for k, v in self.lines:
            if k in ("enemy", "enemies", "ally", "allies"):
                self.creature(v, "ally" if k.startswith("all") else "enemy")
            elif k in ("prop", "props"):
                self.prop(v)
            elif k in ("light", "lights"):
                cells, _ = self.place_of(v.split())
                got = cells if "at" in v.lower().split() else self.pick(cells, 1)
                self.lights.extend(got)
            elif k == "label":
                c, _, t = v.partition(" ")
                if parse_cell(c):
                    self.labels.append({"cell": c.upper(), "text": t.strip()})
        for k, v in self.lines:
            if k in ("trees", "tree"):
                self.scatter(v, "T")
            elif k in ("bushes", "bush"):
                self.scatter(v, "*")
            elif k == "rubble":
                self.scatter(v, "r")
            elif k == "mud":
                self.scatter(v, "m")
        for k, v in self.lines:                                         # nudges last: they win
            if k == "set":
                w = v.split()
                for t in w[:-1]:
                    c = parse_cell(t)
                    if c and self.inside(*c) and len(w[-1]) == 1:
                        self.g[c[1]][c[0]] = w[-1]
                        self.props.pop(c, None)
            elif k == "clear":
                for t in v.replace(",", " ").split():
                    c = parse_cell(t)
                    if c and self.inside(*c):
                        self.g[c[1]][c[0]] = self.ground
                        self.props.pop(c, None)
        # everyone the fight is about must be reachable on foot from where the heroes start
        goals = [(t["x"], t["y"]) for t in self.tokens] + [b["door"] for b in self.buildings.values()
                                                                  if not b.get("thick") or self.g[b["door"][1]][b["door"][0]] in "+/"]
        for dst in goals:
            if dst not in self.reachable(self.start):
                self.open_way(self.start, dst)
        ok = all(g in self.reachable(self.start) for g in goals)
        self.notes.append("walk check: every creature and every door can be reached from the start squares" if ok
                          else "walk check FAILED: something is still cut off; change the plan")
        return self.map()

    def map(self) -> dict:
        m = {"title": self.title, "mood": self.mood, "grid": ["".join(r) for r in self.g],
             "party_start": [cell_name(*c) for c in self.start], "labels": self.labels,
             "lights": [cell_name(*c) for c in dict.fromkeys(self.lights)][:12],
             "props": [f"{k}@{cell_name(*c)}" for c, k in sorted(self.props.items(), key=lambda i: (i[0][1], i[0][0]))],
             "tokens": [{"name": t["name"], "cell": cell_name(t["x"], t["y"]), "kind": t["kind"],
                         **({"hp": [t["hp"], t["hp"]]} if "hp" in t else {}), **({"speed": t["speed"]} if "speed" in t else {})}
                        for t in self.tokens]}
        if any(ch != "." for r in self.ev + self.eh for ch in r):
            m["edges"] = {"v": ["".join(r) for r in self.ev], "h": ["".join(r) for r in self.eh]}
        if self.heights:
            m["heights"] = ["".join(str(max(0, min(9, self.heights.get((x, y), 0) // 5))) for x in range(self.w))
                            for y in range(self.h)]
        return m

    def picture(self) -> str:
        """The map as text, for the DM's review: terrain, props (o), heroes' start (@), foes (E), friends (A).
        Thin walls are drawn on the lines between squares: | and - for a wall, + for a door."""
        tok = {(t["x"], t["y"]): ("A" if t["kind"] == "ally" else "E") for t in self.tokens}
        out = ["    " + " ".join(COLS[x] for x in range(self.w))]
        thin = any(ch != "." for r in self.ev + self.eh for ch in r)
        hline = lambda y: "    " + " ".join({"#": "-", "+": "+", "/": "/"}.get(self.eh[y][x], " ") for x in range(self.w))
        for y in range(self.h):
            if thin and any(ch != "." for ch in self.eh[y]):
                out.append(hline(y))
            row = ""
            for x in range(self.w):
                c = (x, y)
                row += {"#": "|", "+": "+", "/": "/"}.get(self.ev[y][x], " ") if x else ""
                row += tok.get(c) or ("@" if c in self.start else "o" if c in self.props else self.g[y][x])
            lead = {"#": "|", "+": "+", "/": "/"}.get(self.ev[y][0], " ")
            out.append(f"{y + 1:>3}{lead}" + row + {"#": "|", "+": "+", "/": "/"}.get(self.ev[y][self.w], ""))
        if thin and any(ch != "." for ch in self.eh[self.h]):
            out.append(hline(self.h))
        out.append("Key: @ heroes start · E enemy · A ally · o prop · | - thin wall · # thick wall · + door · T tree · * bush · ~ water · D deep · "
                   "= wood/bridge · , road · r rubble · _ floor")
        if self.props:
            by = {}
            for c, k in sorted(self.props.items(), key=lambda i: (i[0][1], i[0][0])):
                by.setdefault(k, []).append(cell_name(*c))
            out.append("Props: " + "; ".join(f"{k} {' '.join(v)}" for k, v in by.items()))
        if self.tokens:
            out.append("Creatures: " + ", ".join(f"{t['name']} {cell_name(t['x'], t['y'])}" for t in self.tokens))
        out.extend("· " + n for n in self.notes)
        return "\n".join(out)


def build(text: str) -> tuple[dict, str]:
    """(the map, its text picture with the builder's notes)."""
    lay = Layout(text)
    m = lay.build()
    return m, lay.picture()
