# Glyphwerk web patcher

Static, dependency-free BPS patcher. Open `patcher.html` from any web server
(or GitHub Pages); it works without a build step.

```
web/
  patcher.html          German UI
  patcher.js            BPS apply + CRC32 + SHA-1 (ES module, also runs in Node)
  selftest.mjs          Node cross-check used by tests/test_release.py
  releases/index.json   release list; patches are siblings of this file
  review/               zero-install review workshop (see ../docs/REVIEW_WORKSHOP.md)
```

## Release layout

Put the patch next to `index.json`:

```
releases/
  index.json
  game_de-1.0.0.bps
```

`index.json` is written by `glyphwerk release create`; see
[`docs/WEB_PATCHER.md`](../docs/WEB_PATCHER.md) for the schema and the CLI.

## Integration notes for other patchers

- Import `applyBps` from `patcher.js`; it verifies base size, base CRC32,
  patch CRC32 and target CRC32 before returning bytes.
- Keep the index and the patch on the same origin (or configure CORS on the
  host). The page resolves `patch.file` relative to `index.json`.
- Never upload a ROM or patch from the page. The current UI reads files with
  the File API and keeps everything in memory.
- A community project can copy this folder unchanged, replace
  `releases/index.json`, and link its own download page.

The base ROM is not included and must be supplied by the player.
