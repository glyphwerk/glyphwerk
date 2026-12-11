# Glyphwerk Studio (desktop)

`glyphwerk desk` opens a local studio window for one GBA ROM hack: play it, hop between saves and states, test
with developer cheats, look into RAM, edit items, prices and shops, read every text in the game font next to its
source language, browse trainers and graphics, and check names against PokeAPI.

```
pip install glyphwerk-gba
glyphwerk desk --rom MyHack.gba          # opens an app window (Edge or Chrome --app)
glyphwerk desk --no-window --port 8765   # serve only, on 127.0.0.1
```

The emulator needs the libmgba Python binding (`mgba`, from the mGBA project, MPL-2.0). Point
`GLYPHWERK_MGBA` at the folder that contains the `mgba` package (and `cffi` if it is not installed). Without it
the studio still opens: tables, texts, graphics, cheats and profiles work, only playing is off.

## What it does

| Area | What you get |
|---|---|
| Play | libmgba in process, 60 fps stream into the window, keyboard, speed 1-8x and unlimited, reset, screenshot, export the in-game save as a new `.sav` |
| Trace | while you play, the side panel shows the map you are on, the event you just triggered (person, sign, trigger field) and the message the game shows, each with a jump to the text editor or the map; plus every story flag and variable that event set. The two script contexts and the game's copy of the map header are found by their shape, so this works without addresses for one game; maps that the group table does not list are resolved from the header in RAM. Counters that change without a script (steps, clock) are muted |
| Live text editing | stop the game at a message, click "Im Spiel bearbeiten", write plain text: line and box breaks (`\n`, `\l`, `\p`) are set by measuring every word in the game font, an empty line starts a new box. "Ins Spiel übernehmen" puts the text into the running game at once and replays the scene from just before it, so the new box shows right away. A longer text moves to free space and every pointer to it follows (tables and the `msgbox`/`message` arguments in scripts). An unchanged text keeps its own breaks. "Steuerzeichen zeigen" is the expert mode for setting breaks by hand. The same editor opens from every row of Texts |
| Flags | badges 1-8 in one click and any story flag by number (FireRed/CFRU save layout), each change after an automatic state, for test runs from any point of the story |
| States | snapshots with thumbnails as a film strip, jump to any of them (RAM hopping), rewind the last two minutes, import/export mGBA states |
| Save hopping | pick a folder: every `.sav`/`.srm`/`.sa1` and `.ss0`-`.ss9` below it is read (player, play time, map, money, checksums); mGBA states match the ROM exactly by CRC32. One click restarts the game with that save, loaded as a temporary save: the file on disk is never written |
| Cheats | raw `AAAAAAAA:VV`, CodeBreaker, GameShark v1/v2 and Action Replay v3 (decrypted, including ROM patches), mGBA `.cheats` files; paste text or a link. Each cheat has a description, a source and a safety level (`sicher`, `vorsicht`, `riskant`; risky ones need a confirmation). Built-in developer cheats are located by code pattern and refuse to run when the pattern is missing or not unique |
| RAM search | our own cheat search over EWRAM/IWRAM: equal, not equal, greater, less, changed, unchanged, +n, -n; keep a hit as a cheat |
| Memory | hex view and edit of any RAM address, live map and player position (`glyphwerk.bot.live`) |
| Spielwerk lanes | 1-4 headless copies of the running game play on in parallel from the current state and report maps, texts and crashes; `Lane.policy` is the hook for a real bot |
| Things | items (name, price, pocket, description, icon) found from the ROM header and checked by shape; shops from `pokemart` script commands. Edits apply live in the emulator and are exported as a new ROM file |
| Texts | every pointed-at text, drawn in the ROM's own dialogue font with the 213 px line limit, next to the same text in a second language profile (for example the English original) |
| World | every map found by structure (repointed hacks work): size, location name, people, warps, signs, hidden items and trigger fields on a plan; warps open their target map |
| Where from | per item: shops that sell it, hidden spots, item balls and gifts with map and position; shops and trainers show their map. Exact where an event names the script, marked "ungefähr" where a script only lies near one |
| Trainers, graphics | the trainer table with the trainer's picture, classes, teams with Pokemon pictures and map (picture and palette tables are found by shape; expanded tables of hacks work); every LZ77 graphic as tiles with a chosen palette |
| Graphics pass | five panes under Grafik answer "is every graphic with writing translated?" with the same code as `glyphwerk gfx`: **Blöcke** (every LZ77 block as tiles), **Inventur** (every LZ77 stream the ROM points to, pointer sites, size buckets, an optional size window and what it leaves out; saved as the same JSON as `gfx inventory`), **Bildschirme** (full backgrounds found by their sheet + tilemap shape, a grey preview of each, and read-back of a job file's lines with a harvested alphabet: a letter the alphabet does not know is named with its x position), **Am Bildschirm** (`gfx on-screen` on the running game: the VRAM is read straight from the built-in emulator, so no dump is needed; every stream ranked by its tiles on screen, or one sheet proven by offset or pointer site; the proof names the frame and the ROM hash and saves as JSON) and **Vollständigkeit** (the five audit reports, picked as files, joined into one recomputable verdict with the reasons it is still open; the inventory can come from the open ROM). Reports are passed as JSON, the server opens no paths |
| Check | names of items, Pokemon, moves and abilities against PokeAPI's official names per language; glossary export |
| Profiles | one profile per hack: ROM identities, language profiles, cheat book, save folders, pending edits |

## Safety

* Binds to 127.0.0.1 only, checks the Host header, every API call carries a per-session token.
* Nothing the user opened is overwritten: exports (ROM, save, state, screenshot) always get a new file name.
* Profiles live in `~/.glyphwerk` (or `GLYPHWERK_HOME`), never in a repository; no ROM, save or game text is
  part of this package.
* Imported cheat pages are read as data. ROM patches from cheats only change the emulator's copy of the
  cartridge and are taken back when the cheat is switched off.

## API

The window talks to a small JSON API under `/api/` (status, rom/open, emu/*, saves/*, cheats/*, ramsearch, items,
shops, edit, texts, font, trainers, gfx, pokeapi/*, profiles/*, lanes/*). See `glyphwerk/desk/app.py`; every handler
is a method named after its path.

Graphics pass, for scripts and agents as much as for the window (`glyphwerk/desk/gfxdesk.py`):

| Route | Answer |
|---|---|
| `GET gfx/inventory[?window=MIN:MAX]` | the `gfx inventory` report of the open ROM, with `rom_sha256` and `rom_size` |
| `GET gfx/screens` | every screen record: `sheet`, `map`, `pointer_site`, `tiles` |
| `GET gfx/screen.png?sheet=HEX&map=HEX` | the composed 256x256 screen as a grey-ramp PNG (palette indices, not game colours) |
| `POST gfx/read` `{"job": …, "alphabet": …}` | the `--read` report: `ok`, `lines`, `matched`, one row per line with `expected`, `read`, `unknown` |
| `POST gfx/completion` `{"reports": {"coverage", "objects", "gate", "status"[, "inventory"]}}` | `complete`, `open` (reasons), `record`, `markdown`; without `inventory` the open ROM is counted |
| `POST gfx/on-screen` `{["sheet": HEX, "pointer": bool, "sheet_bytes": N, "min_ratio": R], "tile_size": 32\|64, "min_hits": N, "top": N}` | `gfx on-screen` on the VRAM of the running game, with `frame` and `rom_sha256`. Without `sheet`: every LZ77 stream ranked by its tiles on screen (`screened_streams`, `matching_streams`, `top`). With `sheet`: the proof for one sheet (`ok`, `hits`, `sheet_tiles`, `ratio`; `pointer_site` and `sheet_offset` when `sheet` is a pointer site). 409 when no game runs |
