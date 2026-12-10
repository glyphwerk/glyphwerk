# Radical Red in German: an honest progress report

*2026-12-07, updated 2026-12-10 — status of a full German localization of a
32 MB FireRed hack, and what the work did to Glyphwerk.*

This report exists because "it works" is easy to say and hard to check. It
separates what is finished from what is not, gives the numbers behind every
claim, and states where Glyphwerk helped, where it did not, and what the hack
taught the toolchain.

## The short version

- **Text:** 12,780 of 12,780 entries translated into German — **100 % drafted,
  0 % human-reviewed**. 17 of them are extraction artifacts left unchanged.
- **Build:** deterministic, 0 problems, 0 gate hits, 11.5 s for 32 MB; two
  fresh builds and the shipped text ROM all hash to `9fa49531…d788`.
- **Graphics:** **13 of 18** known baked-word graphics translated, 5 `skip`
  with a written reason (two need no German, two only contain `A/B/L/R/START/
  SELECT`, one turned out to be a gradient bar). Each translation carries the
  strongest proof its route allows: **6 `played`** from a real frame, **6
  `decoded`** out of the shipped ROM and transcribed back cell-exactly (20 of
  20 lines, no OCR), **1 `pixel`** composed identically to the English strip
  (4928 pixels, 0 differences). `graphics_complete: false` stays, because not every screen was
  reached in play. Letterform scanning separated real text from tilesets that
  only look like text, which is how the six-page Link family was completed
  without a string table.
- **Bot:** plays, fights, heals and levels without a savestate per action; it
  beat the forced forest trainer, crossed Viridian Forest, reached **Pewter
  City** and healed at the Pewter centre, but has not won a badge and has not
  reached the end of the game. Text coverage measured by the bot is **391 of
  12,780 entries (3.059 %)**, 85 of them seen completely.
- **Overall:** no single percentage. The measurable parts are listed below;
  the rest is human review, unassessed graphics and an unfinished playthrough,
  and inventing weights for those would only hide that.

## What was actually done

### Text

| Metric | Value |
| --- | --- |
| Catalog entries | 12,780 (17 of them extraction artifacts left unchanged) |
| Transcribed characters | 787,538 (≈ 104,228 words) |
| Entries translated | 12,780 (100 %) |
| Entries reviewed by a human | 0 |
| `l10n check` errors | 0 |
| Entries that must be relocated (grow beyond their slot) | 7,976 |
| Pointer sites retargeted by the builder | 11,788 |
| Relocated bytes | 577,795 of 1,375,712 free |
| Skipped pointer sites (unsafe: graphics block, table base, header) | 3 |

Translation was done in 235 reviewed batches with a pinned PokeAPI glossary
for official Nintendo terms. Every entry still carries `review: "ai"` and the
batch that produced it; nothing pretends to be reviewed.

German is **9.7 % longer** than the English source on average (median +6.7 %).
That is the whole problem in one number: **62 % of the entries no longer fit
their original byte slot**, so two thirds of the translation depends on the
relocator and on retargeting pointers correctly.

### The build

`glyphwerk l10n build` turns the checked catalog into a ROM:

- in-place whenever the encoded target fits the string's **own** source
  footprint (4,102 entries, 4,516 copies),
- otherwise one shared relocated stream per entry, with only verified pointer
  sites retargeted (7,979 entries, 8,490 copies),
- binary gates (`gfx_pointers`, `rom_header`, `pool_targets`) all at zero,
- byte-for-byte read-back of every changed entry,
- deterministic output: `9fa49531…d788` on two fresh runs and on the shipped
  text ROM.

The text-only build is `pokemonradicalred_v41_de.gba` (`9fa49531…d788`); the
graphic edits are applied on top of it. Each graphic build adds one sheet; the
newest is release 1.0.15 (`e7025808…`, patch
`radicalred_v41_de-1.0.15.bps`): 1.0.14 adds all six GBA-Link help pages, 1.0.15
turns the ending screen's `THE END` into `ENDE`. A sheet that has to grow (the
badge label did) is relocated and its pointer rewritten, which is why the build
number keeps rising: every step is one proven edit, not a rebuild.

