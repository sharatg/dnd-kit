#!/usr/bin/env bash
# One-time setup on a Mac (safe to re-run). No GPU and no speech models needed.
#   cd dnd-kit && bash mac/mac-setup.sh
set -euo pipefail
KIT="$(cd "$(dirname "$0")/.." && pwd)"
VENV="$HOME/.dnd-table-venv"
say() { printf '\n── %s\n' "$*"; }

say "1. Tools"
export PATH="$HOME/.local/bin:/opt/homebrew/bin:/usr/local/bin:$PATH"
command -v claude >/dev/null || { echo "Claude Code is missing. Install it from https://claude.ai/code, run 'claude' once to sign in, then run this again."; exit 1; }
PY=""
for p in python3.14 python3.13 python3.12 python3.11 python3.10 python3; do
  command -v $p >/dev/null && $p -c 'import sys; sys.exit(sys.version_info < (3,10))' 2>/dev/null && { PY=$(command -v $p); break; }
done
[ -n "$PY" ] || { echo "Python 3.10 or newer is missing. Run: brew install python"; exit 1; }
echo "claude: $(command -v claude)"; echo "python: $PY"

say "2. Python pieces (in $VENV)"
[ -x "$VENV/bin/python3" ] || "$PY" -m venv "$VENV"
"$VENV/bin/python3" -m pip install -q --upgrade pip
"$VENV/bin/python3" -m pip install -q flask flask-cors numpy cryptography pymupdf certifi

say "3. The dm plugin (2.7.0, the version this kit is made for)"
if ! ls -d "$HOME"/.claude/plugins/cache/neural-initiative/dm/*/skills/dnd/display >/dev/null 2>&1; then
  claude plugin marketplace add "$KIT/mac/dm-plugin"
  claude plugin install dm@neural-initiative --scope user
fi
VERS="$(ls "$HOME/.claude/plugins/cache/neural-initiative/dm")"
echo "installed: $VERS"
[ "$VERS" = "2.7.0" ] || echo "NOTE: this kit was made for 2.7.0 only. If step 4 reports a problem, run:
  claude plugin uninstall dm@neural-initiative; claude plugin marketplace remove neural-initiative; rm -rf ~/.claude/plugins/cache/neural-initiative
and then run this script again."

say "4. Table pages"
"$VENV/bin/python3" "$KIT/patch_display.py"

say "5. OpenAI voice as this Mac's default"
mkdir -p "$HOME/.config/claude-dnd" "$HOME/.claude/dnd/campaigns" "$HOME/.claude/dnd/characters" "$HOME/.claude/dnd/.runtime"
chmod 700 "$HOME/.claude/dnd/.runtime"
[ -f "$HOME/.config/claude-dnd/voice-engine.json" ] || echo '{"engine": "openai", "openai_voice": "Cedar"}' > "$HOME/.config/claude-dnd/voice-engine.json"
[ -f "$HOME/.claude/dnd/.runtime/table_game.json" ] || echo '{"voice_engine": "openai", "hear_engine": "openai"}' > "$HOME/.claude/dnd/.runtime/table_game.json"
chmod +x "$KIT"/mac/*.command "$KIT"/mac/*.sh

say "Done"
echo "Start it any time by double-clicking  $KIT/mac/Start Table.command"
echo "Then, in the console, save your OpenAI API key under Pictures (once)."
