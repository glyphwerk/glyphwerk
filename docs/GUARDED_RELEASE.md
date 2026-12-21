# Guarded localization changes

Keep the legally obtained base ROM and screenshots on your machine. Commit operations and test fixtures built from synthetic data only.

## In-place changes

`glyphwerk operations --base base.gba --operations edits.json --line port --profile profiles/firered_bpre.json`

An operation set contains `input_sha256`, `output_sha256`, and an `ops` array. Each operation has an `offset` (decimal integer or `0x` string), `expected_hex`, and `replace_hex`. The last two fields must have the same byte length and include padding when the patch uses it. You can group sets in a top-level `lines` object and select one via `--line`. Both hashes, original bytes, protected header, ROM bounds and non-overlap are checked before output. `--out` creates a new file only after these checks and the pointer review pass.

The audit lists any candidate word pointing into an edited range, including its first byte, in the resulting ROM. Each review in `--review` is an item in `references` with `source`, `target` and `classification`. Both addresses are file offsets. Classify real interior references as `table`, `script` or `literal`. They block writes, as do unknown candidates. Use `data` for a proven incidental byte pattern. Use `entry` for a proven, still valid reference to the first byte of a complete replacement. An operation starting partway through a string does not establish a new entry. Keep the reason in your review. For a guarded change to an existing literal, include the old and new literal words as their own operation. The scan covers listed ranges only. If you edit a whole string, list the entire slot including its terminator so references into conserved bytes are visible too.

### Why the classification matters: one target, two words

The same four bytes can be a pointer or an accident. In this synthetic layout a string sits at `0x300`, and two words hold `0x08000302`, the third byte of that string:

| Source | Bytes before it | What it is | Review |
|---|---|---|---|
| `0x241` | `0F 00` | the text operand of a script command; the game prints from `0x302` | `script`: blocks |
| `0x281` | data table | an incidental byte pattern in a table, never read as an address | `data`: passes |

After the edit at `0x300`, the script would print a cut tail of the new text. The audit therefore lists both words, and the release step only writes when every listed word is reviewed as `data` or `entry`. Reviewing only `0x281` as `data` still leaves `0x241` as `unknown`, so `--out` is not written. Only a layout without the script operand passes with that review. `tests/test_guarded_operations.py::test_only_the_reviewed_data_pattern_lets_the_release_step_pass` checks exactly this with tiny synthetic byte strings.

`glyphwerk l10n build` runs the same audit for every changed string (see `docs/LOCALIZATION_PIPELINE.md`): pass `--pointer-review review.json` with the same `references` format. Only `data` passes there, because an interior word is never the start of a replacement.

## Release acceptance

`glyphwerk release accept --base base.gba --candidate candidate.gba --ops edits.json --patch release.bps --wrong-base other.gba --json accept.json`

Run it before publishing. It answers GREEN or RED (exit code 0 or 1) from three checks:

1. **Changes inside operations.** Base and candidate are compared byte by byte; every difference must lie inside an operation of the `--ops` file (same format as `glyphwerk operations`). Differences outside are listed with their offsets and lengths. A size difference is RED and reported with the tail kind (`added` or `removed`), offset, and length. This catches a build step that touched bytes it was not meant to touch.
2. **Operations match.** Each operation's `expected_hex` must equal the base at its offset and its `replace_hex` the candidate. If the file carries `input_sha256` / `output_sha256`, they must match base and candidate too.
3. **Patches.** Every `--patch` (repeatable) is applied to the base with the built-in BPS reader, in strict mode like `release verify`. The result must be exactly the candidate. Every `--wrong-base` (repeatable) must be rejected by every patch; a patch that applies to a wrong base is RED. If no `--patch` is given, this check is reported as `skipped` and the verdict is formed explicitly from checks 1 and 2 (`verdict_basis`).

`--json` writes the full report: the verdict and one object per check. Use synthetic or private ROMs; the command only reads files.

## Native print gate

`glyphwerk native-print --rom candidate.gba --profile profiles/firered_bpre.json --plan print-plan.json --receipt print-results.json --evidence-dir captures`

The plan contains `cases` with `id`, `window` (profile key), `text` (PCS notation), and optionally `expected_rendered` (for expanded buffers) and `scroll_expected` (default `false`). The local emulator probe opens the actual window and records rendered text, width in pixels, space from the text origin to the inner right edge, visible line count, scroll behavior and a screenshot. Save `rom_sha256` for the ROM actually loaded and one `cases` entry per ID with `text`, `width_px`, `available_px`, `lines`, `scroll_expected`, `image` and `image_sha256`. The receipt's `scroll_expected` records whether scroll or paging was observed. Paths are relative to the evidence directory. `--font-widths` selects the measured width table when the default font differs. Run the print capture in both regular and worst-case placeholder states.

The gate compares a complete plan against actual recorded results, checks encoding and widths, and binds local evidence to the exact candidate. The game profile retains its worst-case buffer limits when you select a custom font. For deliberate paging, the static limit applies to each page and the native receipt records the maximum visible line count. Keep the runnable capture script and a negative control with the test case.