`glyphwerk gfx completion` joins inventory, coverage audit, obj-frame screen
scan, asset diff and the status file into one verdict, and it does not paint a
picture prettier than the data: 13 text sheets, 6 `played`, 6 `decoded` out of
the shipped ROM and transcribed back cell-exactly, 1 composed pixel-identically against the
English strip, and `graphics_complete: false` as the verdict — because the
copyright strip needs the credits and five Link pages plus the ending screen need
a second console or the hall of fame. Every one of the 13 has a per-pixel proof,
and the verdict names the tier instead of calling an unplayed screen unproven.
The letterform scan closes the other direction: at 20 distinct shapes no
unexplained tileset survives, so no untranslated text sheet hides behind the
14 weaker leads.

A screen is two compressed streams, a tile block and a 32x32 tilemap, and an
inventory of sheets alone sees only half of it: rendered without its map a sheet
is a scrambled grid, which is why the first pass reported zero readable text
screens. `glyphwerk.gfx.screen.find_screens` finds the pair by shape (two adjacent
pointers; the second stream exactly `0x800` bytes; every entry naming a tile the
first stream holds). On the shipped build it finds 18 screens, 7 of which read
back as text, and all 7 are translated: all 20 German lines come back out for
exactly the letters that were painted, because one 41-letter alphabet measured on
the English build reads them run by run and reports the x of any letter it cannot
match instead of a confidence score. The other 11 screens are pictures and diagrams
(the copyright strip among them, proven at pixel level), not misses.

### Graphics

Text is not the whole game. Eighteen graphics carry baked text instead of
strings. Thirteen are translated, five are documented as not needing or not
allowing an edit:

| Graphic | Before | After | Proof |
| --- | --- | --- | --- |
| Trainer card title | `TRAINER CARD` | `TRAINERPASS` | framebuffer + decoded layer OCR, from a state taken before the screen |
| Trainer card badge label | `BADGES` | `ORDEN` | framebuffer pixels, BG-layer IoU 1.000, VRAM strip identical |
| Title screen | `PRESS START` | `DRÜCKE START` | framebuffer + layer OCR + local vision check |
| Summary labels | `PKMN` / `INFO` … | `POKéMON` / `DATEN` … | framebuffer + tile match against the sheet |
| Summary field plaques | `ATTACK` / `DEFENSE` … | `ANGRIFF` / `VERT.` … | in-ROM replay: the German plaques re-render pixel-identically |
| Copyright strip | `©2004 GAME FREAK inc.` | German line ending at 573 of 616 px | offline only (needs the credits); the strip is *measured*, not hand-set: 65 runs for 65 letters, `fit` reproduces 348 text columns with 0 deviating pixels. The shipped German sheet is also the recipe's own output: recomposing it from the shipped English sheet gives 616x8 pixels with 0 differences, so the sheet is provable without reaching the credits |
| GBA link warning | `SENDING...` / `PLEASE WAIT.` … | `Es wird gesendet...` / `das Linkkabel trennen.` | on screen (VRAM match) + cell-exact transcript of the sheet decoded back out of the built ROM |
| GBA link error | `Please connect the systems` … | `Bitte die GBA Systeme wie im Bild oben verbinden.` | cell-exact transcript of the sheet decoded back out of the built ROM; the screen itself needs a second console, so it stays **offline only** |
| GBA link power (`START`+`SELECT`) | `Please turn on the power of…` | `Bitte das Pokémon mit START und SELECT einschalten, dann muss das Bild wie oben erscheinen.` | offline only (second console); replay of the shared font reproduces the English source pixel for pixel, and the same alphabet reads the recomposed German back letter for letter |
| GBA link follow | `Please follow the instructions…` | `Bitte den Anweisungen auf dem Bildschirm folgen.` | offline only (second console); same shared font, same replay and transcript proof |
| GBA link failure | `Transmission failure. / Please try again.` | `Senden fehlgeschlagen. / Bitte erneut probieren.` | offline only (second console); same shared font, same replay and transcript proof |
| GBA link berry update | `The Berry Program … will be updated.` | `Nun wird das Beerenprogramm im Ruby/Sapphire Paket erneuert. A: Taste nehmen.` | offline only (second console); same shared font, same replay and transcript proof |
| PC/box atlas | `CLOSE BOX` | `SCHLIESSEN` | harvested 4x7 letters replay the English label pixel for pixel; local vision check reads the German |

