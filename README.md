# dnd-kit

A D&D table you run yourself: a TV page, a page for each player, a console for the person
running the game, and Claude as the Dungeon Master.

It is built on the **`dm` plugin 2.7.0** by Neural Initiative
([neuralinitiative/claude-dnd-skill](https://github.com/neuralinitiative/claude-dnd-skill)).
This repo is that plugin plus a set of changes on top of it.

| Folder | What it is | Status |
|---|---|---|
| `home/` | The home-network version: one PC runs everything, the TV and tablets join over Wi-Fi | In use |
| `cloud/` | The internet version: players join from anywhere through a locked-down gateway | Tested locally with a stand-in DM; not yet deployed on a server |

## What changed from the original

The plugin copies in `cloud/dm-plugin` and `home/mac/dm-plugin` are **unmodified** upstream
(commit `2d05100`, version 2.7.0), without its `tests/`, `screenshots/`, `design-mockups/` and
`.github/` folders. Every change is applied at install time by `patch_display.py`, which patches
the installed plugin's display and copies the new files in. It keeps `.orig` backups, can be
re-run after a plugin update, and `--revert` restores the original.

### Patches to the plugin's display (`patch_display.py`)

- **Local narrator voice:** speech can come from your own voice server (XTTS-v2 or Qwen3-TTS)
  instead of Google Gemini, with the voice list read from that server.
- **Narration fixes:** blocks are read one at a time and sentence by sentence, DM narration gets
  its play button, and the TV reads aloud by default behind a "Tap for sound" button.
- **Hold to talk** on the player page, and a **"What can I do?"** panel listing skills, attacks,
  spells and saves from the character sheet.
- **Player links** (`?char=`) really send as that character. A sideways tablet layout was added.
- **Dice:** only rolls the DM asked for are accepted, one per character.
- **TV:** the story keeps scrolling, type speed is remembered, and the map view has a settings bar.
- **HTTPS mode also serves plain HTTP on port 5080**, for TV browsers that can't install a certificate.
- **Certificate server:** the original served the whole runtime folder (keys and tokens included)
  for certificate download; it now serves only the certificate.

### New: the table (`table/`)

A new front end that replaces the plugin's single page (still available at `/classic`).

- `/console`: set up a game (campaign, heroes, tone, content rating, difficulty, dice, voice,
  pictures), start it, see who has joined, send private notes to the DM, end and save. Protected
  by a PIN.
- `/join`, `/tv`, `/play`: join with a 4-digit code, the TV layout, and the player layout.
- **The DM runs by itself** (`host.py`): the console starts Claude Code in the background, one
  headless turn per batch of player moves. It is locked down: it can only run the plugin's own
  Python scripts, read the game folder and the plugin, and save files through `host_files.py`.
  No web access and no connectors.
- **OpenAI voice and hearing** (`openai_voice.py`): `gpt-realtime-2` reads the story and
  `gpt-realtime-whisper` hears the players. Switchable in the console against the local voices.
- **Pictures** (`portrait.py`): character portraits and scene pictures from OpenAI's image model.
- **Voice sync:** the TV shows each piece of story as it is spoken, and tablets follow it.
- **Spending limits:** a per-game cap on OpenAI spend, limits on talk time and moves, and a gate
  (`speech_gate.py`) so the speech endpoint only reads the DM's own recent lines.

### New: battle map (`battlemap/`)

A grid map on the TV and tablets, with a command-line tool for the DM (`bmap.py`) and its rules
(`DM-MAP-RULES.md`).

### New: voice servers (`home/xtts_server.py`, `home/qwen_tts_server.py`)

Two small HTTP servers with the same interface (`/health`, `/voices`, `/tts`), so the display
can switch between them by changing one address.

### New: Mac and iPad (`home/mac/`, `home/ios/`)

Scripts to run the whole table on a MacBook with OpenAI voices (no GPU), and a small iPad app
whose hold-to-talk works on a plain `http://` address.

### New in `cloud/` only

- **Gateway** (`gateway/gateway.py`): the only public door. It refuses everything except a short
  list of player and TV paths. The console, uploads and DM tools are never public; you reach the
  console through an SSH tunnel.
- **Personal invites** (`table/invites.py`): a link per person instead of a shared code, stored
  hashed, with 30-day sessions, a device limit, and revoke.
- **Per-person limits**, origin and host checks, and a server-side dice spec so a player's device
  can't choose its own dice.
- **Transcripts** (`table/transcript.py`): the full story of every game is kept.
- **Claude spend tracking and cap** (`table/claude_spend.py`).
- **Its own home folder and loopback-only ports** (`tools/setup_home.py`), so it never touches a
  home install on the same machine.
- **Tests** (`tests/e2e.py`): end-to-end and break-in checks against a local run, using a
  stand-in for Claude (`tests/fakebin/claude`).

## What you need

### Always

- **Claude Code**, signed in, with the `dm` plugin 2.7.0. The patches are written for 2.7.0 only.
- **Python 3.10 or newer** with `flask`, `flask-cors`, `numpy` and `cryptography`.
  `pymupdf` is needed only to import an adventure from a PDF.
- A browser on the TV and on each player's device.

### OpenAI voice, hearing and pictures (optional)

- An **OpenAI API key** with access to `gpt-realtime-2`, `gpt-realtime-whisper` and
  `chatgpt-image-latest`. This is billed by OpenAI per use.
- Internet access. No GPU is needed.
- The key is typed into the console and saved on the server only (file mode 600). It is never
  sent back to a browser.

### XTTS-v2 voice server (optional, `home/xtts_server.py`)

- An **NVIDIA GPU**. Tested on an RTX 4070 (12 GB). It also runs on CPU, but slowly.
- Its own Python environment: **Python 3.11**, **Coqui `TTS` 0.22.0**, `torch` 2.9, `transformers`
  4.49, `flask`. Coqui TTS 0.22 does not support newer `transformers`, so keep this environment
  separate from the Qwen one.
- The **XTTS-v2 model** (about 1.8 GB), downloaded on first start. It is released under the Coqui
  Public Model License, which is non-commercial.
- A **voice sample**: 10 to 20 seconds of clear speech as `voice_samples/<Name>.wav`. Only clone
  a voice you have the right to use.
- Port **5002**.

### Qwen3-TTS voice server (optional, `home/qwen_tts_server.py`)

- An **NVIDIA GPU with CUDA**. About three times faster than real time on an RTX 4070.
- Its own Python environment: **Python 3.12**, `faster-qwen3-tts` 0.5.4, `qwen-tts` 0.1.1,
  `torch` 2.11 (CUDA build), **`transformers` 5.15.x**, `numpy`, `flask`.
- The **Qwen3-TTS-12Hz-1.7B-Base** model (about 4.3 GB) in the server's folder. Check the model's
  own license before use.
- **Reference clips** in `refs/`: `<name>.wav` plus `<name>.txt` holding its exact transcript.
- Port **5003**.

### Mac (`home/mac/`)

- macOS with Claude Code and Python 3.10+ (`brew install python`). Uses OpenAI for voices.

### iPad app (`home/ios/`)

- A Mac with **Xcode**, an Apple ID, and an iPad on **iPadOS 16 or newer**.
  [XcodeGen](https://github.com/yonaskolb/XcodeGen) is optional.

### Cloud (`cloud/`)

- A Linux server with systemd and about 1 GB of free memory.
- The packages in `cloud/requirements.lock` (adds `aiohttp` for the gateway).
- An HTTPS front such as **Caddy**, and a web address pointing at the server.
- SSH access, which is the only way to the console.

### Ports

| Port | Used by | Reachable from |
|---|---|---|
| 5080 | Home table, plain HTTP | Home network |
| 5001 | Home table, HTTPS | Home network |
| 8080 | Certificate download (home) | Home network |
| 5002 / 5003 | XTTS / Qwen voice servers | Home network |
| 5101 | Cloud table | The server itself only |
| 5180 | Cloud gateway | The server itself only (Caddy forwards 443 to it) |

## Getting started

- **Home:** `bash home/garage-setup.sh`, then see `home/README.md`.
- **Mac:** see `home/mac/README.md`.
- **Cloud, on your own computer:** `cloud/tools/run_local.sh start`, then see `cloud/README.md`.

## Known gaps

- `home/README.md` and `home/DND-START-HERE.md` were written for one household and still mention
  an example campaign that is not in this repo.
- The systemd unit files for starting the home table at power-on are described in
  `home/README.md` but not included.
- `home/autostart/start-table.sh` expects the kit at `~/Downloads/dnd-kit`.
- The cloud server install (Caddy, separate users, backups) is not written yet.

## Not in this repo

No API keys, tokens, saved games, characters, adventure modules, voice samples or transcripts.
Bring your own.

## License

AGPL-3.0-or-later, the same as the plugin it is built on (see `LICENSE`). The plugin is
Copyright (C) 2026 Neural Initiative LLC. If you run a changed version for other people over a
network, the license asks you to offer them its source.
