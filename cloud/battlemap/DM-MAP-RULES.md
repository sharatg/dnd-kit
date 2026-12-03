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

## When the fight ends
`push_stats.py --turn-clear` then `bmap.py hide` (story goes back to full width on the TV).
Kids only get to move during an initiative order; outside one, `bmap.py newturn` gives everyone fresh movement.

## Map files
JSON: title, grid (rows of characters), party_start, labels, tokens. Legend: . grass  _ floor  = wood  : stone
, street  s sand  m mud(diff)  ~ water(diff)  ^ roof(diff)  * bush(diff)  r rubble(diff)  D deep water(blocked)
\# wall  T tree. Optional "image": "<file in maps dir>" puts a picture (e.g. a page from the module) under the grid.
