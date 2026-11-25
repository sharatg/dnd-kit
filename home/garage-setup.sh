#!/usr/bin/env bash
# garage-setup.sh — set up the D&D table on the garage PC (Linux or macOS).
#
#   tar xzf dnd-kit.tgz && cd dnd-kit
#   bash garage-setup.sh [--voice MyVoice] [--xtts-dir ~/xtts]
#
# What it does (each step is safe to re-run):
#   1. checks claude + python3, installs the dm plugin from the neural-initiative marketplace
#   2. installs the display's Python deps (flask, flask-cors, numpy, cryptography, pymupdf)
#   3. copies your own saved games from ./dnd (if you put any there) into ~/.claude/dnd
#   4. applies the display mods (your voice backend + 🎤 button) and points the
#      backend at the speech server on this machine (http://127.0.0.1:5002)
#   5. drops xtts_server.py + a start script into your XTTS folder (if --xtts-dir given)
set -euo pipefail
VOICE=""; XTTS_DIR=""
while [ $# -gt 0 ]; do case "$1" in
  --voice) VOICE="$2"; shift 2;; --xtts-dir) XTTS_DIR="$2"; shift 2;; *) echo "unknown arg $1"; exit 1;; esac; done
HERE="$(cd "$(dirname "$0")" && pwd)"

echo "── 1. tools"
command -v python3 >/dev/null || { echo "python3 missing — install Python 3.10+ first"; exit 1; }
if ! command -v claude >/dev/null; then
  echo "Claude Code CLI not found. Install it, sign in once (run: claude), then re-run this script."
  echo "  npm install -g @anthropic-ai/claude-code    # or see https://claude.ai/code"
  exit 1
fi
claude plugin marketplace add neuralinitiative/claude-dnd-skill >/dev/null 2>&1 || true
claude plugin install dm@neural-initiative --scope user 2>&1 | tail -1 || true

echo "── 2. python deps"
python3 -m pip install -q --user flask flask-cors numpy cryptography pymupdf 2>/dev/null \
  || python3 -m pip install -q flask flask-cors numpy cryptography pymupdf

echo "── 3. campaign data → ~/.claude/dnd"
mkdir -p ~/.claude/dnd/campaigns ~/.claude/dnd/characters
# Saved games are not part of the repo. If you put your own in ./dnd, they are copied in.
[ -d "$HERE/dnd/campaigns" ] && cp -R "$HERE/dnd/campaigns/." ~/.claude/dnd/campaigns/
[ -d "$HERE/dnd/characters" ] && cp -R "$HERE/dnd/characters/." ~/.claude/dnd/characters/
[ -f "$HERE/dnd/.name_registry.json" ] && cp "$HERE/dnd/.name_registry.json" ~/.claude/dnd/
echo "   campaigns: $(ls ~/.claude/dnd/campaigns | tr '\n' ' ')"

echo "── 4. display mods"
python3 "$HERE/patch_display.py"
if [ -n "$VOICE" ]; then
  python3 "$HERE/patch_display.py" --configure http://127.0.0.1:5002 --voice "$VOICE"
else
  python3 "$HERE/patch_display.py" --configure http://127.0.0.1:5002
fi

if [ -n "$XTTS_DIR" ]; then
  echo "── 5. speech server → $XTTS_DIR"
  cp "$HERE/xtts_server.py" "$XTTS_DIR/"
  mkdir -p "$XTTS_DIR/voice_samples"
  cat > "$XTTS_DIR/start-xtts.sh" << 'SH'
#!/usr/bin/env bash
cd "$(dirname "$0")"
[ -d venv ] && source venv/bin/activate
export XTTS_VOICES_DIR=voice_samples
exec python3 xtts_server.py
SH
  chmod +x "$XTTS_DIR/start-xtts.sh"
  echo "   put your recording at $XTTS_DIR/voice_samples/${VOICE:-MyVoice}.wav, then: bash $XTTS_DIR/start-xtts.sh"
fi

IP=$(hostname -I 2>/dev/null | awk '{print $1}'); [ -z "$IP" ] && IP=$(ipconfig getifaddr en0 2>/dev/null || echo "<this-pc-ip>")
DISP=$(ls -d ~/.claude/plugins/cache/neural-initiative/dm/*/skills/dnd/display 2>/dev/null | tail -1)
cat << EOT

══════════════════════════════════════════════════════════════
 Done. To play from this machine:
   1. start the speech server (your voice):   bash ${XTTS_DIR:-<xtts folder>}/start-xtts.sh
   2. start Claude Code here:                  claude
   3. in Claude Code:                          /dm:dnd load <your-campaign>
      pick "Display + autorun (LAN)" and "DM rolls everything openly"
   For the iPad 🎤 button the display must be HTTPS. Instead of step 3's
   display choice, start it by hand first (prints the one-time cert steps):
      bash "$DISP/start-display.sh" --lan --tls
   TV: open http://$IP:5001 (or https:// with --tls) in the browser on the TV.
   iPads: same URL + ?view=input&char=Louis
══════════════════════════════════════════════════════════════
EOT
