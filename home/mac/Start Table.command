#!/usr/bin/env bash
# Runs the whole table on this Mac. Leave the window open while you play; Ctrl-C stops it.
KIT="$(cd "$(dirname "$0")/.." && pwd)"
VENV="$HOME/.dnd-table-venv"
export PATH="$VENV/bin:$HOME/.local/bin:/opt/homebrew/bin:/usr/local/bin:$PATH" PYTHONUTF8=1
unset ANTHROPIC_API_KEY            # the DM uses your Claude sign-in
[ -x "$VENV/bin/python3" ] || { echo "Run this first:  bash \"$KIT/mac/mac-setup.sh\""; exit 1; }
export SSL_CERT_FILE="$(python3 -c 'import certifi; print(certifi.where())')"
D="$(ls -d "$HOME"/.claude/plugins/cache/neural-initiative/dm/*/skills/dnd/display 2>/dev/null | sort -V | tail -1)"
[ -n "$D" ] || { echo "The dm plugin is missing. Run mac-setup.sh again."; exit 1; }
python3 "$KIT/patch_display.py" >/tmp/dnd-patch.$$ 2>&1 || cat /tmp/dnd-patch.$$
rm -f /tmp/dnd-patch.$$
RT="$HOME/.claude/dnd/.runtime"; mkdir -p "$RT"; chmod 700 "$RT"
IP="$(ipconfig getifaddr en0 2>/dev/null || ipconfig getifaddr en1 2>/dev/null || hostname -I 2>/dev/null | awk '{print $1}')"
# A certificate for wherever this Mac is now (used by the talk button on other devices).
if [ ! -f "$RT/cert.pem" ] || [ "$(cat "$RT/cert.ip" 2>/dev/null)" != "$IP" ]; then
  openssl req -x509 -newkey rsa:2048 -keyout "$RT/key.pem" -out "$RT/cert.pem" -days 800 -nodes \
    -subj "/CN=dnd-table" -addext "subjectAltName=IP:${IP:-127.0.0.1},IP:127.0.0.1,DNS:localhost" 2>/dev/null && chmod 600 "$RT/key.pem" && echo "$IP" > "$RT/cert.ip"
fi
KEEP=""; command -v caffeinate >/dev/null && KEEP="caffeinate -i"
(for i in $(seq 1 40); do sleep .5; curl -s -m2 http://localhost:5080/game >/dev/null && break; done
 echo; echo "  Console on this Mac:   http://localhost:5080/console"
 [ -n "$IP" ] && echo "  TV and iPads:          http://$IP:5080"
 echo "  Leave this window open. Ctrl-C stops the game."
 command -v open >/dev/null && open http://localhost:5080/console) &
cd "$D" && exec $KEEP python3 dnd-display-app.py --lan --tls > "$D/app.log" 2>&1
