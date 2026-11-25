#!/usr/bin/env bash
# The home folder is encrypted (ecryptfs), so at boot the user services can't be read.
# Run at desktop login, once the home is unlocked: load the services and start them.
systemctl --user daemon-reload
systemctl --user reset-failed dnd-qwen-tts dnd-xtts dnd-table 2>/dev/null
exec systemctl --user start --no-block dnd-qwen-tts dnd-xtts dnd-table
