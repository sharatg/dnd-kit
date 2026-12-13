#!/usr/bin/env bash
# Try the cloud version on this computer, apart from the family table. usage: run_local.sh start|stop
set -eu
K="$(cd "$(dirname "$0")/.." && pwd)"; H="${DND_CLOUD_HOME:-$HOME/.local/share/dnd-cloud-home}"
case "${1:-start}" in
stop) systemctl --user stop dnd-cloud-gateway dnd-cloud-table 2>/dev/null || true;;
start)
  "$K/.venv/bin/python" "$K/tools/setup_home.py" "$H"
  E=(-E HOME="$H" -E DND_RUNTIME_DIR="$H/.local/state/dnd-table" -E DND_INVITES="$H/.config/claude-dnd/invites.json" -E DND_PUBLIC_ORIGIN="${DND_PUBLIC_ORIGIN:-http://localhost:5180}" -E DND_PUBLIC_HOST=localhost:5180 -E DND_HTTP_TOO=0 -E PYTHONUNBUFFERED=1 -E PATH="$K/.venv/bin:${DND_EXTRA_PATH:-}$PATH" ${ELEVENLABS_URL:+-E ELEVENLABS_URL=$ELEVENLABS_URL} ${DND_GATHER_SECS:+-E DND_GATHER_SECS=$DND_GATHER_SECS})
  D="$H/.claude/plugins/cache/neural-initiative/dm/2.7.0/skills/dnd/display"
  systemd-run --user -q --collect --unit=dnd-cloud-table "${E[@]}" -p WorkingDirectory="$D" "$K/.venv/bin/python" dnd-display-app.py --lan
  for i in $(seq 1 40); do sleep .5; curl -s -m2 http://127.0.0.1:5101/game >/dev/null && break; done
  systemd-run --user -q --collect --unit=dnd-cloud-gateway "${E[@]}" "$K/.venv/bin/python" "$K/gateway/gateway.py"
  echo "Console http://localhost:5101/console   PIN: $H/.config/claude-dnd/console-pin   Players: http://localhost:5180";;
esac
