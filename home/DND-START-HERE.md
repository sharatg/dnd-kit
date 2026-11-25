# D&D with Claude — Start Here

The "dm" plugin (Unofficial D&D Claude Dungeon Master, v2.7.0) is installed for
your user account. Campaigns are saved under `~/.claude/dnd/`, so they survive
across sessions and plugin updates.

## One-time: open a fresh Claude Code session

Plugin slash commands load when a session starts, so start a **new** Claude Code
session (any folder is fine) before typing the commands below.

## Create the kids' first campaign (do this together, ~10 min)

```
/dm:dnd new family-quest heroic
```
`heroic` pre-fills the tone wizard. Pick "swashbuckling" instead if they want
pirates and swinging from chandeliers. Answer the remaining wizard questions
(setting, magic level, threat) with the kids.

Then make the DM kid-friendly. Run these once the campaign exists:

```
/dm:dnd pin House rule: players are children (ages X and Y). Keep everything PG — no gore, no graphic horror. Spooky is fine, gruesome is not.
```
```
/dm:dnd pin House rule: player characters never die. At 0 HP they are knocked out, captured, or rescued, and the story continues.
```
```
/dm:dnd pin House rule: keep narration short (3-5 sentences) and always end by asking "What do you do?"
```

Pinned facts are re-read at every load, so these stick for the whole campaign.

## Make a character for each kid

```
/dm:dnd character new
```
Run it once per kid. It walks through race, class, and ability scores. Kids
can also just describe who they want to be ("a brave elf archer named Luna")
and it builds the sheet from that.

## Play

```
/dm:dnd load family-quest
```
After loading, just type what the characters do. No slash prefix needed.
Useful during play:

- `/dm:dnd tutor on` — explains every roll and decision (great for first-timers)
- `/dm:dnd roll 1d20` — roll any dice
- `/dm:dnd recap` — in-character summary of last session
- `/dm:dnd save` then `/dm:dnd end` — save and stop when you are done

## Optional: put the story on the TV

```
/dm:dnd display start
```
Say yes to LAN mode. It prints a URL to open on the TV, a tablet, or each
kid's phone. Kids can send their moves from their phones. Dependencies
(flask, flask-cors, numpy, cryptography) are already installed.

## Keeping it updated

```
/plugin update dm
```

## Running a published module (any edition) in 5e

```
/dm:dnd import "/path/to/module.pdf" campaign-name
```
Claude reads the whole book, extracts acts, chapters, NPCs, factions and
locations, and builds a structured campaign that follows the module's story
beats. Old-edition modules (1e, 2e) work: the DM converts monsters and NPCs to
5e on the fly using its bundled SRD data. After import, pin the same
kid-friendly house rules, then `/dm:dnd character new` and `/dm:dnd load`.

Note: PDF import needs `pymupdf` (already installed) for correct handling of
two-column pages.

## Already imported: `my-campaign` (an older-edition module, converted to 5e)

The campaign exists at `~/.claude/dnd/campaigns/my-campaign/`. Kid-friendly DM style
notes (PG content, no PC death, short turns) are already written into it. To play:

```
/dm:dnd character new my-campaign
```
```
/dm:dnd load my-campaign
```
Suggested starting level: 3. The DM will open at the harbour in the fog.

## Your voice as the narrator + a 🎤 button for the iPads

See `dnd-mods/README.md`. In short: run `dnd-mods/xtts_server.py` on the garage
PC inside a Python environment that has Coqui TTS with your voice sample in `voice_samples/`, then on
the DM machine run `python3 dnd-mods/patch_display.py` and
`python3 dnd-mods/patch_display.py --configure http://<garage-ip>:5002 --voice <Name>`.
Hold-to-talk on the iPads needs the display started with `--lan --tls` (the TV then uses `http://<pc>:5080`). Re-run the patch
after any `/plugin update dm`.

TV: cast a Chrome tab (Chromecast), Screen Mirror from a Mac/iPad (Apple TV), or
plug the garage PC into the TV over HDMI and open the display URL there.
