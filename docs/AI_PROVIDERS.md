# AI drafts with your own API key or a local model

`glyphwerk ai` writes first drafts for untranslated catalog entries. Your team chooses the provider and the model. Glyphwerk checks every draft against the game before it reaches a human.

- **Your own API key:** Anthropic Messages API or any OpenAI-compatible endpoint. The key is read from an environment variable that you name; Glyphwerk never stores it.
- **A local model:** Ollama, a llama.cpp server or a GGUF file (see [Local models](#local-models)). No key needed, and the text stays on your machine.

## Config

Copy [`examples/ai/glyphwerk-ai.example.json`](../examples/ai/glyphwerk-ai.example.json) and keep only what you use:

```json
{
  "providers": {
    "anthropic":  {"kind": "anthropic", "model": "claude-sonnet-5-5", "api_key_env": "ANTHROPIC_API_KEY"},
    "openai":     {"kind": "openai", "base_url": "https://api.openai.com/v1", "model": "gpt-5.5", "api_key_env": "OPENAI_API_KEY"},
    "local":      {"kind": "ollama", "model": "qwen3:8b"}
  },
  "roles": {"translate": "anthropic", "review": "openai"},
  "budget": {"max_calls": 50, "max_prompt_chars": 300000,
             "quota_file": "quota.json", "quota_account": "team-main",
             "stop_at_week_percent": 90, "stop_at_five_percent": 95}
}
```

| Field | Meaning |
| --- | --- |
| `providers.*.kind` | `anthropic`, `openai` (any OpenAI-compatible endpoint) or one of the [local kinds](#local-models). |
| `providers.*.api_key_env` | The environment variable that holds your API key. |
| `roles` | Which provider each task uses. Every team member can keep a personal config with their own models. |
| `budget.max_calls`, `budget.max_prompt_chars` | Hard stop for one run. |
| `budget.quota_file` + `quota_account` | A JSON file with your usage per account, for example exported by your team's usage dashboard: `{"accounts": [{"key": "team-main", "week": {"used": 42.0}, "five": {"used": 10.0}}]}`. The run stops before a call when `week.used` or `five.used` reaches `stop_at_week_percent` or `stop_at_five_percent`. Both windows are optional usage windows in percent (`week` over a week, `five` over five hours); leave out a window you do not track, for example `five` for most API keys. |

Check what is usable on this machine:

```bash
glyphwerk ai providers --config glyphwerk-ai.json
```

## Drafting

```bash
# plan first: batches and prompt size, no calls
glyphwerk ai suggest --config glyphwerk-ai.json --catalog catalog.json --profile profiles/firered_bpre.json --dry-run
# then draft, with the glossary in prompt and check
glyphwerk ai suggest --config glyphwerk-ai.json --catalog catalog.json --profile profiles/firered_bpre.json \
  --glossary terms_de.json --limit 200 --out catalog.json
```

How a draft is accepted:

1. Each batch goes out with each entry's window limits, byte budget, context and the glossary terms that apply.
2. Each answer is checked with `glyphwerk l10n check` rules (encoding, control codes, width and lines per page, byte budget, glossary).
3. Failing drafts are sent back once, together with their findings. Drafts that still fail are not written; the run reports them.
4. Accepted drafts are stored with `"review": "ai"`. PO export marks them `#, fuzzy` and XLIFF export marks them `state="initial"`. A human confirms them in Weblate, Crowdin, Poedit or your review tool, and the import removes the mark.

With `--style style.json` the review team's style rules (sentence length, phrases to avoid, preferred words) go into the prompt, and a draft that still trips one is sent back once with the hints. Style never rejects a draft. See [AGENT_SKILLS.md](AGENT_SKILLS.md) for ready-made agent skills.

With `--brief brief.txt` a short note about the game goes into every prompt: who the player is, who the main characters are, how they address each other, how the game sounds. A model that only sees twenty lines cannot know that.

`--flow 208` separates language from layout: the model gets running text with `¶` for a new page, and Glyphwerk breaks the draft into lines of at most 208 pixels with the game's font (use the width of your message box). Models are bad at `\n`, `\l` and `\p` and cannot measure pixels. Texts whose breaks are content, such as lists and full screens, are sent unchanged. A page that does not scroll (item, move and Pokédex descriptions, info pages) is broken again for the room its source uses; if the draft needs more, the model is asked once for shorter wording.

Exit codes: 0 when every draft was accepted, 1 when some were rejected, 3 when the budget or quota stopped the run. Drafts accepted before such a stop are still written to `--out`; run the command again on that file to continue.

## Several providers, accounts and instances

A team rarely has one big budget. It has an API key or two, maybe a second account, and a local model. Give a role a chain instead of one name, and Glyphwerk routes every batch:

```json
{
  "providers": {
    "anthropic":   {"kind": "anthropic", "model": "claude-sonnet-5-5", "api_key_env": "ANTHROPIC_API_KEY",
                    "quota_account": "anthropic", "instances": 2},
    "openai":      {"kind": "openai", "base_url": "https://api.openai.com/v1", "model": "gpt-5.5",
                    "api_key_env": "OPENAI_API_KEY", "quota_account": "openai", "stop_at_week_percent": 80},
    "second-key":  {"kind": "anthropic", "model": "claude-sonnet-5-5", "api_key_env": "ANTHROPIC_API_KEY_2", "max_calls": 20},
    "local":       {"kind": "ollama", "model": "qwen3:8b"}
  },
  "roles": {"translate": ["anthropic", "openai", "second-key", "local"]},
  "routing": {"strategy": "priority", "failure_limit": 2},
  "budget": {"max_calls": 200, "quota_file": "quota.json", "stop_at_week_percent": 90}
}
```

| Setting | Effect |
|---|---|
| `roles.<role>: [..]` | Providers in order. A single name still works. |
| `quota_account` | The provider is skipped while its account in the quota file is at or past `stop_at_week_percent` / `stop_at_five_percent` (per provider, else the budget's values). |
| `max_calls` (provider) | Cost cap for this provider alone; then the next one takes over. |
| `instances` | How many calls may run on this provider at the same time. |
| `routing.strategy` | `priority`: always the first usable provider. `spread`: the least loaded one, relative to its instances. `quota`: the account furthest from its stop threshold (highest of week and 5-hour use, relative to the stop values); providers without quota data come last, in chain order. |
| `routing.failure_limit` | After this many failures in a row (exit code, timeout, network error, answer without JSON), the provider is out for the rest of the run. A failed batch goes on to the next provider at once. |
| `--parallel N` | Batches in flight at once. Results keep the catalog order. |

The global `budget` still caps the whole run. When no provider is usable, the run stops with exit code 3 and names the reason for each provider.

`glyphwerk ai providers` shows for every provider whether it is installed, its instances, its own cap and, with a quota file, whether the router would skip it right now. `ai suggest` reports `usage` per provider (calls, prompt characters, failures, why it was skipped) and `accepted_by_provider`, which a team can feed into its dashboard.

The quota file lists the usage per account in percent. `week` and `five` are both optional; an account without any window counts as having no quota data:

```json
{"accounts": [{"key": "anthropic", "week": {"used": 42.0}, "five": {"used": 12.5}},
              {"key": "openai", "week": {"used": 81.0}, "five": {"used": 3.0}}]}
```

## Local models

Local models need no API key, have no per-call fee and the text never leaves your machine. The same budget, routing, checks and review marks apply.

| Kind | Talks to | Minimal config |
| --- | --- | --- |
| `ollama` | an [Ollama](https://ollama.com) server, `/api/chat` | `{"kind": "ollama", "model": "qwen3:8b"}` |
| `llamacpp` | llama.cpp's `llama-server`, OpenAI-compatible `/v1/chat/completions` | `{"kind": "llamacpp", "model": "local", "base_url": "http://127.0.0.1:8080"}` |
| `llamacpp-python` | a GGUF file loaded in-process with the optional `llama-cpp-python` package | `{"kind": "llamacpp-python", "model_path": "models/m.gguf", "sha256": "…"}` |

- Local endpoints must be loopback addresses (`127.0.0.1`, `localhost`, `::1`). Set `"allow_remote": true` only if the text may go to another host, for example a GPU box in your own network.
- Pin model files: download a GGUF only from its official source and put its published SHA-256 next to it (`"gguf"` or `"model_path"` plus `"sha256"`). `glyphwerk ai providers` reports a missing pin or a mismatch, and `llamacpp-python` refuses to load an unpinned or mismatching file.
- Optional for API providers: `retries` (default 0) waits and asks again when the service answers 429 or 5xx, following its `Retry-After` header. A service that asks for more than two minutes (a used-up daily limit) is taken out of the run at once, and the next provider of the chain takes over.
- Optional per provider: `temperature` (default 0.2), `num_ctx`, `max_tokens`.
- `glyphwerk ai providers` probes local servers (`/api/tags` for Ollama, `/health` for llama.cpp) without sending any catalog text and tells you when a model still has to be pulled.

A typical chain drafts with a local model first and falls back to an API: `"translate": ["ollama", "anthropic"]`.

## Privacy

Your catalog text goes to the provider you configured, under that provider's terms. Pick a local provider (`ollama`, `llamacpp`, `llamacpp-python`) if the text must not leave your machine.