Five more are `skip` with a reason: the `PRESENTS` logo and a digit sheet need
no German, the button diagram and the button glyph sheet only contain
`A/B/L/R/START/SELECT`, which are identical in German, and one 64-tile block
turned out to be a gradient bar with no text at all after two independent
readings. The PC atlas' other four words (`PKMN DATA`, `PARTY POKéMON`,
`CANCEL`, `CLOSE`) are drawn with gradient and dither ink that a per-pixel
repaint cannot reproduce, so only its one flat plaque was changed and the rest
is documented instead of forced.

Two of the offline-only sheets are provably one scene. The credits record at
`0x410CD8` lists the copyright strip (`0x0EAE548`), its 2 KB companion stream,
two palettes and the `THE END` sheet with its tilemap (`0x0410B20` /
`0x0410B94`) together. The game loads that record only while the credits play,
which is exactly why a cold boot never shows either sheet, and why both are
documented as offline. The German build changes one word in the record: the end
sheet moves to `0x0E9AF04` and its pointer follows, while the strip keeps its
original address and its 616x8 output.

Most edits stay **in place** (the regenerated streams are smaller than the
originals) and a pixel diff shows the change is confined to the text strip;
where the German label is longer, the sheet moves into verified free space and
the aligned pointer is rewritten while the old block stays. The method that
made this safe is documented below.

The six Link pages were the one family without a string table, a pointer list or
a readable screen: the game shows them only when two consoles fail to connect.
They were found by scanning all 10,010 compressed graphics for the *letterforms*
the status file already knows (ink bounding box, normalised, 868 donor masks, 29
hits at 12 distinct shapes) and then confirmed by their record layout — each page
is one `(sheet, LZ77 tilemap, palette)` triple in the same table at `0x47A890`.
The shape scan and the record scan agree where it matters: at 20 distinct shapes
every hit is a sheet that is either translated or belongs to one of the 18 found
screens, and the seven screens that survive carry exactly the seven translated
text screens. The 14 weaker leads (12-19 shapes) are sprite sheets whose tiles
share a few shapes with letters, not a whole family.
Two things had to be corrected to read them at all: the tilemaps are themselves
LZ77 streams (`0x800` = 32x32), so an early pass that rendered tiles in a plain
grid reported "no readable text"; and a text line is only 12 rows tall while the
next line starts 16 rows lower, so a 16-row reading band picks up the next
line's ascenders. With both fixed, all six pages share **one baked font: 41
letter shapes, one shape per character, advances 3-7 px, word space 6 px**. The
harvest is checked by replaying it at the measured positions, which reproduces
all 19 English lines pixel for pixel. The German layout then has to fit the
`x=8..232` box and use only letters the font contains — it has no umlauts, no
`K`, no `J` and no hyphen, hence `Pokémon` is set with the original `é`. The
shipped result is reproducible: two runs give the same SHA-256, and a byte diff
against 1.0.13 changes exactly 19,020 bytes in 22 blocks — six table pointers,
six tilemap streams and the newly allocated sheets, nothing else.

Two findings from the second pass are worth stating because they change how
this should be reproduced:

- **A savestate keeps VRAM.** A state captured *while the card is open* shows
  the old English tiles even with the edited ROM loaded, so it cannot prove a
  graphic edit. The proof above opens the card by scripted key presses from a
  start-menu state; only then is the sheet decompressed from the ROM again.
