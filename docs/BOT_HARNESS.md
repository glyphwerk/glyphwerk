# Deterministic mGBA Bot Harness (`glyphwerk.bot`)

Glyphwerk includes a lightweight, deterministic QA playtest architecture built around **normal GBA key inputs only** (no teleport cheats, no flag injection):

## Components
1. **World Router (`glyphwerk.bot.router`)**
   - `WorldGraph`: Shortest-path BFS over map collision grids, warps, map connections, and statically verified `ScriptWarp` transitions.
   - `LiveFlags`: Decodes base WRAM save-block flags (and optional extended flag arrays) exported from mGBA so NPCs whose visibility flag is set (`1` = hidden) automatically unblock their tiles.
   - **Fail-Closed Safety:** Dynamic placeholder warps (`0.0`) and unproven/open script opcode paths are explicitly rejected so the router never invents impossible paths.

2. **mGBA Explorer Script (`glyphwerk/bot/explorer.lua`)**
   - Reads standard BPRE WRAM addresses (overridable via `BOT_WRAM` from your `profiles/*.json`).
   - Logs every encountered in-game PCS string (`T <hex>`) directly from `gStringVar4`, enabling automated detection of untranslated strings, overflow lines, or control-code glitches during unattended runs.
   - Exports live player coordinates and raw flag hex dumps (`req_<n>.txt`) whenever a plan finishes, an edge is blocked, or a cutscene shifts position, then hot-loads the newly planned route (`plan_<n>.lua`).
   - Always emits deterministic termination artifacts: `events.tsv`, `end.ss0`, `end.png`, and `DONE`.

## Profile-driven WRAM addresses

`GameProfile.wram_bpre` uses the same names as `profiles/*.json`
(`battle_flags_addr`, `string_var4_addr`, `base_flags_offset`, ...). Generate the Lua
header that injects them as `BOT_WRAM`:

```bash
mkdir -p bot
glyphwerk bot header \
  --profile profiles/firered_bpre.json \
  --out bot/header.lua \
  --out-dir bot/ \
  --frames 18000 \
  --seconds 300
```

Load `header.lua` before `explorer.lua` in mGBA. `null` profile values are omitted so
the Lua defaults stay active; unknown keys and non-integer values fail loudly. The
`explorer.lua` fallbacks also accept the old short aliases (`battle_flags`,
`string_var4`, `base_flags_off`) for existing local headers, but the JSON names are
canonical.

## Text coverage evidence

`glyphwerk bot coverage` turns runtime traces into a catalog coverage report.
Two instruments write the same PCS bytes in two layouts:

| Instrument | Columns | What it watches |
| --- | --- | --- |
| `mgba_texttrace` | `frame bank map x y hex` | one fixed pointer (default `gStringVar4`) |
| `mgba_textscan` | `frame address hex` | every terminated PCS string found in EWRAM |

```bash
glyphwerk bot coverage \
  --catalog local/catalog.de.json \
  --trace traces/intro.tsv \
  --trace traces/route1.tsv \
  --json reports/coverage.json
```

The report counts an entry as covered only when a complete visible line (one
page, not a fragment inside a longer word) matches the catalog `target` or
`source`. Placeholders such as `[#FD01]` are wildcards because the runtime
substitutes the player name before drawing. Short labels (“Ja”, “Nein”) must
match a whole line. Output includes per-category totals, covered entry IDs,
missing entry IDs and strings that were seen but are not in the catalog: the
latter are the candidates for extraction gaps or hard-coded menu graphics.

This keeps the claim honest: a page that the buffer only partially held does
not count, and a menu label drawn as a tile graphic never appears in a text
trace, so it stays missing rather than being silently credited.

## Usage Pattern
1. Generate the header as shown above (or call `glyphwerk.bot.harness.build_header`).
2. Export map grids, warps, connections, and NPC `(x, y, flag_id)` metadata from your target ROM into your local database or JSON.
3. Instantiate `WorldGraph(..., flags=LiveFlags(base_hex, ext_hex))` on each `req_<n>.txt` request.
4. Write the resulting `RouteStep` sequence to `plan_<n>.lua` and let `explorer.lua` drive mGBA via real directional + `A`/`B` button presses.

