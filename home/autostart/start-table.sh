#!/usr/bin/env bash
# Boot-time start of the game display (used by dnd-table.service).
# Re-applies the kit's patches (so a dm-plugin update can't undo them), waits for the
# narrator voice, then starts the display in LAN + TLS mode.
set -u
KIT="$HOME/Downloads/dnd-kit"
DISPLAY_DIR="$(ls -d "$HOME"/.claude/plugins/cache/neural-initiative/dm/*/skills/dnd/display 2>/dev/null | sort -V | tail -1)"
[ -n "$DISPLAY_DIR" ] || { echo "dm plugin display folder not found"; exit 1; }
python3 "$KIT/patch_display.py" || echo "warning: patch_display.py reported a problem (check the plugin version)"
URL="$(python3 -c "import json,os;print(json.load(open(os.path.expanduser('~/.config/claude-dnd/tts-backend.json'))).get('url','http://127.0.0.1:5003'))" 2>/dev/null || echo http://127.0.0.1:5003)"
for i in $(seq 1 90); do curl -s -m 2 "$URL/health" >/dev/null && break; sleep 2; done   # up to 3 min for the voice
rm -f "$DISPLAY_DIR/app.pid"
cd "$DISPLAY_DIR" && bash start-display.sh --lan --tls
for i in $(seq 1 30); do curl -s -m 2 http://127.0.0.1:5080/game >/dev/null && exit 0; sleep 1; done
echo "display did not come up"; exit 1
