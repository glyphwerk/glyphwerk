# Onboarding a ROM hack

`glyphwerk onboard` turns a local Gen-3 ROM hack into a **planning profile** plus a
count-only discovery report. It is the first step for a build that has no maintained
profile yet: it records what the bytes show, and it refuses to invent what they do not.

The command never copies the ROM, decoded game text, save data or offsets into the
report. Run it locally; commit only the profile and the aggregate counts you are
comfortable publishing.

## Usage

```bash
glyphwerk onboard \
  --rom /path/to/your-hack.gba \
  --out profiles/your_hack_draft.json \
  --report reports/your_hack_onboarding.json \
  --profile-id your_hack_draft \
  --title "Your hack (draft profile)"
```

`--out` and `--report` are created with exclusive semantics. Pass `--force` to
overwrite existing files. `--min-run-bytes` controls the smallest `0xFF` run counted
for free space (default: 64).

The profile starts with `"status": "planning"`. Mutation commands and the native print
gate reject planning profiles, so a draft cannot silently patch a ROM.

## What the scan records

| Area | Counted structure |
|---|---|
| ROM | Size in bytes, SHA-256, four-character game code from the header |
| Free space | Number of `0xFF` runs, total bytes, largest runs, runs above 256/1024/4096 bytes |
| LZ77 | Valid GBA BIOS type-`0x10` streams, referenced valid streams and compressed bytes |
| PCS candidates | Terminated PCS-like byte runs with at least three letters and a 40 % letter share |
| Pointers | 4-byte aligned ROM words, header words, `0F 00 <pointer>` loadpointer candidates, LZ77-referenced words |

The PCS and pointer numbers are heuristic lower bounds, not a promise that every
string or script operand was found. They are meant to answer "is this build shaped
like a Gen-3 text/graphics ROM?" before investing in manual analysis.

## What the draft deliberately leaves empty

The onboarding scan does **not** guess game-specific values. The draft keeps these
fields empty or null until a maintainer supplies them from their own analysis:

- `strcpy_addr` and `font_widths_table`
- `script_banks`
- `windows` and `buffer_max_px` (the standard GBA buffer defaults are present, but no
  game window is claimed)
- `wram_bpre`

The report lists the same fields under `remaining_manual_fields`. The profile also
reserves the ROM header (`0x00000000..0x00000200`) and records the Western character
table identifier `gen3_pcs_western`; that identifier describes the codec, not proof
that the hack's font uses the same glyphs.

## Promotion checklist

1. Pin the exact input: keep the SHA-256 from the report next to the profile.
2. Confirm the game code alone is not an identity. FireRed and many hacks share
   `BPRE`; never infer offsets from the header code.
3. Locate `strcpy`, the font advance table, script banks and runtime buffers in that
   exact build and fill the profile fields.
4. Verify the windows and buffer widths in game and add native-print receipts.
5. Run the binary gates on a patched copy and confirm every finding is understood.
6. Change `"status"` to `"verified"` only after the pinned build passes the gates and
   the native screenshots have been reviewed.

## Safety and repository hygiene

- Do not commit ROMs, saves, savestates, BPS/IPS patches or dumped game text.
- Keep onboarding reports to structural numbers, hashes and counts. The scan itself
  never emits decoded text or offsets.
- A profile is a public description of a build, not a distribution channel for it.
- The CI demo uses a synthetic 64-KB ROM only. Real hacks stay on the maintainer's
  machine.

See the [game profile schema](GAME_PROFILE_SCHEMA.md) for every field and the
[language profile planning guide](LANGUAGE_PROFILES.md) for promotion requirements.