## World export: from a Porymap project to a route

`glyphwerk bot world` reads a Porymap project (the same export a mapper opens
from a ROM hack) and builds the graph the router needs:

```bash
glyphwerk bot world \
  --project ~/rr-porymap \
  --flag-ids flags.json \
  --out local/rr-world.json
```

The loader reads `data/maps/map_groups.json`, `data/layouts/layouts.json`,
`maps/<Name>/map.json` and the little-endian block data. A block is walkable
when its collision field (bits 10–11) is zero. Object events become NPC
blockers, warp events become edges, and map connections keep Porymap's offset
sign.

Two rules keep the result honest:

- **Named flags need numeric ids.** Porymap writes `FLAG_HIDE_...`, while live
  RAM is a bitset. Supply `--flag-ids` (a JSON object) or keep an
  `include/constants/flags.h` in the project; without an id the NPC keeps
  blocking. No flag is ever assumed cleared.
- **Unresolvable warps and connections are dropped and listed** under
  `issues`. A missing destination never becomes a guessed edge.

Porymap's dive/emerge connections have no walking direction; they are
reported as an issue instead of becoming a land route.

`--route-from bank,map,x,y --route-to bank,map,x,y` prints the BFS route, so
a new export can be tested before the emulator is started. The JSON written by
`--out` is the input for a cold-boot run; no savestate is required.

### Limits

- The graph uses the collision field only. Ledges, water, Strength boulders,
  Cut trees and one-way script transitions are not modelled yet, so a route
  can be shorter than what the game allows. Treat it as a candidate and prove
  it in the emulator.
- Porymap's dive/emerge connections are reported, not turned into land edges.
- Dynamic destinations (moving truck, Trick House rooms chosen at runtime) stay
  unresolved; a script warp needs explicit proof before it is accepted.

### Real-project check

The loader was run against two public decompilations, each a temporary
checkout; no map data is stored in this repository.

| Project | Maps | Warps | Connections | Flag names | Issues |
|---|---|---|---|---|---|
| `pret/pokeemerald` | 518 | 1,268 | 134 | 774 | 59 |
| `pret/pokefirered` | 425 | 1,217 | 120 | 514 | 77 |

A BFS route from Littleroot Town to Route 101 crossed the map connection in
45 steps. In `pret/pokefirered` a route from the player's bedroom to its
staircase warp came out with the expected tile sequence. The remaining issues
are dive/emerge connections, `MAP_DYNAMIC` script targets and dynamic
interiors.

A route ends on the warp tile; the transition itself is not modelled. The
emulator still has to confirm it, exactly like ledges and one-way scripts. In
a cold-boot state where the game had not yet advanced its story, standing on a
warp tile did not transition, which is why the graph is described as a
candidate route rather than a promise.

### Adding a transition to the test world

`tests/test_bot_router_world.py` pins the router down with an invented world of five
small maps, no game data. The table `TEN_TRANSITIONS` lists each step of one route
as start, kind, direction and target. To add a transition:

1. Draw the map in `MAPS` (`.` is walkable, `#` is a wall) and give it an unused
   bank and map number.
2. Add the link: a door in `WARPS`, a map edge in `CONNECTIONS`, or a `ScriptWarp`
   with `proven=True`.
3. Add the row to `TEN_TRANSITIONS`, keep the route unique, and correct the count
   in the test.
4. Add a wrong neighbour as well: an unproven script warp or a target map that does
   not exist has to end up in `rejected_script_warps`, not in the route.

## Live map: read the running game instead of a project

A Porymap project does not exist while the hack is being played. `bot live`
reads the active map out of a memory dump and returns collision, warps, coord
events and background events:

```bash
# three buffers from the native tools: <prefix>_ROM.bin, _EWRAM.bin, _IWRAM.bin
glyphwerk bot live --dump local/state --json local/live-map.json
```

The reader scans EWRAM (then IWRAM) for a pointer to a `MapLayout` that passes
the size, block-data and tileset checks. It never trusts a pointer outside the
ROM: a broken event table is reported under `issues` instead of becoming an
empty map.

