"""CLI entry point for ``python -m glyphwerk.script``."""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from glyphwerk.script.chat import build_chat_graph, chat_to_dict, render_chat_markdown
from glyphwerk.script.lang import compile_script, decompile_script, format_script, parse_script


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m glyphwerk.script")
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_dec = sub.add_parser("decompile", help="Decompile a Gen-3 event script from a binary file")
    p_dec.add_argument("rom", type=Path)
    p_dec.add_argument("offset", help="Entry offset (e.g. 0x001000)")

    p_comp = sub.add_parser("compile", help="Compile a Glyphwerk Script DSL file")
    p_comp.add_argument("source", type=Path)
    p_comp.add_argument("--base-offset", default="0x001000")
    p_comp.add_argument("--max-px", type=int, default=208)
    p_comp.add_argument("--max-lines", type=int, default=2)

    p_chat = sub.add_parser("chat", help="Render a branching chat view from a Script DSL file")
    p_chat.add_argument("source", type=Path)
    p_chat.add_argument("--format", choices=("markdown", "json"), default="markdown")

    args = parser.parse_args(argv)
    if args.cmd == "decompile":
        rom = args.rom.read_bytes()
        prog = decompile_script(rom, int(args.offset, 0))
        sys.stdout.write(format_script(prog))
        return 0
    if args.cmd == "compile":
        src = args.source.read_text(encoding="utf-8")
        res = compile_script(
            src,
            base_offset=int(args.base_offset, 0),
            max_line_px=args.max_px,
            max_lines=args.max_lines,
        )
        print(
            json.dumps(
                {
                    "entry_offset": f"0x{res.entry_offset:06X}",
                    "total_bytes": res.total_bytes,
                    "blocks": {k: f"0x{v:06X}" for k, v in res.block_offsets.items()},
                    "payload_hex": res.payload.hex(),
                },
                indent=2,
            )
        )
        return 0
    if args.cmd == "chat":
        prog = parse_script(args.source.read_text(encoding="utf-8"))
        graph = build_chat_graph(prog)
        if args.format == "json":
            print(json.dumps(chat_to_dict(graph), ensure_ascii=False, indent=2))
        else:
            sys.stdout.write(render_chat_markdown(graph))
        return 0
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
