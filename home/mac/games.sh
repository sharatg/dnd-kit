#!/usr/bin/env bash
# Carry your games between the garage PC and a Mac. Play a game on one computer at a time.
#   bash mac/games.sh pack              makes ~/Downloads/dnd-games.tgz
#   bash mac/games.sh unpack FILE       installs them here (whatever was here is kept in a backup)
set -euo pipefail
DATA="$HOME/.claude/dnd"; cd "$DATA"
case "${1:-}" in
pack)
  # no .runtime: keys, tokens and device approvals stay on each computer
  tar czf "$HOME/Downloads/dnd-games.tgz" $(for d in campaigns characters maps; do [ -d $d ] && echo $d; done)
  ls -lh "$HOME/Downloads/dnd-games.tgz";;
unpack)
  F="$(cd "$OLDPWD" && cd "$(dirname "$2")" && pwd)/$(basename "$2")"
  if tar tzf "$F" | grep -qvE '^(campaigns|characters|maps)(/|$)|^$' || tar tzf "$F" | grep -q '\.\./'; then echo "That isn't a games file."; exit 1; fi
  B="$HOME/.claude/dnd-backup-$(date +%Y%m%d-%H%M%S)"; mkdir -p "$B"
  for d in campaigns characters maps; do [ -d $d ] && cp -R $d "$B/"; done
  tar xzf "$F"; echo "Installed: $(ls campaigns | tr '\n' ' ')"; echo "Backup of what was here: $B";;
*) sed -n 2,4p "$0";;
esac
