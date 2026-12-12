# Review workshop without installation

`web/review/` is the community side of review: a static page, ten cards, two
verdicts (`Passt` / `Ändern`), no account and no Python installation for reviewers. The reviewer
exports decisions by **downloading** a JSON file; there is no automatic upload.

The local workshop (`glyphwerk l10n review`) is the opposite: it runs on the
reviewer's machine and can show live checks. It is the better tool for a team.
The static page is for people who will never install anything, which is most
of a community.

```
cards.json  ──►  web/review/index.html  ──►  review_decisions.json
(private)        (public page code)           (the reviewer sends it back)
```

## The split

| part | where | in git? |
| --- | --- | --- |
| page, styles, logic, tests | `web/review/` | yes |
| invented demo cards | `web/review/demo-cards.json` | yes |
| real cards | built per deployment, next to the page | **no** – game text |

The page must never contain game text, so it fetches `cards.json` from its own
directory. Without that file it falls back to `demo-cards.json` and shows a
banner, so the page can be opened from a checkout and still works.

For a review link that must work without any server, `build-standalone.mjs`
(in `web/review/`) writes a single HTML file with the payload and the module
inlined; `file://` then works because nothing is fetched. See "Serving it".

## Build the cards

```sh
python -m glyphwerk.cli l10n review-pack \
    --catalog l10n/radicalred_v41/catalog.de.json \
    --rom rom/pokemonradicalred_v41.gba \
    --out /srv/review/cards.json
```

`--rom` is the base ROM the catalog was extracted from. Its file name, size
and SHA-256 travel in `cards.json`, and the page prints them above the cards
(`Quelle: pokemonradicalred_v41.gba · 32,0 MiB · SHA-256 679d112cdfe6…`). A
reviewer must know which build the string ids belong to. Without `--rom` the
pack still builds, but the page then shows a warning that the origin is
unknown, and the command warns on stderr.

Only entries with a target become cards: a card without a translation has
nothing to judge. The order is a stable pseudo-random spread keyed by the
catalog hash – digesting the id separates neighbours, so the first ten cards
are not ten variations of the same phrase, and an unchanged catalog keeps the
order a reviewer can resume.

Ship fewer cards or skip what an export already decided:

```sh
python -m glyphwerk.cli l10n review-pack --catalog … --out cards.json \
    --skip review_decisions.json --limit 500
```

`--skip` accepts the workshop export (`{"decisions": {...}}`) and a plain id
list (`["str.…"]`), so the next deployment does not show the same cards again.
Only ids that exist in the catalog are counted.

## What the page does

- One sitting is ten cards, then a summary and the button for the next ten.
- The German draft is shown twice: raw escapes (`\n`, `\l`, `\p`, `[#FD01]`)
  and laid out the way the game breaks lines and pages.
- The English source is hidden behind *Quelle (EN) anzeigen*. A reviewer who
  knows the scene can judge the German alone and reveal only when unsure.
- `Ändern` opens a comment field, because "needs work" without a proposal is
  not actionable.
- Verdicts and comments live in `localStorage` under one key; a rebuilt catalog
  (different `catalog_sha256`) drops the verdicts and keeps the name.
- Nothing leaves the browser until the reviewer downloads the JSON and sends
  it back through the channel they were invited on. There is no upload.

## Export format

```json
{
 "format": "glyphwerk-review-decisions/1",
 "catalog_sha256": "…64 hex…",
 "language": "de",
 "counts": {"ok": 12, "fix": 3},
 "decided": 15,
 "entries": 12780,
 "reviewer": "name for the credits",
 "decisions": {"str.018c4b": "ok", "str.094e12": "fix"},
 "comments": {"str.094e12": "freiwillig, nicht Pflicht"}
}
```

`decisions` is the part the apply step needs: id → `ok` or `fix`, plus the
catalog hash so a decision set can never be applied to a different catalog by
accident. Extra keys are informational and may be ignored.

## Serving it

Any static host. Keep `index.html`, `review.js`, `cards.json` and optionally
`demo-cards.json` in one directory; the page only fetches those two names.
No cookies, no third-party requests, no analytics.

### One file that opens from disk

`file://` blocks ES modules and `fetch`, so index.html on its own shows
nothing. The builder produces one self-contained page instead:

```sh
node web/review/build-standalone.mjs cards.json review.html
node web/review/build-standalone.mjs --demo demo.html
```

The built file inlines the validated payload as
`window.__GLYPHWERK_CARDS__` before the module, so `load()` never fetches.
It contains game text and therefore stays out of git, exactly like
`cards.json`. Verdicts and the export work the same; on an opaque
`file://` origin the browser may refuse `localStorage`, in which case a
sitting still works but does not survive a reload.

The page carries `noindex`: a workshop is a link for invited reviewers, not a
search result.

## Tests

```sh
node web/review/review.test.mjs          # escapes, layout, session, export shape
pytest tests/test_review_cards.py        # ordering, skip, limit, no aliasing
```

Both use synthetic strings only.

## Task #156: repeatable synthetic Atlas → Studio → quick review smoke test

The hosted-workshop first task must use **only generated demo data**. The
following commands describe the public CLI path through the existing components;
never add the generated SQLite database, cards or translations to Git.

```sh
# From the repository checkout (use disposable synthetic files):
glyphwerk atlas demo demo.db --texts 300 --seed 1
glyphwerk atlas query demo.db --stats
glyphwerk atlas check demo.db

glyphwerk studio open demo.db --rom-label 'DEMO 1.0' --user demo-reviewer
# Visit the loopback Studio URL; stop the process before continuing.

glyphwerk studio export demo.db catalog --rom-label 'DEMO 1.0' \
  --user demo-reviewer --scope translated --exports exports
# Use the catalog_...json path printed by the previous command:
mkdir -p /tmp/quick-review
glyphwerk l10n review-pack --catalog exports/catalog_translated_001.json \
  --out /tmp/quick-review/cards.json --limit 10
cp web/review/{index.html,review.js} /tmp/quick-review/
python -m http.server 8768 --bind 127.0.0.1 --directory /tmp/quick-review
# Visit http://127.0.0.1:8768/ to review ten generated cards.
```

The review pack intentionally omits `--rom`: the demo creates a synthetic
hash registration, **not** a game ROM file. The quick review page therefore
warns that ROM provenance is unknown. That is correct for this test.

CI exercises this entire path automatically in `tests/test_hosted_task1.py`,
including a live local Studio HTTP response, JSON card count and hash,
and a local HTTP server for the static page. To run focused checks:

```sh
pytest -q tests/test_hosted_task1.py tests/test_atlas_demo.py tests/test_studio.py tests/test_review_cards.py
node web/review/review.test.mjs
ruff check glyphwerk tests examples
```

Current quick-review limitations, addressed by later hosted-workshop tasks:
- Cards from `l10n review-pack` do not yet include context, vote weights,
  or per-card `machine` markers; **#170 (task 15)** covers the browser card
  and AI/progress improvements. The tests do **not** treat a verdict as approval.
- Browser decisions are downloaded to the reviewer; they are not imported into
  Studio automatically. Guarded exchange and human acceptance are **task 14**.
- Demo files must stay private to the temporary local run; only synthetic
  fixtures belong in this public repository.
