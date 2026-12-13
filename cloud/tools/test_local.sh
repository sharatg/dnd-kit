#!/usr/bin/env bash
# Run the end-to-end tests against a throwaway local table with the stand-in DM. usage: test_local.sh
cd "$(dirname "$0")/.."
H="${DND_CLOUD_HOME:-$HOME/.local/share/dnd-cloud-home}"
tools/run_local.sh stop >/dev/null 2>&1; rm -rf "$H"; .venv/bin/python tools/setup_home.py "$H" | tail -1
C="$H/.claude/dnd/campaigns"; mkdir -p "$C/testcamp/characters" "$C/testcamp/portraits" "$C/secretcamp/portraits" "$H/.claude/dnd/maps"
echo '# Campaign: testcamp' > "$C/testcamp/state.md"; echo '# Campaign: secretcamp' > "$C/secretcamp/state.md"
for n in Ash Bea; do printf '# %s\n' "$n" > "$C/testcamp/characters/$n.md"; done
printf x > "$C/secretcamp/portraits/bob.png"; printf x > "$H/.claude/dnd/maps/secret.png"
.venv/bin/python tests/fake_eleven.py 5199 "$H/fake_eleven.log" & FE=$!
DND_GATHER_SECS=0 ELEVENLABS_URL=http://127.0.0.1:5199 DND_EXTRA_PATH="$PWD/tests/fakebin:" tools/run_local.sh start | tail -1; sleep 5
timeout 500 .venv/bin/python tests/e2e.py "$H"; rc=$?
tools/run_local.sh stop >/dev/null 2>&1; kill $FE 2>/dev/null
exit $rc
