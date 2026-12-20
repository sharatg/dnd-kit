#!/usr/bin/env python3
"""The party's knowledge base: what the heroes have learned, kept per campaign and shown in the players' Lore tab.

The DM adds to it as the story goes, only ever with what the party has seen, heard or been told:

    python3 lore.py <campaign folder> <<'EOF'
    ## Person: Captain Ilsa Varn
    Commander of the river watch at Thornford. Gruff, fair, owes the party a favour after the bridge fight.
    ## Place: Thornford
    A walled market town on the Silverrun. The bridge was burned by raiders.
    ## Event: The bridge at Thornford
    The party held the burning bridge against the raiders and saved the ferry folk.
    EOF

Kinds: Person, Place, Faction, Creature, Item, Lore (customs, history, magic, rumours), Event.
A Person/Place/... block is the whole of what the party now knows about it: it replaces the entry's text,
so each entry grows by being rewritten. An Event is added to the chronicle, in order. "## Forget: Name"
removes an entry made by mistake. The file is <campaign folder>/lore.json.
"""
import contextlib
import fcntl
import json
import os
import re
import sys
import time

KINDS = {"person": "Person", "people": "Person", "npc": "Person", "character": "Person",
         "place": "Place", "location": "Place", "faction": "Faction", "group": "Faction", "organization": "Faction",
         "creature": "Creature", "monster": "Creature", "beast": "Creature", "item": "Item", "object": "Item",
         "lore": "Lore", "history": "Lore", "rumour": "Lore", "rumor": "Lore", "event": "Event"}
MAX_TEXT, MAX_NAME, MAX_ENTRIES, MAX_EVENTS = 2000, 80, 500, 1000
FILE = "lore.json"


def key_of(name: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", name.lower()).strip()


def empty() -> dict:
    return {"rev": 0, "updated": 0, "entries": {}, "chronicle": []}


def load(camp_dir) -> dict:
    """The knowledge base of one campaign folder (empty if there is none yet)."""
    try:
        with open(os.path.join(str(camp_dir), FILE), encoding="utf-8") as f:
            d = json.load(f)
        if isinstance(d, dict) and isinstance(d.get("entries"), dict) and isinstance(d.get("chronicle"), list):
            return d
    except (OSError, ValueError):
        pass
    return empty()


def parse(text: str) -> list:
    """'## Kind: Name' blocks -> [(kind, name, body)]. Kind 'Forget' removes. Unknown kinds become Lore."""
    out, cur = [], None
    for line in text.splitlines():
        m = re.match(r"^\s*#{2,3}\s*([A-Za-z]+)\s*:\s*(.+?)\s*$", line)
        if m:
            if cur:
                out.append(cur)
            k = m.group(1).lower()
            cur = ["Forget" if k == "forget" else KINDS.get(k, "Lore"), m.group(2)[:MAX_NAME], []]
        elif cur is not None:
            cur[2].append(line)
    if cur:
        out.append(cur)
    return [(k, n, "\n".join(b).strip()[:MAX_TEXT]) for k, n, b in out]


@contextlib.contextmanager
def _locked(path):
    with open(path + ".lock", "a") as lk:
        fcntl.flock(lk, fcntl.LOCK_EX)
        try:
            yield
        finally:
            fcntl.flock(lk, fcntl.LOCK_UN)


def apply(camp_dir, blocks: list, now=None) -> list:
    """Add the blocks to the campaign's knowledge base. Returns one line per change."""
    now = round(now or time.time())
    path, msgs = os.path.join(str(camp_dir), FILE), []
    with _locked(path):
        d = load(camp_dir)
        ents = d["entries"]
        for kind, name, body in blocks:
            k = key_of(name)
            if not k:
                continue
            if kind == "Forget":
                msgs.append(f"forgot {name}" if ents.pop(k, None) else f"nothing called {name} to forget")
            elif kind == "Event":
                if body or name:
                    d["chronicle"].append({"at": now, "title": name, "text": body})
                    d["chronicle"] = d["chronicle"][-MAX_EVENTS:]
                    msgs.append(f"chronicle: {name}")
            elif not body:
                msgs.append(f"skipped {name}: no text")
            else:
                old = ents.get(k)
                if old is None and len(ents) >= MAX_ENTRIES:
                    msgs.append(f"skipped {name}: the knowledge base is full")
                    continue
                ents[k] = {"kind": kind, "name": name, "text": body, "first": (old or {}).get("first", now), "updated": now}
                msgs.append(("updated " if old else "added ") + f"{kind.lower()} {name}")
        d["rev"] = int(d.get("rev", 0)) + 1
        d["updated"] = now
        tmp = path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(d, f, ensure_ascii=False, indent=1)
        os.chmod(tmp, 0o660)
        os.replace(tmp, path)
    return msgs


def public(d: dict) -> dict:
    """What the players' screens get: entries sorted by name, the chronicle in order."""
    ents = sorted((e for e in d.get("entries", {}).values() if isinstance(e, dict)), key=lambda e: e.get("name", "").lower())
    return {"rev": d.get("rev", 0), "updated": d.get("updated", 0),
            "entries": [{k: e.get(k) for k in ("kind", "name", "text", "first", "updated")} for e in ents],
            "chronicle": [{k: c.get(k) for k in ("at", "title", "text")} for c in d.get("chronicle", []) if isinstance(c, dict)]}


def main() -> int:
    root = os.path.realpath(os.environ.get("DND_CAMPAIGN_ROOT", os.path.expanduser("~/.claude/dnd")))
    if len(sys.argv) != 2:
        print(__doc__)
        return 2
    camp = os.path.realpath(os.path.expanduser(sys.argv[1]))
    if os.path.dirname(camp) != os.path.join(root, "campaigns") or not os.path.isdir(camp):
        sys.exit(f"refused: give the campaign folder, {root}/campaigns/<campaign>")
    blocks = parse(sys.stdin.read())
    if not blocks:
        sys.exit("nothing added: write blocks that start with a line like '## Person: Name'")
    for m in apply(camp, blocks):
        print("ok:", m)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
