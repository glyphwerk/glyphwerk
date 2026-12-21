# ROM diff inventory

`glyphwerk rom diff-inventory OLD NEW` lists every byte that differs between two ROM builds, grouped into regions and classified as text or data. Use it to check that each change is in the changelog and that nothing unplanned slipped in, for example before `glyphwerk release create`.

```
glyphwerk rom diff-inventory old.gba new.gba [--merge-distance 32] [--ops edits.json] [--json inventory.json] [--md inventory.md]
```

- **Regions.** Changed bytes at most `--merge-distance` unchanged bytes apart (default 32) form one region.
- **TEXT.** A region is TEXT when it lies inside one `0xFF`-terminated string that decodes cleanly with `glyphwerk.codec.pcs` in both ROMs (it contains letters or digits, has no undecodable byte and re-encodes to the same bytes). The report shows the whole old and new string at the string's offset. Two changes in one string stay one region.
- **DATA.** Everything else. The report shows offset, length, changed byte count and a short hex view (first 16 bytes) of old and new. Changes in two neighbouring strings that merge into one region are DATA; lower `--merge-distance` to list them separately.
- **Operations coverage.** With `--ops` (a file in the `glyphwerk operations` format) each region is marked `covered` (every changed byte lies inside an operation), `partial` or `uncovered`. The summary also counts operations that changed nothing.
- **Different ROM lengths.** Bytes are compared up to the shorter ROM. The extra bytes of the longer ROM are one final DATA region marked `tail: added` or `tail: removed`.
- **Output.** `--json` and `--md` write files and print a one-line JSON summary; without either, the Markdown report is printed. Exit code 0 on success, 2 on bad input.

The ROMs are only read. Commit inventories of synthetic or public data only, never of a ROM you may not share.
