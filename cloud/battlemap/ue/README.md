# Spell engine for the painted battle map

This folder holds the effect systems and spells of **ultra-elements** by Ian Cadle
(https://github.com/IanCadle/ultra-elements, MIT, commit `698b720`), and the small host that runs them
inside the battle map. The licence is in `LICENSE`; the notices for work that project builds on are in
`THIRD_PARTY_NOTICES.md`. Both must stay with the code.

## What is what

- `src/` is the project's own `src/` folder, without its `main.js` (its page, panels and frame loop).
- `host.js` is ours. It stands in for `main.js`: it builds the same systems, but the battle map takes the
  place of the project's stone arena.
- `../three/spellfx.js` is the built file the map loads. It shares the map's copy of three.js.

## How it fits the map

- The map draws itself first. Its finished picture and its depth are handed to the engine as the "opaque
  scene". Effects are then hidden by walls and pieces, smoke can darken the map, and heat can bend it.
- The engine works in metres with y up; the map in pixels with z up. One map square is 100 px, 5 ft, 1.5 m.
- The map's camera is flat (orthographic) and slanted. The engine expects a perspective camera, so it gets a
  very long lens placed 12 km away along the map's line of sight. The two pictures agree to within a pixel,
  and none of the engine's shaders had to change for it.
- The engine's own sky, pool, practice dummies and finishing pass are left out. `host.js` gives spells small
  stand-ins. The map's own finishing pass (glow, colour, grain) runs after the effects are in the picture.
- The pieces on the board are given to the engine as capsules, so fire rolls round them and they cast
  shadows in spell light.
- The engine's brightest spell lights are copied onto the map's own lamps, so a fireball lights the ground.

## Changes made to the project's files

Search for `dnd-kit` in `src/`. There are three:

1. `src/vfx/common.js`: the arena layout is a flat floor with no pool, wall, pillars or dummies.
2. `src/vfx/common.js`: the blend weight for see-through effects measures depth from the middle of the
   scene, because the camera is far away.
3. `src/spells/lightning/thunderstorm.glsl.js`: a shader that lists the eight pillars gets eight far-away
   points instead.

## Known limits

- The engine's floor is flat at ground level. On hills and roofs, ground effects sit at the base level.
- Scorch, frost and wet marks the engine keeps for its own floor are not drawn on the map yet. The map
  leaves its own simple mark instead.
- Screen shake is not passed on yet.
- It needs WebGL2 with float render targets. A screen without them keeps the simple effects.

## Building

```bash
npm install
```

```bash
npm run build
```

This writes `../three/spellfx.js`. The built file is committed, so the server needs no Node.

## Turning it on

In the table console: **Spell effects on the painted map → Full engine (trial)**. It only applies with the
Painted look. Which spell plays for which damage type is the `UE` table in `../painted.js`.
