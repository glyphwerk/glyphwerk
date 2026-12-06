# Guarded localization changes

Keep the legally obtained base ROM and screenshots on your machine. Commit operations and test fixtures built from synthetic data only.

## In-place changes

`glyphwerk operations --base base.gba --operations edits.json --line port --profile profiles/firered_bpre.json`

An operation set contains `input_sha256`, `output_sha256`, and an `ops` array. Each operation has an `offset` (decimal integer or `0x` string), `expected_hex`, and `replace_hex`. The last two fields must have the same byte length and include padding when the patch uses it. You can group sets in a top-level `lines` object and select one via `--line`. Both hashes, original bytes, protected header, ROM bounds and non-overlap are checked before output. `--out` creates a new file only after these checks and the pointer review pass.

### Chains of operation files

Keep each self-contained change in its own operations file, for example one file per language-specific runtime patch, and apply them in order:

`glyphwerk operations --base base.gba --operations 01_names.json 02_menus.json 03_battle.json --line port --out patched.gba`

Each file's `input_sha256` must equal the previous file's `output_sha256`, so a missing, repeated or reordered file stops the chain. Every step gets the same guard and pointer review as a single file. Give `--review` either not at all or once per operations file, in the same order. The JSON report lists every step with its file name, operation count, changed bytes, input and output hash and its pointer candidates. Glyphwerk stops after the first step that is not accepted and writes `--out` only after the last step passed, so a chain never leaves a half-patched ROM. With one file the report keeps its single-file form.

### Pointer review

The audit lists any candidate word pointing into an edited range, including its first byte, in the resulting ROM. Each review in `--review` is an item in `references` with `source`, `target` and `classification`. Both addresses are file offsets. Classify real interior references as `table`, `script` or `literal`. They block writes, as do unknown candidates. Use `data` for a proven incidental byte pattern. Use `entry` for a proven, still valid reference to the first byte of a complete replacement. An operation starting partway through a string does not establish a new entry. Keep the reason in your review. For a guarded change to an existing literal, include the old and new literal words as their own operation. The scan covers listed ranges only. If you edit a whole string, list the entire slot including its terminator so references into conserved bytes are visible too.

## Native print gate

`glyphwerk native-print --rom candidate.gba --profile profiles/firered_bpre.json --plan print-plan.json --receipt print-results.json --evidence-dir captures`

The plan contains `cases` with `id`, `window` (profile key), `text` (PCS notation), and optionally `expected_rendered` (for expanded buffers) and `scroll_expected` (default `false`). The local emulator probe opens the actual window and records rendered text, width in pixels, space from the text origin to the inner right edge, visible line count, scroll behavior and a screenshot. Save `rom_sha256` for the ROM actually loaded and one `cases` entry per ID with `text`, `width_px`, `available_px`, `lines`, `scroll_expected`, `image` and `image_sha256`. The receipt's `scroll_expected` records whether scroll or paging was observed. Paths are relative to the evidence directory. `--font-widths` selects the measured width table when the default font differs. Run the print capture in both regular and worst-case placeholder states.

The gate compares a complete plan against actual recorded results, checks encoding and widths, and binds local evidence to the exact candidate. The game profile retains its worst-case buffer limits when you select a custom font. For deliberate paging, the static limit applies to each page and the native receipt records the maximum visible line count. Keep the runnable capture script and a negative control with the test case.