The player position comes from the IWRAM slot `0x03005008`, the profile's
`save_block_1_ptr` on FireRed/CFRU. The first six bytes of SaveBlock1 are
`(x, y, map group, map num)`, so `bot live` knows the map is `3.1` and the
player stands at `(24,38)` instead of assuming `0.0`. The values were measured
on Radical Red 4.1 (one 1-frame `Up` moved `(24,38)` to `(24,37)`); for a game
that moves SaveBlock1, pass `player_pointer=None` or its own slot.

Border connections are read from the header's `MapConnections` struct. Full
FireRed, Emerald and CFRU use the same one: `pret/pokefirered`
`include/global.fieldmap.h` declares `s32 count`, a pointer and 12-byte entries
(`u8 direction`, `u32 offset` at +4, `u8 mapGroup`, `u8 mapNum`), and
`include/constants/global.h` numbers the directions `SOUTH 1, NORTH 2, WEST 3,
EAST 4, DIVE 5, EMERGE 6`, and `0` is `CONNECTION_NONE`: an entry with
direction 0 names no seam and is skipped, not reported as a broken direction. There is no 4-byte or zero-based variant in that
source, so the reader has one layout and no flag; a hack that changes the
struct needs its own reader, because a wrong one yields plausible garbage.
Measured on real Radical Red dumps, map `3.2` reads `D 12 -> 3.20` and
`R 10 -> 3.21`, matching the two real exits, and `3.20` reads the same seam
back as `U -12 -> 3.2` next to `D -12 -> 3.1`: equal magnitude, opposite
sign, which is why the router subtracts the offset. `to_world()` records the seams, so merging two
live maps in one `World` is enough to route across the border; the missing
destination rows are a `notes` entry, not an error, and a `dive`/`emerge` seam
is named there too because the grid router cannot cross it.

The dump on a Radical Red bedroom state gives:

```
map 13x10 header 0x02036dfc layout 0x082d5200 blocks 0x082d50fc
warp (4,8) elev 3 id 0 -> map 3.0 metatile 19 behavior 0x065
warp (10,2) elev 3 id 0 -> map 4.1 metatile 29 behavior 0x06c
```

`behavior 0x065` is `MB_SOUTH_ARROW_WARP`, `0x06c` is
`MB_UP_RIGHT_STAIR_WARP`. The direction that actually fires is the metatile
behaviour, not the side of the room the warp sits on.

On the Viridian City dump the same command adds the player line:

```
map 48x40 header 0x02036dfc layout 0x082de3e4 blocks 0x082dd4e4
player (24,38) map 3.1
```

### Limits

- One dump contains one map. Warp destinations keep
  `(map_group, map_num, warp_id)`; their tile coordinates live in the target
  map's warp table. `to_world()` therefore returns a one-map graph that can
  walk onto a warp tile but cannot cross it.
- The behaviour table offset is explicit: `--behavior-offset 0x14` for
  CFRU/Radical Red, `0x10` for vanilla BPRE. It is not guessed.
- Object events become blockers in `to_world()`: every object tile gets an
  `npc_flags` entry. Without live flag bits the tile blocks; with `LiveFlags`
  it unblocks once the object's flag is set. A flag id of `0` always blocks.

## Asking the ROM where to go

Many hacks have a mission log with a map marker. The routine behind it already checks every flag, variable and item, so the bot can simply ask it. `RomCall` runs that routine with live RAM and never writes to the game:

```python
from glyphwerk.bot import RomCall

call = RomCall(rom_bytes, emulator_read_u8)
out = call.scratch
result = call.call(MISSION_ROUTINE, out, out + 4, out + 8)  # address from your own profile
map_section, text_pointer = result.read(out, 1), result.read(out + 8, 4)
```

The address and the meaning of the arguments differ per hack. Verify them once against the in-game mission log before you rely on them.

## Learning yes/no answers

`ChoiceLearner` decides how to answer a question identified by a technical ID, for example the script address:

```python
from glyphwerk.bot import ChoiceLearner

learner = ChoiceLearner()
answer = learner.choose("09E7D751", options=2)  # 0 = yes, 1 = no
learner.record("09E7D751", answer, new_texts=3, progress=False)
```
