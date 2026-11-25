#!/usr/bin/env python3
"""Rebuild transcripts of past games from Claude Code's session files. Only reads them.
usage: recover_transcripts.py <claude-projects-folder> <table_game.json> <out-folder>
Writes <out>/<campaign>/log.jsonl + session-NNN.md (a gap over 3 hours starts a new session)."""
import glob, json, os, re, shlex, sys, time
from datetime import datetime
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "table"))
import transcript as tr
src, game, out = sys.argv[1:4]
ids = {v.get("session"): k for k, v in json.load(open(game)).get("host_sessions", {}).items()}
HERE = re.compile(r"send\.py([^\n<]*)<<-?[ \t]*['\"]?(\w+)['\"]?[^\n]*\n((?:(?!\2[ \t]*(?:\n|\Z))[^\n]*\n)*)\2[ \t]*(?=\n|\Z)")
SKIP = ("--tutor", "--dice-request", "--inspiration", "--xp", "--milestone")


def stamp(e):
    try:
        return datetime.fromisoformat(e["timestamp"].replace("Z", "+00:00")).timestamp()
    except (KeyError, ValueError):
        return 0


def flag(args, name):
    try:
        a = shlex.split(args)
    except ValueError:
        return ""
    for i, x in enumerate(a):
        if x == name and i + 1 < len(a):
            return a[i + 1]
        if x.startswith(name + "="):
            return x.split("=", 1)[1]
    return ""


got = {}
for f in glob.glob(os.path.join(src, "*.jsonl")):
    sid, rows, seen, camp, texts, failed, pend = os.path.basename(f)[:-6], [], set(), None, "", set(), []
    for line in open(f, encoding="utf-8"):
        try:
            e = json.loads(line)
        except ValueError:
            continue
        c = (e.get("message") or {}).get("content")
        if e.get("type") == "user":
            for t in ([c] if isinstance(c, str) else [p.get("text", "") for p in c or [] if p.get("type") == "text"]):
                if e.get("isMeta"):
                    continue
                m = re.search(r"\(Table console\).{0,160}?(?:folder name|Load the campaign) ([a-z0-9-]+)", t, re.S)
                camp = camp or (m and m[1])
                if e.get("uuid") in seen:
                    continue
                seen.add(e.get("uuid"))
                for part in re.split(r"\n(?=\[[^\]\n]{1,50}\]: )", t):
                    m = re.match(r"\[([^\]\n]{1,50})\]: (.*)", part, re.S)
                    if m and "(Table console)" not in m[2] and "Table console" not in part and "guidance" not in m[2][:60].lower():
                        rows.append((stamp(e), "player", m[1], re.sub(r"\s*\[map: [^\]]*\]$", "", m[2].strip()), None))
            for p in c if isinstance(c, list) else []:
                if p.get("type") == "tool_result":
                    if p.get("is_error"):
                        failed.add(p.get("tool_use_id"))
                    r = p.get("content"); r = r if isinstance(r, str) else " ".join(x.get("text", "") for x in r or [])
                    for m in re.findall(r"^ROLL: (.+)$", r, re.M):
                        if (p.get("tool_use_id"), m) not in seen:
                            seen.add((p.get("tool_use_id"), m)); rows.append((stamp(e), "dice", "", m, None))
        elif e.get("type") == "assistant":
            for p in c if isinstance(c, list) else []:
                if p.get("type") == "tool_use" and p.get("id") not in seen and "send.py" in json.dumps(p.get("input") or {}):
                    seen.add(p["id"])
                    for args, _, text in HERE.findall(str(p["input"].get("command", ""))):
                        if any(s in args for s in SKIP) or not text.strip() or re.search(r"python3 |host_files|<<|---- replace with", text):
                            continue
                        npc, pl = flag(args, "--npc"), flag(args, "--player") or flag(args, "--action")
                        rows.append((stamp(e), "player" if pl else "npc" if npc else "dice" if "--dice" in args else "dm", pl or npc, text.strip(), p["id"]))
    camp = ids.get(sid) or camp
    if camp and rows:
        got.setdefault(camp, []).extend(r for r in rows if r[4] not in failed)
for camp, rows in sorted(got.items()):
    rows.sort(key=lambda r: r[0]); d = os.path.join(out, camp)
    if os.path.exists(d):
        sys.exit(f"{d} already exists; not overwriting")
    last = said = 0; n = {}
    recent = {}
    for at, kind, who, text, _ in rows:
        key = (kind, who, text)
        if kind == "player" and at - recent.get(key, 0) < 600:
            continue                        # the DM repeating a player's words
        recent[key] = at
        if at - last > 3 * 3600:
            tr._write(d, {"at": at, "kind": "session", "who": "", "text": ""}); n["sessions"] = n.get("sessions", 0) + 1
        last = at
        tr._write(d, {"at": at, "kind": kind, "who": who, "text": text}); n[kind] = n.get(kind, 0) + 1
    size = sum(os.path.getsize(x) for x in glob.glob(d + "/session-*.md"))
    print(f"{camp}: {n}, {size:,} characters (about {size // 4:,} tokens)")
