# Werkstatt (studio)

The Werkstatt is the tab of the [studio](DESK.md) where a translation team works through the texts of a ROM hack:
what is translated, what a person has checked, what is still open, where a text appears and who says it. It runs
locally next to the game; nothing leaves the machine. Its online counterpart for many teams is planned in
[HOSTED_WORKSHOP.md](HOSTED_WORKSHOP.md).

Open a ROM that has a hack profile (tab Profile), then Werkstatt. The first visit reads every text, assigns them to
maps and compares them with the source; that takes a few seconds for a large hack and is cached afterwards.

## What it shows

| Area | What you get |
|---|---|
| Übersicht | texts, translated, checked by a person, open; a progress bar; the same per map, least checked first, with a jump to the map's texts and its context |
| Quelle | a ROM in the source language (usually the original). Each text is compared with the text the same pointer reaches in the source ROM. The source ROM becomes a language profile of the hack |
| Texte | search and list on the left; on the right the text as prose, the source, map and event, findings, the same source sentence translated differently elsewhere (take over a version with one click), and the context form. "Steuerzeichen zeigen" shows the game text with `\n`, `\l`, `\p` and codes instead |
| Prüfungen | the six checks below with their counts and findings |
| Glossar | the team's terms. Official names of Pokémon, moves, items and abilities from PokéAPI count too, once they are loaded under Prüfen |
| Export | every text as one JSON line with wording, readable form, source, state, context and map |

### States

| State | Meaning |
|---|---|
| `offen` | nobody has checked it. Opening or reading a text changes nothing |
| `bestaetigt` | a person confirmed this exact wording ("Passt so: bestätigen") |
| `verbessert` | a person changed it in the studio (text editor, a version taken over) |
| `veraltet` | confirmed once, but the text has changed since (for example a new build); it counts as open again |
| `ki` | confirmed by an AI agent (`"ki": true` in the API). Kept apart, never counted as checked by a person |

"Von Menschen geprüft" is `bestaetigt` plus `verbessert`.

### Context

Six fields per text and per map: Sprecher, Szene, Kontext, Lore und Sprachgefühl, Stimmung, Alter. A map's fields are
the default for its texts; a text's own field wins. Each field remembers who filled it (`mensch`, `ki`, or `spur` for
the live trace), so a team can tell a guess from a decision.

### Checks

| Check | Finds |
|---|---|
| `geteilt` | a text that is the end of another one; changing the outer text in place changes both |
| `breite` | a line wider than the message box (only texts a script shows, where the box is known), "knapp" when it only overflows with a name or value at full length, and characters the game font cannot show |
| `platzhalter` | player, rival and value placeholders that differ from the source (colours and pauses may change with the wording) |
| `unuebersetzt` | a sentence that is exactly the same as in the source |
| `glossar` | a term of the source whose translation is missing. Team terms match regardless of case; official names only as written, with a capital letter and not at the start of a sentence, so `Return` the move is found and `Return to the lab` is not. German declines names, so the stem of each word is enough ("den Roten Edelstein" fits "Roter Edelstein"). A team term wins over the official name |
| `einheitlich` | the same source sentence translated differently. Like the konsistenz-filter of the Unbound team: the glossary goes before the majority; a group that spans several maps or speakers, or mixes "Sie" and "du", gets "Kontext prüfen" and no suggestion |

A finding that is intended can be marked `gewollt` for that text (one term of the glossary check, or the whole
check); the check then stays quiet there.

### Search

Words search text, source, address, map and speaker together. Filters, combinable:
`karte:` (name or `3.1`), `sprecher:`, `status:` (`offen`, `bestaetigt`, `verbessert`, `veraltet`, `ki`, `geprueft`),
`quelle:`, `text:`, `adr:`, `pruefung:` (a check name), `kontext:ja|nein`. A bare address jumps to that text.
Quotes keep words together: `karte:"Route 3" status:offen`.

## API for scripts and AI agents

All calls go to `http://127.0.0.1:<port>/api/` with the header `X-Glyphwerk-Token` (shown in the studio window).
A ROM with a hack profile must be open (`POST rom/open`).

| Call | What it does |
|---|---|
| `GET werkstatt/status` | source, language profiles, statistics, field and check names |
| `GET werkstatt/statistik` | statistics only |
| `POST werkstatt/quelle` | `{"crc32": …}` of a language profile, or `{"pfad": …, "sprache": "en"}` for a new source ROM; `{}` removes it |
| `GET werkstatt/karten` | progress and context per map |
| `GET werkstatt/texte?q=&ab=&n=&experte=1` | search (max. 500 per page); each row has state, map, context and the names of its findings |
| `GET werkstatt/text/<adr>` | one text with source, findings, consistency group, context with what comes from the map |
| `POST werkstatt/bestaetigen` | `{"adressen": [...], "wer": "Name"}`; `"ki": true` for an AI agent |
| `POST werkstatt/oeffnen` | `{"adr": …}` takes a confirmation back |
| `POST werkstatt/kontext` | `{"adr": …}` or `{"karte": "3.1"}` with `"felder": {…}`; `"quelle": "ki"` marks AI-filled fields |
| `POST werkstatt/gewollt` | `{"adr": …, "pruefung": "platzhalter" \| "glossar:Begriff", "an": true}` |
| `GET werkstatt/pruefungen?nur=&ab=&n=` | counts per check; with `nur` the findings of one check |
| `GET` / `POST werkstatt/glossar` | read or replace the team glossary: `{"begriffe": [{"quelle", "ziel", "notiz"}]}` |
| `GET werkstatt/export` | all texts as JSON lines |

Changing a text goes through `POST edit` with `{"table": "texts", "adr": "…", "text": "…"}` (prose, breaks are set by
the studio) or `"raw"` (game text), as in the text editor; the text is then `verbessert`.

The functions behind the endpoints are plain Python in `glyphwerk/desk/werkstatt.py` (`build_rows`, `with_edits`,
`statistics`, `checks`, `search`, `Store`), so a script can use them without the studio running.

## Storage

Everything lives in `werkstatt.json` in the hack profile folder (`~/.glyphwerk/desk/hacks/<hack>/`, or under
`GLYPHWERK_HOME`), written atomically: source, state per text, context per text and map, intended findings, team
glossary. Text changes stay in the profile's `edits.json` as before. Neither file contains the ROM.

## Limits

* The map of a text is found through the script that shows it. Menu, table and battle texts have no map.
* A pointer that happens to land in the middle of another text is left out (not a text); `build_rows(...,
  bruchstuecke=True)` keeps them.
* "Translated" means "differs from the source". A name that is the same in both languages counts as not translated,
  a sentence that is the same is reported by `unuebersetzt`.
