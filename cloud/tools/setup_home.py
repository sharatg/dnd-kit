#!/usr/bin/env python3
"""Make (or refresh) this distribution's own home: plugin copy, patches, loopback-only ports.
usage: setup_home.py <home-folder>      Never touches ~/.claude or the family table."""
import os, shutil, subprocess, sys
K = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
H = os.path.abspath(sys.argv[1])
real = os.path.realpath(os.path.expanduser("~"))
if os.path.realpath(H) == real and os.path.exists(os.path.join(real, "Downloads/dnd-kit")):
    sys.exit("refused: that is the family table's home")
P = os.path.join(H, ".claude/plugins/cache/neural-initiative/dm/2.7.0")
if os.path.exists(P):
    shutil.rmtree(P)
shutil.copytree(os.path.join(K, "dm-plugin"), P)
for d in (".claude/dnd/campaigns", ".claude/dnd/characters", ".claude/dnd/modules", ".config/claude-dnd", ".local/state/dnd-table"):
    os.makedirs(os.path.join(H, d), mode=0o700, exist_ok=True)
env = dict(os.environ, HOME=H)
subprocess.run([sys.executable, os.path.join(K, "patch_display.py")], env=env, check=True)
D = os.path.join(P, "skills/dnd/display")
APP = os.path.join(D, "dnd-display-app.py")


def sub(path, *prs):
    s = open(path, encoding="utf-8").read()
    for a, b in prs:
        if a not in s:
            sys.exit(f"could not patch {os.path.basename(path)}: {a!r}")
        s = s.replace(a, b)
    open(path, "w", encoding="utf-8").write(s)


sub(APP, ('host = "0.0.0.0" if _LAN_MODE else "localhost"', 'host = "127.0.0.1"   # DND-CLOUD: never reachable from outside'),
    ("app.run(host=host, port=5001,", "app.run(host=host, port=5101,"), ("_RATE_MAX    = 20", "_RATE_MAX    = 100000   # DND-CLOUD: the gateway limits people"),
    ("CORS(app)", "pass   # DND-CLOUD: no cross-site access"))
# The dice, bonus and advantage come from what the DM asked for, never from the player's device.
sub(APP, ('    if not _gate_ok:\n        return jsonify({"error": "no roll requested"}), 409\n',
          '    if not _gate_ok:\n        return jsonify({"error": "no roll requested"}), 409\n'
          '    _asked = (_pe or _ar or {}).get("meta") or {}   # DND-CLOUD\n'
          '    spec, modifier, adv = _asked.get("spec", spec), _asked.get("modifier", modifier), _asked.get("advantage", adv)\n'
          '    _insp = app.config.setdefault("DND_INSPIRED", {}).pop(character.lower(), 0)   # DND-CLOUD: Inspiration spent first\n'
          '    if _insp and _time.time() - _insp < 900 and spec == "1d20":\n'
          '        adv = {"disadvantage": "normal", "normal": "advantage"}.get(adv, adv)\n'),
    ('    _gate_ok = False\n    if req_id:', '    _gate_ok, _pe, _ar = False, None, None\n    if req_id:'),
    ('_DNDMODS_ANY_ROLLS[request_id] = {"t": _time.time(), "rolled": set()}',
     '_DNDMODS_ANY_ROLLS[request_id] = {"t": _time.time(), "rolled": set(), "meta": {"spec": spec, "modifier": modifier, "advantage": adv}}'))
# Asking again for the same hero's roll replaces the first request, so nobody has to roll twice.
sub(APP, ("    if trackable:\n        with _dice_pending_lock:\n", "    if trackable:\n        with _dice_pending_lock:\n"
          "            for _old in [k for k, e in _dice_pending.items() if e[\"chars\"] & set(trackable) and e[\"meta\"].get(\"label\") == label]:   # DND-CLOUD\n"
          "                _dice_pending.pop(_old, None)\n"))
for f in os.listdir(D):
    p = os.path.join(D, f)
    if f.endswith(".py"):
        s = open(p, encoding="utf-8").read()
        for a in ("localhost:5001", "127.0.0.1:5001"):
            s = s.replace(a, a.replace("5001", "5101"))
        open(p, "w", encoding="utf-8").write(s)
print("ready:", H)
