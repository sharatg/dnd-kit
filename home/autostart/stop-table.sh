#!/usr/bin/env bash
# Stop the game display and its certificate server (used by dnd-table.service).
DISPLAY_DIR="$(ls -d "$HOME"/.claude/plugins/cache/neural-initiative/dm/*/skills/dnd/display 2>/dev/null | sort -V | tail -1)"
[ -f "$DISPLAY_DIR/app.pid" ] && kill "$(cat "$DISPLAY_DIR/app.pid")" 2>/dev/null
[ -f "$DISPLAY_DIR/.cert-server.pid" ] && kill "$(cat "$DISPLAY_DIR/.cert-server.pid")" 2>/dev/null
rm -f "$DISPLAY_DIR/app.pid" "$DISPLAY_DIR/.cert-server.pid"
exit 0