- **The card caption is proportional, not an 8-pixel grid.** Its advances are
  10, 8, 8, 7, 8, 7 pixels. The hand-built edit looks right because it rewrites
  the whole band, but a faithful reproducer has to keep per-glyph advances.
  That is now a reusable module (`glyphwerk.gfx.stripfont`, PR #83) which
  re-renders the original English band byte-identically.

### Native checks

Headless mGBA with savestates; every screenshot is read by local Apple Vision
OCR, never by a remote vision model:

- full intro, start menu, options, bag, help page, trainer card front — all in
  German. The second card variant (the `BADGES` page) is selected
  conditionally from the same routine; its unlock state was not reproduced, so
  it is **not** claimed here.
- German diacritics (`ä ö ü ß é`) render correctly in the game font — proven by
  the intro text, not assumed;
- the standard message box fits **208 px** per line; a 241 px line was cut
  mid-word on the native build, which is how that number was found;
- a page with three lines does **not** scroll: the third line is invisible.

### Distribution: translation as a patch, not a ROM

The German build is distributed as a **BPS patch** plus a small
`index.json`. A real 32 MB pair produced an **895,839-byte patch (2.67 % of
the ROM)**; encoding takes under a second and the decoder reproduces the
patched ROM byte for byte.

`glyphwerk release create` writes the patch, decodes it again before writing,
and merges a deterministic release entry (source size, source CRC32, patch
CRC32, target CRC32, SHA-1/SHA-256, base label). `web/patcher.html` applies it
locally in the browser: the base ROM is read with the File API and never
uploaded; wrong base files and damaged patches are rejected before anything is
written. This is the channel a community release page can use without hosting
a ROM.

### Automated text coverage: what the bot can and cannot prove

The bot instruments record every terminated PCS string that passes through
RAM. The current union covers **103 traces**: **391 of 12,780 catalog entries
(3.059 %)** are matched, 85 of them as a whole buffer. That is page-level
coverage — an upper bound, because a short page such as “Danke!” can match
several entries at once. The number is deliberately strict:

- a page counts only as a whole line, never as a fragment inside a longer word;
- short labels (“Ja”, “Nein”) must be the whole line;
- placeholders such as `[#FD01]` are wildcards because the runtime substitutes
  them before drawing;
- menu labels drawn as tile graphics never appear in a text trace and are not
  credited.

That makes 2.857 % an honest **infrastructure** result, not a translation
metric: the pipeline can observe what the game actually displayed and can name
the strings it did not find in the catalog. The number only grows by playing
the game — every new map, trainer and item is a few more pages.

## What Glyphwerk did — and what it did not

**Did:** extract pointer-referenced text, build and pin a glossary, run
translation batches, audit every line against measured pixel budgets, reflow
pages without changing words or control codes, model planned relocations,
write the ROM with guards, and produce a deterministic report.

**Did not:** choose the German wording on its own authority, review its own
output, translate a single graphics asset without a human-built tile map, or
prove the game is playable end to end.

This distinction matters. Glyphwerk is a toolchain, not an oracle: it makes the
mechanical parts cheap and makes its own mistakes visible.

## What Radical Red contributed back to Glyphwerk

Every gap this 32 MB hack exposed became a merged change. These are the
upstream PRs that exist **because** of this project:

| PR | What the hack forced |
| --- | --- |
| #63 | Onboarding a ROM into a planning profile without guessing addresses |
| #64 | `wram_bpre` in the mGBA harness (bot hooks) |
| #66 | Conservative pointer-text extraction with strict PCS validation |
| #68, #69 | Glossary prefill; hyphens and spaces as the same separator |
| #70 | Planned relocation (`placement: relocate`) in the catalog |
| #71 | Coverage per text category |
| #72 | Window reserves and worst-case placeholder sizes |
| #73 | SHA-pinned PokeAPI snapshot |
| #75 | 1.0.0 packaging |
| #77 | `l10n width`: audit every entry, even without window fields |
| #78 | Onboarding a 32 MB hack as a public planning profile |
| #79 | Case study with the first natively verified graphic edit |
| #80 | This honest progress report |
| #81 | Verified BPS releases and a dependency-free browser patcher |
| #82 | Runtime trace parser + `glyphwerk bot coverage` |
| #76 | `l10n build`: catalog + manifest → ROM, in-place first (reproduces this project's build byte for byte) |
| #101–#106 | Official Pokédex texts from PokeAPI, party reader for the bot, docs pass, link fixes |
| #108 | Battle move choice (power, type, PP) and the cursor probe that tells the battle menus apart |

Three failure classes were discovered here and are now guarded:

1. **`max_bytes` is not a write budget.** For merged duplicate strings it can
   come from a larger copy and reach into the next string. Only the encoded
   source length is safe.
2. **OCR is not proof.** Apple Vision reads noise as words; a graphics candidate
   needs a tile match against a real VRAM dump and a native screen.
3. **"Index ≠ 0" is not ink.** Title and menu art paint their backdrop with a
   non-zero palette index, so a naive layer probe declares every layer equal.
   Comparing real palette colours gives IoU 1.000 for the right layer.

### Does translation "train" Glyphwerk?

Not in the machine-learning sense — there is no model that improves by itself.
What improves is the **corpus of measured behaviour**: 208 px boxes, three-line
pages that do not scroll, umlaut coverage, relocation budgets, palette-correct
layer probes. Each one is now a number or a test that the next hack inherits.
The honest formulation: Radical Red did not train Glyphwerk; it *audited* it,
and the audit was turned into code and tests (454 tests, plus
`ruff`, green on every branch).

## The window was narrower than the audit assumed

Every width check so far used 208 px, the measured standard message box. That is
correct for dialogue and wrong for everything else, and there was no second
number to use: the bag, the move summary and the help screens had never been
measured natively.

The English source turns out to be a usable ruler. Nintendo's own line breaks
show what each window can hold, so the longest English line of a category is a
*lower bound* on its width. Taking the 99.5th percentile of English line widths
(rounded up to 8 px, capped at 232 px because a 240 px screen cannot show more)
gives:

| Category | Window (from source) | German entries wider than that |
| --- | --- | --- |
| move descriptions | 136 px | 816 of 879 |
| dialogue | 232 px | 423 of 5,838 |
| ui / help | 224 px | 198 of 2,663 |
| battle | 224 px | 25 of 687 |
| trainer dialogue | 200 px | 44 of 661 |
| item descriptions | 216 px | 48 of 719 |
| ability descriptions | 200 px | 18 of 293 |
| location names | 120 px | 3 of 128 |

A reflow pass (batch 221) then re-wrapped every entry to the line count and
width of its own English source — provably safe, since the source rendered in
that same window. It fixed 221 entries (114 item descriptions, 72 battle
messages, 29 ability descriptions, 6 move descriptions). The rest cannot be
fixed by moving words around.

The move-description box is the headline: it is only ~136 px wide, not 208.
The 673 entries the previous audit called "over 208 px" have been clipped far
more badly than that, and 817 of 879 German move descriptions do not fit. This
is not something a reflow can fix — German needs roughly 20 characters per line
there, so those texts have to be rewritten tersely, which is real translation
work rather than line breaking.

Everything the source cannot settle (the exact pixel width of each window, and
which entries are drawn in a second, wider window) still needs native
measurement. The point of the table is that it is now possible to aim a pass at
the right number instead of at a guess, and that the remaining work is bigger
than the old audit suggested.

## What the model review found

Five models on OVHcloud AI Endpoints read slices of the catalog (dialogue, UI,
battle, descriptions, names). Their output was not trusted: each finding was
re-checked against the English source, and only meaning errors were kept.
Rewordings that were merely different were dropped, and suggestions that
replaced German UI names with English ones were rejected.

Seven corrections survived (batch 220), all of them in descriptions where a
literal translation shifted the mechanics:

- Shell Bell heals when the holder *deals* damage, not when it is hit;
- Amulet Coin doubles the `Preisgeld`, not `Kampfgeld` (official term);
- multi-strike items raise the number of hits, not the accuracy;
- Quick Claw is a chance to move first, not a guarantee;
- Gear Up sets the gears in motion and strengthens Plus/Minus allies;
- Dragon Fang boosts `Drachen`-type moves;
- the TM/VM help used `beigebracht bekommen`, which is not German.

A sixth pass over dialogue found nineteen more real word-level errors; five were
applied as batch 222 (`Riech ya!` → `Bis später!`, a missing *du*, a stray
hyphen in `Trainerschule`, two wrong prepositions). The reviewer also wanted to
remove the extra page breaks that German needs; that would have put three lines
into a two-line box, so it was rejected — along with a reported typo
"perfunden" that turned out to be the `\p` control code in front of "erfunden".

The other 150+ findings were noise or taste. That ratio is the honest result of
asking models to review a machine translation: useful as a filter, useless as a
reviewer.

## How far is it?

An earlier draft of this section weighted the areas and produced "≈ 45 %". That
number was a guess dressed as arithmetic: the weights were invented, the
inventory of word-carrying graphics comes from one audit and tilesets and sprite
fonts are still unassessed, and the playthrough has no known length.
It is removed. What can be measured is this:

| Area | State | Evidence |
| --- | --- | --- |
| Text drafted | 12,780 / 12,780 | build reproduces byte for byte |
| Text human-reviewed | 0 / 12,780 | every entry is `review: "ai"` |
| Build | deterministic, 0 errors | two fresh runs and the shipped ROM, same SHA-256; binary gates at zero |
| Line width | every dialogue page ≤ 208 px; 1,592 entries in other windows still clip | `l10n width` |
| Graphics | 13 of 18 baked-word assets done, 5 `skip` with a reason, 0 `todo`; proof tier per asset: 6 `played`, 6 `decoded` from the shipped ROM, 1 `pixel` | in-ROM sheet replay per asset, VRAM/framebuffer proof where a screen was reachable |
| Bot playthrough | start → Viridian Forest → **Pewter City**, forced forest trainer beaten, healed at two centres, no badge yet | state chain, no savestate per action |
| Text coverage seen in play | 391 / 12,780 entries (3.059 %), 85 of them complete | 103 traces, union |
| Packaging | BPS patch verified, browser patcher written | decoder reproduces the ROM |
| Hardware test | none | — |

Read it as two independent statements:

- **The mechanical pipeline is finished and reproducible.** Extraction,
  translation, build, audit, reflow and the proven graphics can be re-run on a
  fresh machine and give the same bytes.
- **This is not a release.** Human review is zero, five graphics are documented
  as not editable or not needing an edit, and nobody has played the German
  build to the end. Those are three separate projects, not three percentages.

The 12,780 translations being `review: "ai"` is not a formality: no German
player should see this build before a person has read it.

## Time: what was really saved

- 104,228 words at a professional 2,000 words/day ≈ **52 translator-days** of
  drafting.
- The draft, the build and the audit took **~2 days** of orchestration.
- Reviewing 104,228 words at 4,000 words/day ≈ **26 reviewer-days** — cheaper
  than drafting, but still weeks of work.
- 11,788 pointer retargetings and 7,979 relocations are not work a human should
  do by hand at all; at 30 s per site that alone would be ~98 hours of
  error-prone hex editing.

So the honest claim is not "months saved". It is: *the drafting and the
mechanical rewriting are done; the review is not, and it is the part that
decides whether the result is good.*

## Reproduce it

The commands are public; the game, the catalog and the manifest stay private.

```bash
# 1. Build the private catalog + pointer manifest from your own ROM
glyphwerk extract --rom game.gba --out catalog.json --manifest pointers.json

# 2. Translate (PO/XLIFF round trip or an AI draft you review)
glyphwerk l10n export --catalog catalog.json --out de.po
glyphwerk l10n check  --catalog catalog.json --profile profile.json

# 3. Audit widths against the measured box
glyphwerk l10n width --catalog catalog.json --profile profile.json \
    --window msgbox_standard --exclude-category rom_text --out width.json

# 4. Build and verify
glyphwerk l10n build --catalog catalog.json --rom game.gba \
    --manifest pointers.json --out game.de.gba --report build.json
```

## Method and disclosure

- Text drafted by an AI agent in reviewed batches; every entry marked
  `review: "ai"` with its batch.
- Screenshots read by local Apple Vision OCR only.
- Graphics edits verified against a frame-pair of screenshot and VRAM dump and
  by a local vision check.
- No ROM, save, patch or extracted game text is part of this repository.
