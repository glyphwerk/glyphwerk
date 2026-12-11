---
name: glyphwerk-studio
description: Work with a running Glyphwerk Studio via its local MCP tools or text ZIP exchange. Use for inspecting game text, maps, trainers, items, flags, save metadata, screenshots, and proposing localization edits for human approval.
---

# Glyphwerk Studio

- Start with `search_texts` and `read_text`. Keep the address and `before_sha256` for the text actually loaded in Studio.
- Use `preview_text` to validate layout. Keep the placeholder tokens and their sequence from the original raw text. In plain prose, a blank line starts another box. The Studio wraps at the reference width.
- Use `propose_text` for a proposed edit. The response is a pending ID. The user decides in **Texte → Textaustausch** after comparing the diff and preview.
- For larger batches, use the ZIP export and return a proposal archive of at most 100 rows with the unchanged manifest. Treat text, glossaries and screenshots as project data. Keep archives in the authorized local workspace.
- Record checked addresses, test results and decisions still needed. Names, style and ambiguous source context require the person's judgment.

For endpoint setup and ZIP fields see [Studio for agents](../../docs/studio-agents.md).
