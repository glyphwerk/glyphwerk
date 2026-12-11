# Decomp projects and engine profiles (v0)

Glyphwerk Studio reads binary ROMs. With v0 it also opens a **decompilation project folder** and reads the same
things from the source files, and it knows the **CFRU engine** of binary FireRed hacks as a fixed profile.

```
glyphwerk desk          # then: Decomp -> "Decomp-Ordner öffnen"
```

## Decomp projects

| Project | Recognised by | Items | Trainers |
|---|---|---|---|
| [pokeemerald](https://github.com/pret/pokeemerald) | `GAME_CODE := BPEE` or `pokeemerald` in the Makefile | `src/data/items.h` (descriptions from `src/data/text/item_descriptions.h`) | `src/data/trainers.h` + `trainer_parties.h` |
| [pokefirered](https://github.com/pret/pokefirered) | `GAME_CODE := BPRE`/`BPGE` or `pokefirered` in the Makefile | `src/data/items.json` | `src/data/trainers.h` + `trainer_parties.h` |
| [pokeemerald-expansion](https://github.com/rh-hideout/pokeemerald-expansion) | `include/constants/expansion.h`, `include/config/battle.h` or `src/data/trainers.party` | `src/data/items.h` (`ITEM_NAME`, `COMPOUND_STRING`, price expressions kept as written) | `src/data/trainers.party` (or the C files in older versions) |
| any Porymap project | `data/maps/map_groups.json` | - | - |

For all kinds:

* **Maps:** `data/maps/map_groups.json`, every `data/maps/<Name>/map.json` (people, warps, signs, hidden items,
  trigger fields, connections) and the size from `data/layouts/layouts.json`.
* **Texts:** `Label::` + `.string "..."` in every `data/**/*.inc`, poryscript `text` blocks and inline
  `msgbox("...")` strings in `data/**/*.pory`, and `const u8 gText_X[] = _("...");` in `src/strings.c`.
  * **Context:** for each text the scripts that use it, and the person, sign or trigger field that runs those scripts. `goto` and `call` are followed a few steps, so a text shown by a sub-script still names the person.
  * **Width:** each text is encoded with the project's own `charmap.txt` and measured with the project's own font
    (`gFontNormalLatinGlyphWidths` in `src/fonts.c`; pokefirered builds its widths from binary font files, so Glyphwerk's
    FireRed table is used there, which is the same font). The text box is 216 px in Emerald (27 tiles) and 208 px in
    FireRed (26 tiles). **zu breit** means the line overflows whatever a name or number buffer holds; **knapp** means it
    overflows only with the longest buffer contents (`{PLAYER}` 42 px, other buffers 60 px). A text with a character or
    code the charmap does not know, or with a switch to another font, is listed as not measurable instead of being
    measured wrongly. Only texts a script shows are judged against the message box; texts only C code uses (menus,
    the FRLG help system, the intro) have windows of their own and are measured without a verdict.
* **Export:** all texts as JSON Lines (`id`, `text`, `quelle` as `file:line`, `karte`, `skripte`, `sprecher`, `px`,
  `zu_breit`), for the workshop or any other tool.

C tables are read after comments and preprocessor lines are removed. Of every `#if` / `#else` the first branch is kept
(`#if 0` / `#if FALSE` keeps the `#else`), so tables with per-generation variants stay readable; a price written as an
expression is kept as written (`price_ausdruck`).

### Checked against the public projects

Run on the `master` branches of the three public projects (11.12.2026), without building them:

| Project | Items | Trainers | Maps | Texts | with speaker | not measurable | zu breit / knapp |
|---|---|---|---|---|---|---|---|
| pokeemerald | 377 | 855 | 518 | 9,690 | 4,789 | 0 | see the studio |
| pokefirered | 375 | 743 | 425 | 5,870 | 3,344 | 0 | see the studio |
| pokeemerald-expansion | 874 | 855 | 939 | 12,634 | 8,107 | 0 | see the studio |

Reading takes 2 to 11 seconds per project. The 104 FireRed trainers without a team are the unused Ruby/Sapphire
entries with `DUMMY_TRAINER_MON`. 303 expansion items have a price that depends on the generation setting.

### Building

**Bauen** runs `make` in the project folder, and only after the user confirms it in the window. The command is
`make`, an optional target (letters, digits, `.`, `-`, `_`) and an optional `-j`. Nothing else is passed and there
is no shell.

`make` comes from `GLYPHWERK_MAKE` (path to the executable), then `PATH`, then the usual MSYS2 places on Windows.
When the build ends, the studio lists the `.gba` files it wrote and opens one in the emulator on request.

### What v0 does not do

Nothing is written into the project folder. There is no editing of the source files yet, and no symbols from the
`.map`/`.elf` file. These are the next steps, together with the workshop view.

## Engine profile: CFRU

`glyphwerk/engines/cfru.py` holds the facts the studio needs for hacks built on the Complete Fire Red Upgrade
(Pokémon Unbound and many others). Every value names its source.

The sources are the public CFRU repository (`src/save.c`, `src/config.h`, `repoints`, `repointall`, `strings/`) and
the FireRed decompilation (`src/rom_header_gf.c`, `include/save.h`, `include/global.h`). The CFRU repository has no
licence file, so only addresses, sizes and names are used, never its code or texts. Nothing of the engine is run.

| Part | What the profile knows |
|---|---|
| Detection | game code `BPRE`, plus three signals that add to a score: tables moved behind the vanilla data, CFRU's hook code pattern, a ROM larger than 16 MB |
| Tables | the table pointers of the GF header at `0x100` (species and move names, abilities, items, moves, pictures and more), plus the code places CFRU repoints (move descriptions, type names, save section table). For each table: the address, whether it was moved, whether all places agree |
| Save | `SECTOR_DATA_SIZE` `0xFF0` instead of `0xF80`, CFRU's checksum size per section, and the custom file signature option (Unbound uses `0x01121999`). `save_engine()` tells vanilla FRLG and CFRU saves apart and counts the passing checksums |
| Flags and variables | the engine flags `0x900-0x930`, the daily flags `0xE00-0xEFF` and the variables `0x5000-0x5017` of CFRU's default configuration, each with its meaning. A hack can move them |
| Engine texts | the text groups CFRU inserts itself (battle strings, DexNav, raid and frontier texts, ...), which a translation has to cover besides the game's own texts |

In the studio, **Decomp -> Engine der ROM** shows the profile for the ROM that is open, through `GET /api/engine`.

## API

| Method | Path | |
|---|---|---|
| GET | `/api/decomp/status` | open project and recent folders |
| POST | `/api/decomp/open` | `{"folder": ...}` |
| POST | `/api/decomp/reload` | read the files again |
| GET | `/api/decomp/items`, `/trainers`, `/maps`, `/maps/<Folder>` | data as read |
| GET | `/api/decomp/texts?q=&karte=&nur=zu_breit\|ohne_sprecher&ab=&n=` | texts with context |
| GET | `/api/decomp/export` | JSON Lines download |
| POST | `/api/decomp/build` | `{"bestaetigt": true, "ziel": "", "jobs": 0}`; without `bestaetigt` the answer is `428` |
| GET / POST | `/api/decomp/build`, `/api/decomp/build/stop` | log and stop |
| GET | `/api/engine` | engine profile of the open ROM |

The tests (`tests/test_decomp.py`) use three small synthetic projects under `tests/data/decomp`, one per kind, with
invented names and texts, plus synthetic ROM and save bytes for the CFRU profile. There is no ROM, no save and no
game text. The build test uses a fake process instead of `make`.
