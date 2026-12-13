# Story & Event Script Editor Engine

`glyphwerk.script` provides a clean-room, MIT-licensed decompiler, high-level compiler, and branching chat projection for GBA Gen-3 event scripts:

- **High-Level Script DSL (`glyphwerk.script.lang`)**: Converts raw event script bytecode (`0x08XXXXXX` bus pointers, PCS strings, and movement lists) into readable labeled blocks and compiles edited scripts back to binary payloads or SHA-256-guarded operation specs (`glyphwerk.rom.operations`).
- **Branching Conversation Chat View (`glyphwerk.script.chat`)**: Projects a script program into a structured `ChatGraph` of dialogue bubbles, Yes/No prompts, multichoice branches, state condition gates, and side-effect badges (`giveitem`, `setflag`, `move`), and writes bubble text edits straight back into the underlying AST with proportional pixel-width validation.

## High-Level DSL Example (Synthetic)

```text
@entry:
  lock
  faceplayer
  if flag(0x0100) == 1 goto @already_helped
  say "Hello traveler!\nNeed a Potion?" (kind=yesno)
  if last_result == 1 goto @give_potion
  say "Safe travels!" (kind=npc)
  release
  end

@give_potion:
  giveitem 0x000D, 1, obtain_item
  setflag 0x0100
  say "Use it wisely!" (kind=npc)
  release
  end

@already_helped:
  say "Hope that Potion helped!" (kind=npc)
  release
  end
```

## Safety Gates at Compile Time

1. **PCS Encoding Gate**: Rejects any string containing unencodable characters before emitting bytes.
2. **Proportional Pixel-Width Gate**: Checks every dialogue and battle string against `glyphwerk.codec.width.lint_text` (default `208 px`, `2` lines per initial window; signs allow multi-line layout).
3. **Byte-Budget & Free-Pool Allocation**: Enforces optional `max_bytes` limits or automatically allocates an aligned `0xFF` free-space slot in a synthetic/target ROM buffer and generates a guarded operation spec.

## CLI Usage

```bash
python -m glyphwerk.script compile path/to/script.gws --max-px 208
python -m glyphwerk.script chat path/to/script.gws --format markdown
python -m glyphwerk.script decompile path/to/synthetic.bin 0x001000
```

Related documentation:
- [Atlas Schema](ATLAS.md)
- [Studio Overview](STUDIO.md)
- [Guarded Release Operations](GUARDED_RELEASE.md)
