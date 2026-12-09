# Studio: the local workshop (v0)

Status: **spec and first prototype** (lane C, issue #114). It is built on the atlas (#112, [ATLAS.md](ATLAS.md)) and uses the exchange format of the online workshop (lane B, #113).

The studio is the workshop every pipeline user runs on their own machine:
- one atlas per hack project, served on `127.0.0.1` only;
- texts and pointer sites are imported straight from the ROM, so it works for hacks that are not public yet;
- the person who owns the hack decides which texts leave the machine and which incoming suggestions are taken over;
- once the hack is released, the shared part moves to the online workshop as an exchange package. The studio keeps working locally.

## Rules

1. **The ROM never leaves the machine.** The studio reads it from one path and registers it by hash. Only `export ops` reads the bytes again, to build and diff them.
2. **The atlas and its edit log are private.** They hold game text. The edit log sits next to the atlas with the same suffix (`game.db` → `game.studio.db`), so the rule that keeps the atlas out of a repository covers the edit log too.
3. **Every edit is a record.** It stores who made it, when, the target it was made against, and whether the text it replaced was an AI draft.
4. **Nothing is overwritten from outside.**
   - A save against a stale base becomes an open suggestion.
   - Rows from an exchange package always land in the owner's inbox, never directly in the text.
5. **Only what the owner shares is exported**, and only `export ops` turns text into bytes. It runs `l10n build` with its gates, and every operation is checked by applying it again.
6. **AI drafts stay marked** until a human approves them, as in the atlas.

## The four steps

### 1. Import

```
glyphwerk studio import game.db rom.gba --label "EN 1.0" --project my-hack-de --target-language de
```

- Creates the atlas if it does not exist yet, and registers the ROM by hash. The ROM bytes are not stored.
- Extracts texts and pointer sites (`glyphwerk extract`) and imports them (`atlas import catalog`).
- Running it again on the same ROM only updates. A new build of the hack is imported as a new ROM with `--parent`.
- Context, maps and scripts come from the atlas importers:
  - `atlas import jsonl` for project adapters;
  - the bot's world database for maps, through the atlas bridge in lane D.

  The studio shows whatever is in `context` and `map` next to each line.

### 2. Edit

```
glyphwerk studio open game.db --rom-label "EN 1.0" --user ana --profile profile.json [--rom rom.gba] [--glossary g.json] [--style s.json]
```

- **Views:** all, untranslated, AI drafts, with errors, edited here, shared, inbox. Search covers key, source, target, place and speaker.
- **Live checks** are those of `l10n check` and the review app: encoding, control codes, byte budget, window width and lines, glossary and team style rules.
  - A text with a text pointer site may grow, because the build relocates it. Its budget overrun is a warning.
  - A text without a pointer site may not grow. Its budget overrun is an error.
- **Save:**
  - The browser sends the target it was showing as `base`.
  - If the text changed meanwhile, the save becomes an open suggestion and nothing is overwritten.
  - Otherwise the atlas gets an accepted `suggestion` row (the author's handle, `machine`), the text gets the new target, and the edit log gets the base.
  - A human edit of a `reviewed` text sets it back to `translated`, because the review was for the old wording.
- **Approve:** status `reviewed`, AI mark cleared. Refused while a check reports an error, and also refused for a spoken line without speaker, speaker gender and tone (atlas rule 7). Those fields count per text, so one complete context row is enough.

### 3. Decide (owner)

- **Share / unshare:** the owner's decision which texts may leave the machine.
- **Inbox:** suggestions from exchange packages and stale saves, shown side by side with the current target. Each one is taken over (applied as a new edit, author kept) or rejected. A suggestion made for another source text cannot be taken over.

### 4. Export

```
glyphwerk studio export game.db exchange --rom-label "EN 1.0" --user ana
glyphwerk studio export game.db ops      --rom-label "EN 1.0" --user ana --rom rom.gba --scope edited
glyphwerk studio export game.db catalog  --rom-label "EN 1.0" --user ana --scope translated
glyphwerk studio export game.db style-pairs --rom-label "EN 1.0" --user ana
glyphwerk studio receive game.db package.json --rom-label "EN 1.0" --user ana
```

Exports go to a folder (`--exports`, default `studio_exports`) and never overwrite a file.

| Export | Content | Goes to |
|---|---|---|
| `exchange` | shared texts as a `glyphwerk-exchange` v1 package (below) | online workshop, another studio |
| `ops` | the selected texts built into the ROM by `l10n build` with its gates. The result is a SHA-pinned operation file that `glyphwerk operations` accepts, recorded in the atlas as an `operation_set` | the project's build chain |
| `catalog` | schema-1 catalog plus manifest, made from the atlas | `l10n build`, `l10n check`, PO/XLIFF |
| `style-pairs` | human corrections of AI drafts: source, draft, final, author (JSON lines, private) | a style learner before the next batch of AI drafts |

`--scope` chooses the texts:
- `edited`: changed in this studio;
- `shared`: shared by the owner;
- `translated`: every text with a target.

`export ops` is refused when the ROM is not the atlas ROM, or when `l10n build` reports a problem. It is also refused when the operation file does not reproduce the build byte for byte.

## Exchange format v1 (with the online workshop)

The same file in both directions. It is agreed with the online workshop concept (lane B).

```json
{
  "format": "glyphwerk-exchange", "version": 1,
  "project": "my-hack-de",
  "rom": {"label": "EN 1.0", "sha256": "…"},
  "created_at": "2026-12-08T20:00:00Z", "author": "handle",
  "rows": [
    {"table": "text", "rom": "EN 1.0", "address": "0x1A2B3C", "target": "…", "status": "translated", "machine": 0,
     "base": {"source_sha256": "…", "target_sha256": "…"}},
    {"table": "suggestion", "rom": "EN 1.0", "text_address": "0x1A2B3C", "target": "…", "author": "handle", "machine": 0}
  ],
  "operations": [{"name": "ops.json", "sha256": "…"}]
}
```

- `source_sha256` and `target_sha256` are SHA-256 of the text in Glyphwerk notation (UTF-8). For "no target", the hash is that of the empty string.
- `base.target_sha256` is the target the first unexported edit was made against. A receiver whose current target has that hash gets a clean update. Any other hash is a conflict and is shown as one.
- A row whose `source_sha256` differs from the receiver's source is rejected and counted, for example after a new ROM version.
- A `text` row without `base.source_sha256` is refused and counted as `no_base`: nothing would show that it translates today's source. `suggestion` rows have no `base` in v1 yet, so for them the hash is checked only if it is there. Adding it to `suggestion` rows is proposed for the format.
- The exporter marks rows as exported only after the package file has been written. A failed write leaves them unexported, so the next package carries the same base.
- `machine` on an incoming row is the sender's claim. The studio keeps it as given; every incoming row lands in the inbox anyway.
- The studio reads `text` and `suggestion` rows and counts other tables as ignored. Votes stay online.
- Operation files travel only as a name and hash. The file stays in the private project repository.

## Edit log (sidecar, until atlas v1)

Three things are kept next to the atlas in `game.studio.db`, attached to the same SQLite connection, so that one save changes both files in one transaction:
- the base target of an edit;
- who decided an inbox item;
- the share list.

| Table | One row is |
|---|---|
| `edit` | an edit, approval, suggestion or decision: text, author, `machine`, base target and its AI mark, new target, source hash, state (`applied`, `open`, `accepted`, `rejected`) |
| `share` | a text the owner shares, and when it was last exported |

The atlas already has `suggestion.decided_by` and `decided_at`, and the studio fills them. If it also gains `suggestion.base_target` and `project.visibility` (proposed in the #119 review), the edit log moves into the atlas. The sidecar then becomes a migration source.

## Security

Same model as the review app:
- binds to `127.0.0.1` only;
- random session token in the page;
- local `Host` header required;
- JSON only, at most 256 KB per request;
- no external resources, and a strict Content-Security-Policy.

One server thread serves one SQLite connection. The user is a handle; an e-mail address is refused.

## Not in v0

- Editing context (speaker, gender, tone) in the studio. It is the first v1 item, because rule 7 blocks approving spoken lines until these fields exist. Until then they come in through `atlas import jsonl`.
- A map view. The atlas has map rows, but they carry no warp destinations yet; see the #119 review.
- Jobs, MCP tools, a hub, accounts and roles inside the studio. The owner is whoever runs it.
- Votes. They are an online workshop feature.
- A style learner. v0 only exports the pairs it needs.

## Probe

Probe on a private atlas of a 32 MB FireRed-based hack: 6 ROMs, 36,416 texts, 9,192 context rows. The numbers are counts only; no data in this repository.

| Step | Result |
|---|---|
| open, first page (100 of 18,640 texts) | 0.06 s |
| search | 0.08 s |
| "with errors", first 100 | 3.4 s |
| save, save, stale save | applied, applied, inbox |
| exchange export of one shared text | 1 row |
| `export ops` of one edited text against the base ROM | 1 operation, applied again byte for byte, 14 s (most of it is `l10n build` on 32 MB) |
| catalog of all 17,211 translated texts | 0.14 s, of which 2,699 have no pointer site in the atlas |
