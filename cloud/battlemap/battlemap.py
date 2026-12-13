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
  * Undo puts the hero back where the turn started, with full movement.
  * the DM (bmap.py with the LAN token) moves enemies — the same rules apply
    unless the DM passes force.
"""

from __future__ import annotations

import heapq
import json
import os
import queue
import re
import threading
import time
from typing import Callable, Optional

from flask import Response, jsonify, render_template, request, send_from_directory

# ── terrain ──────────────────────────────────────────────────────────────────
# cost: feet per square to ENTER (None = cannot enter)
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
    "wall":   {"cost": None, "color": "#2b2520"},
    "tree":   {"cost": None, "color": "#1f3d1a"},
    "void":   {"cost": None, "color": "#000000"},
}
DEFAULT_LEGEND = {
    ".": "grass", "_": "floor", "=": "wood", ":": "stone", ",": "street",
    "s": "sand", "m": "mud", "~": "water", "^": "roof", "*": "bush",
    "r": "rubble", "D": "deep", "#": "wall", "T": "tree", " ": "void",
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


class Battlemap:
    def __init__(self, state_file: str, maps_dir: str,
                 get_turn: Callable[[], tuple[Optional[str], Optional[int]]]):
        self.state_file = state_file
        self.maps_dir = maps_dir
        self.get_turn = get_turn
        self.lock = threading.RLock()
        self.clients: list[queue.Queue] = []
        self.clients_lock = threading.Lock()
        self.on_pc_moved: Optional[Callable[[str], None]] = None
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

    def enter_cost(self, x: int, y: int) -> Optional[int]:
        return TERRAIN.get(self.terrain_at(x, y), TERRAIN["grass"])["cost"]

    def turn_key(self) -> tuple[str, Optional[str], Optional[int]]:
        cur, rnd = self.get_turn()
        if cur:
            # Count every change of "whose turn" ourselves — push_stats --turn-current
            # often omits the round, so (round, name) alone can repeat.
            mark = f"{rnd}|{cur.lower()}"
            if self.s.get("last_turn") != mark:
                self.s["last_turn"] = mark
                self.s["turn_seq"] = int(self.s.get("turn_seq", 0)) + 1
                self._save()
            return f"t{self.s['turn_seq']}|{cur.lower()}", cur, rnd
        return f"free{self.s.get('free_epoch', 0)}", None, None

    def turn_rec(self, t: dict) -> dict:
        """Movement record for this token's current turn (resets when the turn changes)."""
        key, _, _ = self.turn_key()
        rec = self.s["turns"].get(t["id"])
        if not rec or rec.get("key") != key:
            rec = {"key": key, "start": [t["x"], t["y"]], "spent": 0, "dash": False}
            self.s["turns"][t["id"]] = rec
        return rec

    def budget(self, t: dict) -> int:
        rec = self.turn_rec(t)
        speed = int(t.get("speed", 30))
        return max(0, speed * (2 if rec.get("dash") else 1) - int(rec.get("spent", 0)))

    def side(self, t: dict) -> str:
        return "enemy" if t["kind"] == "enemy" else "party"

    def reach(self, t: dict, limit: int) -> dict[tuple[int, int], int]:
        """Dijkstra: every square this token can end on within `limit` feet → cost."""
        m = self.s["map"]
        if not m:
            return {}
        occupied = {(o["x"], o["y"]): o for o in self.s["tokens"]
                    if o["id"] != t["id"] and not o.get("hidden")}
        start = (t["x"], t["y"])
        best = {start: 0}
        pq = [(0, start)]
        while pq:
            d, (x, y) = heapq.heappop(pq)
            if d > best.get((x, y), 1 << 30):
                continue
            for dx in (-1, 0, 1):
                for dy in (-1, 0, 1):
                    if not dx and not dy:
                        continue
                    nx, ny = x + dx, y + dy
                    c = self.enter_cost(nx, ny)
                    if c is None:
                        continue
                    if dx and dy and self.enter_cost(x + dx, y) is None and self.enter_cost(x, y + dy) is None:
                        continue      # no squeezing between two walls
                    o = occupied.get((nx, ny))
                    if o and not o.get("down") and self.side(o) != self.side(t):
                        continue      # can't walk through an enemy
                    nd = d + c
                    if nd <= limit and nd < best.get((nx, ny), 1 << 30):
                        best[(nx, ny)] = nd
                        heapq.heappush(pq, (nd, (nx, ny)))
        # can't END on an occupied square
        return {p: c for p, c in best.items() if p == start or p not in occupied}

    # ── public snapshot ──────────────────────────────────────────────────────
    def snapshot(self) -> dict:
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
                toks.append(d)
            m = self.s["map"]
            return {"active": bool(self.s["active"] and m), "map": m, "tokens": toks,
                    "turn": cur, "round": rnd, "rev": self.s["rev"],
                    "log": self.s["log"][-6:]}

    def broadcast(self) -> None:
        snap = self.snapshot()
        with self.clients_lock:
            for q in list(self.clients):
                try:
                    q.put_nowait(snap)
                except queue.Full:
                    self.clients.remove(q)

    def _changed(self, note: Optional[str] = None) -> None:
        self.s["rev"] += 1
        if note:
            self.s["log"] = (self.s["log"] + [note])[-30:]
        self._save()
        self.broadcast()

    # ── moves ────────────────────────────────────────────────────────────────
    def move(self, t: dict, x: int, y: int, *, who: str, force: bool = False) -> tuple[bool, str]:
        with self.lock:
            if (x, y) == (t["x"], t["y"]):
                return False, "Already there."
            if t.get("down") and not force:
                return False, f"{t['name']} is down and can't move."
            rec = self.turn_rec(t)
            left = self.budget(t)
            if force:
                cost = 0
                occ = any(o["x"] == x and o["y"] == y and o["id"] != t["id"] and not o.get("hidden")
                          for o in self.s["tokens"])
                if self.enter_cost(x, y) is None or occ:
                    return False, f"{cell_name(x, y)} is blocked or taken."
            else:
                r = self.reach(t, left)
                if (x, y) not in r:
                    full = self.reach(t, 10_000)
                    if (x, y) in full:
                        return False, (f"Too far — {cell_name(x, y)} needs {full[(x, y)]} ft, "
                                       f"{t['name']} has {left} ft left.")
                    return False, f"{t['name']} can't get to {cell_name(x, y)} (blocked or taken)."
                cost = r[(x, y)]
            frm = cell_name(t["x"], t["y"])
            t["x"], t["y"] = x, y
            rec["spent"] = int(rec.get("spent", 0)) + cost
            left = self.budget(t)
            note = f"{t['name']} {frm}→{cell_name(x, y)}" + (f" ({cost} ft, {left} left)" if not force else " (DM)")
            self._changed(note)
            if t["kind"] == "pc" and self.on_pc_moved:
                try:
                    self.on_pc_moved(t["name"])
                except Exception:
                    pass
            return True, note

    def undo(self, t: dict) -> tuple[bool, str]:
        with self.lock:
            rec = self.turn_rec(t)
            sx, sy = rec["start"]
            if (sx, sy) == (t["x"], t["y"]) and not rec.get("spent"):
                return False, "Nothing to undo."
            if any(o["x"] == sx and o["y"] == sy and o["id"] != t["id"] for o in self.s["tokens"]):
                return False, "Someone is standing in the starting square."
            t["x"], t["y"] = sx, sy
            rec["spent"] = 0
            self._changed(f"{t['name']} went back to {cell_name(sx, sy)}")
            if t["kind"] == "pc" and self.on_pc_moved:
                try:
                    self.on_pc_moved(t["name"])
                except Exception:
                    pass
            return True, "Back to the start of the turn."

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
            if rec.get("spent"):
                return f" [map: moved {cell_name(*rec['start'])}→{here}, {self.budget(t)} ft left]"
            return f" [map: at {here}]"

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
             "terrain": {k: v["color"] for k, v in TERRAIN.items()},
             "costs": {k: v["cost"] for k, v in TERRAIN.items()}}
        with self.lock:
            self.s["map"] = m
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
                    self.place(tk["name"], c[0], c[1], kind=tk.get("kind", "enemy"),
                               speed=tk.get("speed"), label=tk.get("label"), quiet=True)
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

    def _err(msg, code=400):
        return jsonify({"ok": False, "error": msg}), code

    @app.route("/map")
    def bm_page():
        return render_template("battlemap.html", lan_token="")   # players use the token from joining

    @app.route("/map/state")
    def bm_state():
        return jsonify(bm.snapshot())

    @app.route("/map/img/<path:fn>")
    def bm_img(fn):
        return send_from_directory(maps_dir, fn)

    @app.route("/map/stream")
    def bm_stream():
        q: queue.Queue = queue.Queue(maxsize=64)
        with bm.clients_lock:
            bm.clients.append(q)
        q.put_nowait(bm.snapshot())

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

    def _player_check(data):
        """Return (token, error-response). Enforces whose hero and whose turn."""
        t = bm.token(str(data.get("token", "")))
        if not t:
            return None, _err("No such token.", 404)
        if t["kind"] != "pc":
            return None, _err("Only the DM moves monsters and friends.", 403)
        ch = str(data.get("character", "") or "").strip()
        if ch and ch.lower() not in ("everybody", "party", "player") and ch.lower() != t["name"].lower():
            return None, _err(f"This tablet plays {ch}, not {t['name']}.", 403)
        _, cur, _ = bm.turn_key()
        if cur and cur.lower() != t["name"].lower():
            return None, _err(f"It's {cur}'s turn — wait for {t['name']}'s turn.", 409)
        return t, None

    @app.route("/map/reach")
    def bm_reach():
        with bm.lock:
            t = bm.token(request.args.get("token", ""))
            if not t:
                return _err("No such token.", 404)
            r = bm.reach(t, bm.budget(t))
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

    @app.after_request
    def _bm_after(resp):
        # A turn change (/stats) changes who may move and how far — refresh maps.
        if request.path == "/stats" and request.method == "POST":
            try:
                bm.broadcast()
            except Exception:
                pass
        return resp

    return bm
