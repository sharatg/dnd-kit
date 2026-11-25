# D&D display mods: your cloned voice + push-to-talk

Two files, both reapplyable after a plugin update.

| File | Where it runs | What it does |
|---|---|---|
| `xtts_server.py` | Garage PC, inside a Python environment that has Coqui TTS | Serves speech in your cloned voice over HTTP (XTTS-v2) |
| `patch_display.py` | The machine running Claude Code and the display | Patches the dm plugin's display: local voice backend, hold-to-talk 🎤, skills panel, TV/iPad fixes |

## 1. Garage PC: the speech server

```bash
cd ~/xtts            # wherever the repo lives
source venv/bin/activate
cp /path/to/xtts_server.py .
mkdir -p voice_samples
# record 10–20 s of clear speech and save it as voice_samples/MyVoice.wav
XTTS_VOICES_DIR=voice_samples python3 xtts_server.py
```

First start downloads XTTS-v2 if the venv doesn't have it yet. The file name
becomes the voice name (letters only): `MyVoice.wav` → "MyVoice". Drop more
samples in the folder for more narrator voices; the display's voice menu picks
them up on the next page load. Check it from any machine:

```bash
curl http://<garage-ip>:5002/health
```

Keep it running with whatever you use for the bot (tmux, systemd, a `start_*.sh`).

## 2. DM machine: patch the display

```bash
python3 patch_display.py                                  # apply
python3 patch_display.py --configure http://<garage-ip>:5002 --voice MyVoice
```

Then restart the display (`/dm:dnd display stop`, then `/dm:dnd display start`,
or just `/dm:dnd load my-campaign` again). Every narration block now plays in your
voice; Auto Narrate on the TV browser reads each new block as it arrives.

- `python3 patch_display.py --check` shows what is patched and configured.
- `python3 patch_display.py --gemini` goes back to Google/browser voices.
- `python3 patch_display.py --revert` removes the patch entirely.
- After `/plugin update dm`, run `python3 patch_display.py` again.

If the speech server is down, the display falls back to the browser's own
voice, so the game never loses audio.

## 3. Hold-to-talk 🎤 and the "What can I do?" panel (iPads)

**Hold to talk.** On the Move tab, a kid holds **🎤 Hold to talk**, says what
their hero does, and lets go. The words appear in the box, and after a
3-second countdown they're sent to the DM as that character. Tapping the box
during the countdown cancels it so they can fix the words. Recognition runs in
the iPad's own browser (Safari's speech service); the display server never
hears audio.

Browsers only give a page the microphone over HTTPS, so start the display in
TLS mode:

```bash
bash ~/.claude/plugins/cache/neural-initiative/dm/*/skills/dnd/display/start-display.sh --lan --tls
```

One-time per iPad: open `http://<dm-ip>:8080/cert.pem`, tap Allow, then
Settings → General → VPN & Device Management → install the profile, then
Settings → General → About → Certificate Trust Settings → turn it on. After
that each kid uses:

- `https://<dm-ip>:5001/?char=Louis`
- `https://<dm-ip>:5001/?char=Jonny%20Facundo`

In TLS mode the display **also** serves plain HTTP on port **5080** for the TV
(`http://<dm-ip>:5080`), because a smart-TV browser can't install the
certificate. On a plain-HTTP link the button reads "🎤 Talk"; tapping it opens
the keyboard so the kid can use the iPad's own dictation key instead.

**"What can I do?"** The Roll tab now lists the character's skills (bonus,
★ if trained, and a one-line explanation), attacks, spells, special moves and
saving throws, all read from their character sheet. Tap one, then **Tell the
DM I do this** to fill in the Move box ("I try to use Athletics: …"). When the
DM asks for a roll, the matching skill lights up.

**Sideways tablet view.** On an iPad (any screen 700 px or wider) a `?char=`
link opens a two-column view. The left quarter shows that hero's live card (HP,
AC, XP, Inspiration, conditions, spell slots, turn order in a fight) and tabs
for **Skills**, **Bag** (inventory and coins from the sheet), **World** (quests
and who likes you) and **Sheet**. The right three-quarters is the story, like
the TV, with Hold to talk and the text box underneath. The dice only appear as
a popup when the DM asks for a roll; it closes itself 4 s after the roll, and
a red "🎲 Roll!" button brings it back if a kid closes it early. Add
`&layout=phone` to get the old one-column phone view.

**Character links.** A `?char=` link now really sends as that character. Before
this fix, actions from a bound iPad arrived as "Everybody" unless the kid
tapped their name first.

## 4. Putting the story on the TV

Open the display URL in a browser that can reach the TV:

- **Chromecast / Google TV:** Chrome on any laptop → ⋮ menu → Cast → Cast tab.
- **Apple TV:** open the URL on a Mac or iPad → Screen Mirroring.
- **Smart TV browser or a PC on HDMI:** open the URL directly; the garage PC on
  an HDMI cable to the TV is the simplest and never drops.

On the TV browser: Text Size `A+` until it reads from the couch, Auto Narrate
on. Each kid's iPad uses `?view=input&char=<Name>` so it shows only their
character's input and dice pad.

