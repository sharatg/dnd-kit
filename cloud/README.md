# Cloud table (separate from the family table in ~/Downloads/dnd-kit)
Public internet -> Caddy (HTTPS) -> gateway/gateway.py (127.0.0.1:5180) -> table (127.0.0.1:5101).
The console, uploads and DM tools are never public: `ssh -L 5101:127.0.0.1:5101 user@server`, then http://localhost:5101/console (PIN in ~/.config/claude-dnd/console-pin).
Own home: tools/setup_home.py <home>. Try it here: tools/run_local.sh start | stop. Tests: tests/e2e.py <home> (needs the stand-in DM).
Not done: server install (Caddy, users, swap, backups), DM as its own user with no access to the OpenAI key or console token.
