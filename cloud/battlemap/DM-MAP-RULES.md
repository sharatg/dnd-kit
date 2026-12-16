# Battle map — how the DM runs fights on the TV grid

Tool: `python3 ~/.claude/plugins/cache/neural-initiative/dm/2.7.0/skills/dnd/display/bmap.py <command>`   (maps live in ~/.claude/dnd/maps/*.json)

## When a fight starts
1. `bmap.py maps` → pick one; `bmap.py load <map>`. This shows the map on the TV and places the heroes
   at the map's party_start squares (green circles). Add friends/foes from the map file, or:
   `bmap.py place "Thug 1" F3` (red, enemy) · `--ally` (blue) · `--speed 40` · `--label T1`
2. Roll initiative as usual and push it: `push_stats.py --turn-order '{"order":[...],"current":"<first>","round":1}'`.
   The map follows the same turn pointer — advance it with `push_stats.py --turn-current "<name>"` every turn.
   **Use the exact token names** (e.g. "Laserkick Vince", "Thug 1") in the turn order.
3. Run `bmap.py show` before narrating each turn. It prints the grid, every token's square, movement left,
   and the distance from each hero to each foe (5 ft = adjacent = melee range).

## The rules the map enforces (you don't need to police these)
- 1 square = 5 ft; diagonals 5 ft; difficult terrain (water, roof tiles, bushes, mud) 10 ft per square.
- Walls, trees, chimneys block. Nobody walks through an enemy's square; nobody ends on an occupied square.
- Kids can move ONLY their own hero, ONLY on that hero's turn, up to its speed (30 ft) per turn.
  They can split it up and press Undo to go back to where the turn started.
- When a kid types their action, the display appends e.g. "[map: moved F6→F9, 15 ft left]" — trust it.

## Your monsters
- On a monster's turn: `bmap.py move "Thug 1" E5` — the same speed/wall rules apply (it tells you if it's too far).
  `bmap.py reach "Thug 1"` lists legal squares. `--force` only for knock-backs (Pushing Attack, shoves, falls).
- Dash action: `bmap.py dash "<name>"` doubles that token's movement this turn (heroes too, when they Dash).
- A creature drops to 0 HP: `bmap.py down "<name>"` (grey ✕; can be walked through). Fled/removed: `bmap.py remove`.
- Ranges: compare `show` distances to weapon ranges before calling for an attack roll.
  Out of reach → say so in the fiction and let the kid choose again (don't just swap their action).

## Turns the kids plan themselves
- On their turn a kid loads up their turn in the panel on the right: move here, attack, move away, Dash,
  Disengage, cast. Each step is checked (movement left, action / bonus action / reaction used) and listed.
- Their typed action arrives with the plan, e.g. "[map: turn plan, in order (cover and distances are from the map;
  use them): 1. Move F6→F8, 10 ft; 2. Action: Longbow at Thug 1 (half cover, +2 AC); 3. Move F8→H8, 10 ft — provokes
  an opportunity attack from Thug 2; now at H8 · 5 ft left]". **That is fact.** Resolve it in order: the attack roll
  against AC + cover, the opportunity attack when it says "provokes" (unless they Disengaged).
- Area spells are aimed at a square with a preview, and arrive as "Action: Cast Fireball — 20-ft radius at F4:
  catches Thug 1, Thug 2 (half cover: +2 to a Dex save), Garrow". Those are exactly who is in it: call for those saves.
- End turn locks their hero: no more moving or undoing. You still advance the turn with push_stats.py.
- `bmap.py endturn "Thug 1"` does the same for a monster.

## Cover and height (the map works it out — use it)
- Walls block sight. Props and terrain give cover: half (+2 AC), three-quarters (+5 AC), total (can't be targeted).
- `bmap.py cover "Archer" "Thug 1"` → e.g. "Thug 1 vs Archer: half cover (+2 AC) from the barrel at D4, 30 ft".
  Use it for every ranged attack and every Dex save against an effect from a point. The kids see shield badges.
- Height: a creature on a ledge or balcony looks over low cover. "10 ft above" also adds to falling and reach.
- Anything the map doesn't model (darkness, a creature hiding in a crowd) is still yours to rule, theatre of mind.

## Hit points, conditions and numbers
- Heroes: change HP and conditions with push_stats.py as always. The map shows their HP bar and floats the change.
- Monsters and friends: `bmap.py hp "Thug 1" 11` once (or `--hp 11` on `place`, or "hp 11" in the map file), then
  `bmap.py hit "Thug 1" 7` / `heal`. At 0 the token goes down. Foes show only the bar, not the numbers.
- `bmap.py cond "Thug 1" "Prone, Frightened"` — a glow and letter badges; "" clears.
- A hero's dice roll floats over their token by itself (gold on a natural 20).
  `bmap.py float "<name>" "Saved!"` shows anything else.

## Spells and effects
- Cast every spell that does something visible: `bmap.py cast "Isamu" "Fireball" --at F6`,
  `bmap.py cast "Isamu" "Guiding Bolt" --target "Thug 1"`. The shape (projectile, burst, cone, line, aura, beam,
  touch) and colour (damage type) come from the spell's rules; a scorch or frost mark stays a while.
- Only for something not in the rules (a monster's breath, a trap) give it: `--shape cone --type fire`.
- Narration: `--on "fire"` holds the effect until the TV's narrator says that word, and lands it there. Run the
  cast first, then send the beat that contains the word. (If the word never comes, it plays after 25 s.)
  `--delay 2.4` instead lands it a fixed 2.4 seconds from now. Every screen plays it at the same moment.

## When the fight ends
`push_stats.py --turn-clear` then `bmap.py hide` (story goes back to full width on the TV).
Kids only get to move during an initiative order; outside one, `bmap.py newturn` gives everyone fresh movement.

## Maps from a plan
Describe the place in a few lines (`building: cottage NE 6x5 ruined door S`, `river: N to S at F width 3`,
`trees: W edge dense`, `props: 2 barrel by cottage door`, `start: SW`, `enemy: Goblin x3 near cottage, hp 7`), save
it as `<name>.plan` in the maps folder and run `bmap.py build <name>.plan`. It places everything, checks the heroes
can walk to every creature and door (bridging, clearing or adding a door if not, and saying so), and prints the map
as text. Nudge with `set: C4 #`, `clear: D5`, `seed: 2` and build again. The full list is at the top of layout.py.

## Map files
Text maps (.map) take extra lines before `grid:`:
`prop: barrel D4 E4` (cover from the prop's rules), `height: 10 H1 H2 H3` (feet above the ground),
`enemy: Thug 1 at F3, speed 30, hp 11`.
Props: barrel, crate, sacks, table, fence, lowwall, chest, pedestal, log = half cover · cart, rock, statue, pillar = three-quarters ·
bookcase = total · chair, vase, stump = no cover, slow to cross · campfire, brazier, torch = light, no cover. `w` in the grid is a low wall (half cover, difficult).

JSON: title, grid (rows of characters), party_start, labels, tokens. Legend: . grass  _ floor  = wood  : stone
, street  s sand  m mud(diff)  ~ water(diff)  ^ roof(diff)  * bush(diff)  r rubble(diff)  D deep water(blocked)
\# wall  T tree. Optional "image": "<file in maps dir>" puts a picture (e.g. a page from the module) under the grid.

**Thin walls (the usual kind).** A wall normally runs along a grid line and takes up no square, so rooms keep all their floor.
`#` in the grid is only for solid rock or a wall that really is 5 ft thick.
- In a text map: `wall: C3-F3 n, F3-F6 e` (the north side of C3 to F3, the east side of F3 to F6) and `door: D3 n` (add `open` for an open one).
- In a JSON map: `"walls": ["C3-F3 n", "F3-F6 e", "D3 n door"]`.
- On the live map: `bmap.py wall C3-F3 n` · `bmap.py wall D3 n door` · `open` · `none` to take it away.
- In a layout plan, `building:` makes thin walls by itself; add the word `thick` for square-wide ones.
A thin wall stops movement, sight, cover lines and spell areas. A shut door on a line stops sight and opens when someone walks through it.