**TV narration (patch 17):** the shared screen (no `?char=` and not an `?view=input` page) now reads narration aloud by default; it no longer depends on the Auto Narrate switch, which the battle map covers. After the TV page loads or reloads, tap the big **🔊 Tap for sound** button once, because browsers block sound until someone taps. Add `?narrate=0` to the address to keep a screen silent, or `?narrate=1` to make a player's iPad read aloud too.

**New table pages (table/, replaces patch 18's join overlay):** the kit now ships a fresh front end, `table/table.py` plus four `table_*.html` templates, copied into the display on every apply. The display needs a restart to pick up `table.py`.
- `/console` is the admin console. You name the game, pick the campaign and heroes, and set the tone, content rating (Kids/PG/PG-13/R), difficulty, wild-ideas permissiveness, who rolls the dice, narrator voice, read-aloud, and sound effects. The Pictures section takes the OpenAI key (saved to `~/.claude/dnd/.runtime/table_secrets.json`, mode 600, never sent back to a browser), the image model, and the picture style. **Start game** creates a random 4-digit code and opens the invite screen, which lists the joined devices, has Test sound, Show code on the TV, Remove, New code and End session, and has **Begin the story** (which sends the DM a "begin" move). The settings are also saved to `<campaign>/table-settings.json` for the DM to read.
- The console's first choice is **Continue a campaign** (pick it and its heroes) or **Start a new campaign** (a name, the idea, tonight's players by first name, and optionally an **adventure module** to upload: PDF, Word, Markdown or text, saved in `~/.claude/dnd/.runtime/table_modules/`. With a module, the begin message tells the DM to run `/dm:dnd import` on it first). For a new campaign, each iPad joins under a player's name. Once the DM has made the heroes, the iPad asks "Which hero is yours?". Starting a new campaign clears the story and party on the screens; saved campaigns are not touched.
- **The DM runs by itself:** Start game launches Claude Code in the background (`table/host.py`). Each batch of moves wakes one headless DM turn that resumes the same conversation, so it uses nothing while idle. Moves wait until **Begin the story**. Lockdown: Bash only for `python3 <dm plugin>/*`, reading only `~/.claude/dnd` and the plugin, no web or connectors. Files are saved through `display/host_files.py`, which writes only inside `~/.claude/dnd`. The invite screen's **The DM** card shows its status and has Restart/Stop, and the log is in `~/.claude/dnd/.runtime/table_host.log`. Turn off "The DM runs by itself" in setup to host by hand in Claude Code instead ("host the table").
- **End session** asks "Save tonight's game first?". Save and end sends the DM a wrap-up instruction (closing beat plus the end-of-session save), the console shows "Saving…", and the game ends by itself when that turn finishes. **Pictures** in the console shows each campaign's portraits.
- `/` is the join page. When no game is running it shows **New game** (which opens the console), and while a game runs there is a **+ New game** button in the corner. A device types the code, then picks a hero, Both heroes, or "This is the TV screen", and remembers that choice.
- `/tv` is TV layout C: the party on the left, the map in the middle (or the scene, or an NPC portrait from `<campaign>/portraits/<name>.png`), the story on the right, turn order across the top, and the last rolls plus the join code along the bottom. Settings has read-aloud, voice, sound effects, text size, and light/dark colors.
- `/play?heroes=A,B` is iPad layout A. The hero panel is always on screen, and with two heroes both health bars stay visible. It has Moves/Bag/Quests, Hold to talk, Send, an Open map button, and the roll pop-up (it rolls the spec the DM asked for, so 2d10 now rolls 2d10).
- **Voice sync:** the TV holds each story passage until its voice is ready, then shows it piece by piece as each piece is spoken. Pieces are small (the first is one short sentence), and the next is generated while the current one plays. iPads show the same piece when the TV says it (`/game/spoken`), so nobody reads ahead. If the TV's sound isn't on, or the voice stalls (25 s on the TV, 30 s on the iPads), the text simply appears.
- The old all-in-one page is still at `/classic`.

**TV settings bar (patch 19):** while the battle map is up, the settings sit in one row across the top: sound effects, narration length, type speed, auto narrate, narrator voice, theme, style, roll on screen and text size. The map is a little narrower. The sidebar now reads "Second Wind (self-heal) ✓" and "Spells I ●●".


## Starting at power-on

Three user services start everything at boot. "Lingering" is enabled for the account, so this
happens even before anyone logs in:

- `dnd-qwen-tts.service`: the narrator voice (Qwen3-TTS, port 5003)
- `dnd-xtts.service`: the backup voice (XTTS-v2, port 5002)
- `dnd-table.service`: the display (`autostart/start-table.sh`). It re-applies this kit's patches,
  waits for the voice, and starts on :5080 (with :5001 https and the :8080 cert server).

Then on any device go to `http://192.168.0.50:5080`, press **New game** (the console), start a game,
and join from the TV and iPads with the code. The DM starts itself.

Manage them with `systemctl --user status|restart|stop dnd-table dnd-qwen-tts dnd-xtts`.
View logs with `journalctl --user -u dnd-qwen-tts -f`.

## Voice engines and the Mac

The console's "Who reads the story" switches live between this computer (Qwen/XTTS) and OpenAI `gpt-realtime-2`;
"Talk button listens with" switches to `gpt-realtime-whisper`. Code: `table/openai_voice.py`. Mac: see `mac/README.md`.
