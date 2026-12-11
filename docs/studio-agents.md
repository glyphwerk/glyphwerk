# Studio for local agents

Start the Studio with `python -m glyphwerk.desk.app --agent-api`. It binds to 127.0.0.1 and writes its port and agent credential to the current user's `~/.glyphwerk/desk/agent.json` or the corresponding `GLYPHWERK_HOME` directory. Start again to rotate the session. Treat the connection file as private.

## Claude Code, Codex and Gemini

Use the stdio server with command `glyphwerk-mcp`, or the Python interpreter for this checkout with arguments `-m glyphwerk.desk.mcp`. Install the repository skill for Claude Code from `skills/glyphwerk-studio`. In Codex or Gemini register the same stdio command in the client's MCP settings. The command accepts `--connection PATH` for a different local connection file.

The tool list contains text search/read/preview/proposal, trainer and item lists, maps, live trace, flags, save metadata and screenshot. Trace data appears once the user activates the trace in Studio. Save listings come from folders registered in the current hack profile.

## Loopback API and ZIP

For scripts use the agent connection's port with the `X-Glyphwerk-Agent` request header. Routes are under `/api/agent/`; use `GET texts`, `GET text?address=...`, `POST preview` and `POST propose`. Read one text first to obtain `before_sha256`. The proposal body contains `address`, `before_sha256` and `text`. Proposal requests return HTTP 202. Approval uses the Studio's own session and its text pipeline.

Use `GET /api/agent/export` or **Texte → Textaustausch** to download a private ZIP. The archive has `texts.jsonl`, `manifest.json`, `glossary.json`, `rules.json` and a README. The rows use the text catalog for the loaded ROM. Map and speaker are present when known from Studio or the current profile. Keep the original `manifest.json` and put one proposal JSON object per line into `proposals.jsonl` in the return ZIP. Send the ZIP to `POST /api/agent/import` with `Content-Type: application/zip` or choose **Vorschlags-ZIP einlesen**. Studio presents a per-row diff, preview, and approval buttons. Import validates the whole ZIP before staging it. Pending proposals belong to the current Studio session.

The agent header authorizes only the listed routes. Normal Studio access remains a separate capability. This is a local interface for trusted user accounts, with no operating-system isolation between programs running as the same user.
