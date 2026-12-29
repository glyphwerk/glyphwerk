"""AI drafts for translation catalogs, with the user's own API key or a local model.

Every team picks its own providers and models in a small JSON config::

    {
      "providers": {
        "anthropic":  {"kind": "anthropic", "model": "claude-sonnet-5-5", "api_key_env": "ANTHROPIC_API_KEY"},
        "openai":     {"kind": "openai", "model": "gpt-5.5", "api_key_env": "OPENAI_API_KEY"},
        "ollama":     {"kind": "ollama", "model": "qwen3:8b"},
        "llama-srv":  {"kind": "llamacpp", "base_url": "http://127.0.0.1:8080", "model": "local",
                       "gguf": "models/qwen3-8b-q4_k_m.gguf", "sha256": "<published checksum>"}
      },
      "roles": {"translate": "anthropic"},
      "budget": {"max_calls": 50, "max_prompt_chars": 300000,
                 "quota_file": "quota.json", "quota_account": "team-main", "stop_at_week_percent": 90}
    }

Glyphwerk never stores credentials: API providers read their key from the named
environment variable. ``cli`` is advanced: it runs a local command (prompt on stdin,
answer on stdout) and is not part of the documented setup.

Local models keep the text on the machine and need no API key:
``ollama`` talks to an Ollama server (``/api/chat``), ``llamacpp`` to llama.cpp's
``llama-server`` (OpenAI-compatible ``/v1/chat/completions``) and ``llamacpp-python``
loads a GGUF file in-process with the optional ``llama-cpp-python`` package. Local
endpoints must be loopback addresses unless ``"allow_remote": true`` is set, so a
typo can never send a catalog to another host. A ``gguf`` path with a ``sha256``
pins the model file: :func:`provider_status` reports a mismatch and the in-process
provider refuses to load it. The same budget, routing and checks apply to every kind.

A role may name a chain of providers (``"translate": ["anthropic", "openai", "ollama"]``).
The :class:`Router` then spreads batches over several providers, accounts and instances:
providers whose quota account is past its stop threshold or whose own ``max_calls`` is used up
are skipped, a provider that fails ``failure_limit`` times in a row is taken out of the run,
failed or unparsable answers move on to the next provider, and ``instances`` sets how many
calls may run in parallel on one provider (``suggest(..., parallel=N)``).

Every suggestion passes ``l10n.check_entry`` (encoding, control codes, window
width, byte budget, glossary). Failing drafts are retried once with the findings;
drafts that still fail are not written. Accepted drafts are marked
``"review": "ai"`` so PO export flags them as fuzzy until a human confirms them.
"""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import threading
import time
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path

from glyphwerk import l10n
from glyphwerk.codec.width import FontWidths
from glyphwerk.flow import PAGE, box, from_flow, is_fixed, is_screen, refit, to_flow
from glyphwerk.glossary import TermBase
from glyphwerk.profile import GameProfile
from glyphwerk.review import StyleRules, style_findings

PROVIDER_KINDS = {"cli", "anthropic", "openai", "ollama", "llamacpp", "llamacpp-python"}
LOCAL_KINDS = {"ollama", "llamacpp", "llamacpp-python"}
LOCAL_DEFAULT_URL = {"ollama": "http://127.0.0.1:11434", "llamacpp": "http://127.0.0.1:8080"}
LOOPBACK_HOSTS = {"localhost", "127.0.0.1", "::1", "[::1]"}
STRATEGIES = {"priority", "spread", "quota"}


def _is_loopback(url: str) -> bool:
    import ipaddress
    from urllib.parse import urlparse

    host = (urlparse(url).hostname or "").lower()
    if host in LOOPBACK_HOSTS:
        return True
    try:  # "127.0.0.1.example.com" is a name on the internet, not an address
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def file_sha256(path: str | Path) -> str:
    import hashlib

    digest = hashlib.sha256()
    with Path(path).open("rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def gguf_check(spec: dict) -> tuple[bool, str]:
    """Is the pinned GGUF file present and does it match its published SHA-256?"""
    path = spec.get("gguf") or spec.get("model_path")
    if not path:
        return True, "no model file pinned"
    if not Path(path).is_file():
        return False, f"model file missing: {path}"
    want = (spec.get("sha256") or "").lower()
    if not want:
        return False, f"{path} has no sha256 pin (download only from the official source and pin its checksum)"
    have = file_sha256(path)
    return (have == want, "sha256 ok" if have == want else f"sha256 mismatch: {have[:12]}… != {want[:12]}…")


RETRY_STATUS = (429, 500, 502, 503, 504)
MAX_WAIT = 120  # seconds; a service that asks for more is done for this run


class BudgetExceeded(RuntimeError):
    pass


class NoProviderAvailable(BudgetExceeded):
    """Every provider of the role is skipped (quota, own cap, repeated failures)."""


class QuotaExhausted(RuntimeError):
    """The service refuses for longer than a run should wait, such as a daily limit."""


def role_chain(config: dict, role: str) -> list[str]:
    chain = config.get("roles", {}).get(role) or [next(iter(config["providers"]))]
    return [chain] if isinstance(chain, str) else list(chain)


def load_config(path: str | Path) -> dict:
    return validate_config(json.loads(Path(path).read_text(encoding="utf-8")))


def validate_config(config: dict) -> dict:
    providers = config.get("providers")
    if not isinstance(providers, dict) or not providers:
        raise ValueError("AI config needs a providers object")
    for name, spec in providers.items():
        kind = spec.get("kind")
        if kind not in PROVIDER_KINDS:
            raise ValueError(f"Provider {name}: kind must be one of {sorted(PROVIDER_KINDS)}")
        if kind == "cli":
            command = spec.get("command")
            if not isinstance(command, list) or not command or not all(isinstance(p, str) for p in command):
                raise ValueError(f"Provider {name}: command must be a list of strings (no shell)")
        elif kind == "llamacpp-python":
            if not isinstance(spec.get("model_path") or spec.get("gguf"), str):
                raise ValueError(f"Provider {name}: llamacpp-python needs model_path (a GGUF file)")
        elif not isinstance(spec.get("model"), str):
            raise ValueError(f"Provider {name}: model is required")
        if kind in LOCAL_KINDS and kind != "llamacpp-python":
            url = spec.get("base_url", LOCAL_DEFAULT_URL[kind])
            if not _is_loopback(url) and spec.get("allow_remote") is not True:
                raise ValueError(f"Provider {name}: local provider points to {url}; set allow_remote: true "
                                 "if the text may leave this machine")
        for key in ("max_tokens", "num_ctx"):
            if key in spec and (not isinstance(spec[key], int) or isinstance(spec[key], bool) or spec[key] < 1):
                raise ValueError(f"Provider {name}: {key} must be an integer >= 1")
        for key, low in (("instances", 1), ("max_calls", 0), ("retries", 0)):
            if key in spec and (not isinstance(spec[key], int) or isinstance(spec[key], bool) or spec[key] < low):
                raise ValueError(f"Provider {name}: {key} must be an integer >= {low}")
        if "quota_account" in spec and not isinstance(spec["quota_account"], str):
            raise ValueError(f"Provider {name}: quota_account must be a string")
    for role, chain in config.get("roles", {}).items():
        names = [chain] if isinstance(chain, str) else chain
        if not isinstance(names, list) or not names:
            raise ValueError(f"Role {role} needs a provider name or a non-empty list of names")
        for name in names:
            if name not in providers:
                raise ValueError(f"Role {role} uses unknown provider {name}")
    routing = config.get("routing", {})
    if routing.get("strategy", "priority") not in STRATEGIES:
        raise ValueError(f"routing.strategy must be one of {sorted(STRATEGIES)}")
    limit = routing.get("failure_limit", 2)
    if not isinstance(limit, int) or isinstance(limit, bool) or limit < 1:
        raise ValueError("routing.failure_limit must be an integer >= 1")
    return config


def provider_status(config: dict, budget: Budget | None = None) -> list[dict]:
    """Which providers are usable on this machine (command installed or key present) and, with a
    quota file, which ones the router would skip right now."""
    rows = []
    for name, spec in validate_config(config)["providers"].items():
        if spec["kind"] == "cli":
            ready = shutil.which(spec["command"][0]) is not None
            detail = spec["command"][0]
        elif spec["kind"] in LOCAL_KINDS:
            ready, detail = local_status(spec)
        else:
            env = spec.get("api_key_env") or ("ANTHROPIC_API_KEY" if spec["kind"] == "anthropic" else "")
            ready = not env or bool(os.environ.get(env))
            detail = f"key from ${env}" if env else "no key needed"
        row = {"provider": name, "kind": spec["kind"], "model": spec.get("model"), "ready": ready, "detail": detail,
               "instances": spec.get("instances", 1)}
        if spec.get("max_calls") is not None:
            row["max_calls"] = spec["max_calls"]
        if spec.get("quota_account"):
            row["quota_account"] = spec["quota_account"]
            if budget is not None and budget.quota_file:
                row["quota_stop"] = budget.quota_reason(spec["quota_account"], spec.get("stop_at_week_percent"),
                                                        spec.get("stop_at_five_percent"))
        rows.append(row)
    return rows


@dataclass
class Budget:
    max_calls: int | None = None
    max_prompt_chars: int | None = None
    quota_file: str | None = None
    quota_account: str | None = None
    stop_at_week_percent: float | None = None
    stop_at_five_percent: float | None = None
    calls: int = 0
    prompt_chars: int = 0
    log: list[str] = field(default_factory=list)

    @classmethod
    def from_config(cls, config: dict, base: Path) -> Budget:
        raw = dict(config.get("budget", {}))
        if raw.get("quota_file"):
            raw["quota_file"] = str((base / raw["quota_file"]).resolve())
        return cls(**{k: raw[k] for k in ("max_calls", "max_prompt_chars", "quota_file", "quota_account",
                                          "stop_at_week_percent", "stop_at_five_percent") if k in raw})

    def check(self, prompt: str) -> None:
        if self.max_calls is not None and self.calls + 1 > self.max_calls:
            raise BudgetExceeded(f"max_calls {self.max_calls} reached")
        if self.max_prompt_chars is not None and self.prompt_chars + len(prompt) > self.max_prompt_chars:
            raise BudgetExceeded(f"max_prompt_chars {self.max_prompt_chars} would be exceeded")
        if self.quota_file and self.quota_account:
            reason = self.quota_reason(self.quota_account)
            if reason:
                raise BudgetExceeded(reason)
        self.calls += 1
        self.prompt_chars += len(prompt)

    def quota_reason(self, account_key: str, week: float | None = None, five: float | None = None) -> str | None:
        """Why ``account_key`` must not be used now (quota dashboard format), or None."""
        if not self.quota_file:
            return None
        data = json.loads(Path(self.quota_file).read_text(encoding="utf-8"))
        account = next((a for a in data.get("accounts", []) if a.get("key") == account_key), None)
        if account is None:
            return f"Quota account {account_key!r} not found"
        limits = (("week", self.stop_at_week_percent if week is None else week),
                  ("five", self.stop_at_five_percent if five is None else five))
        for window, limit in limits:
            used = (account.get(window) or {}).get("used")
            if limit is not None and isinstance(used, (int, float)) and used >= limit:
                return f"{account_key}: {window} quota at {used}% (stop at {limit}%)"
        return None

    def quota_load(self, account_key: str, week: float | None = None, five: float | None = None) -> float | None:
        """How close ``account_key`` is to its stop threshold, 0.0 (fresh) to 1.0 (stop); None without data."""
        if not self.quota_file:
            return None
        data = json.loads(Path(self.quota_file).read_text(encoding="utf-8"))
        account = next((a for a in data.get("accounts", []) if a.get("key") == account_key), None)
        if account is None:
            return None
        loads = []
        for window, limit in (("week", self.stop_at_week_percent if week is None else week),
                              ("five", self.stop_at_five_percent if five is None else five)):
            used = (account.get(window) or {}).get("used")
            if isinstance(used, (int, float)):
                loads.append(used / (limit if limit else 100.0))
        return max(loads) if loads else None


class Router:
    """Sends prompts along a role's provider chain (see module docstring). Thread-safe."""

    def __init__(self, config: dict, role: str, budget: Budget, *, caller=None):
        self.specs = config["providers"]
        self.chain = role_chain(config, role)
        self.budget = budget
        self.strategy = config.get("routing", {}).get("strategy", "priority")
        self.failure_limit = config.get("routing", {}).get("failure_limit", 2)
        self.caller = caller or call_provider
        self.usage = {name: {"calls": 0, "prompt_chars": 0, "failures": 0, "skipped": None} for name in self.chain}
        self._streak = dict.fromkeys(self.chain, 0)
        self._busy = dict.fromkeys(self.chain, 0)
        self._cond = threading.Condition()

    def _reason(self, name: str) -> str | None:
        spec, usage = self.specs[name], self.usage[name]
        if self._streak[name] >= self.failure_limit:
            if self.usage[name].get("exhausted"):
                return self.usage[name]["last_error"]
            return f"{self._streak[name]} failures in a row"
        if spec.get("max_calls") is not None and usage["calls"] + self._busy[name] >= spec["max_calls"]:
            return f"own max_calls {spec['max_calls']} reached"
        if spec.get("quota_account"):
            return self.budget.quota_reason(spec["quota_account"], spec.get("stop_at_week_percent"),
                                            spec.get("stop_at_five_percent"))
        return None

    def _quota_key(self, name: str) -> tuple[int, float]:
        """Accounts with the most headroom first; providers without quota data after them, in chain order."""
        spec = self.specs[name]
        load = None
        if spec.get("quota_account"):
            load = self.budget.quota_load(spec["quota_account"], spec.get("stop_at_week_percent"),
                                          spec.get("stop_at_five_percent"))
        return (1, 0.0) if load is None else (0, load)

    def _acquire(self, tried: set[str], prompt: str) -> str:
        with self._cond:
            while True:
                free, busy, reasons = [], [], {}
                for name in self.chain:
                    if name in tried:
                        continue
                    reason = self._reason(name)
                    if reason:
                        reasons[name] = self.usage[name]["skipped"] = reason
                    elif self._busy[name] >= self.specs[name].get("instances", 1):
                        busy.append(name)
                    else:
                        free.append(name)
                if free:
                    if self.strategy == "quota":
                        free.sort(key=self._quota_key)
                    elif self.strategy == "spread":
                        free.sort(key=lambda n: (self.usage[n]["calls"] + self._busy[n])
                                  / self.specs[n].get("instances", 1))
                    name = free[0]
                    self.budget.check(prompt)
                    self._busy[name] += 1
                    return name
                if not busy:
                    for name in self.chain:
                        if name in tried:
                            reasons[name] = "failed: " + self.usage[name].get("last_error", "unknown error")
                    raise NoProviderAvailable("No provider available: " + "; ".join(
                        f"{n}: {r}" for n, r in reasons.items()))
                self._cond.wait()

    def call(self, system: str, prompt: str) -> tuple[str, dict[str, str]]:
        """Return ``(provider, answers)``; moves on to the next provider on errors or unusable answers."""
        tried: set[str] = set()
        while True:
            name = self._acquire(tried, system + prompt)
            try:
                text = self.caller(self.specs[name], prompt, system=system)
                try:
                    answers = parse_answer(text)
                except ValueError:  # models garble an answer now and then; ask the same one again, once
                    answers = parse_answer(self.caller(self.specs[name], prompt, system=system))
            except (OSError, RuntimeError, ValueError, LookupError, TypeError, AttributeError,
                    subprocess.SubprocessError) as exc:  # the last three: a 200 answer without choices or content
                with self._cond:
                    self._busy[name] -= 1
                    self._streak[name] = self.failure_limit if isinstance(exc, QuotaExhausted) else self._streak[name] + 1
                    self.usage[name]["failures"] += 1
                    self.usage[name]["last_error"] = str(exc)[:200]
                    if isinstance(exc, QuotaExhausted):
                        self.usage[name]["exhausted"] = True
                    self._cond.notify_all()
                tried.add(name)
                continue
            with self._cond:
                self._busy[name] -= 1
                self._streak[name] = 0
                self.usage[name]["calls"] += 1
                self.usage[name]["prompt_chars"] += len(system) + len(prompt)
                self._cond.notify_all()
            return name, answers


def _get(url: str, timeout: float) -> dict:
    with urllib.request.urlopen(url, timeout=timeout) as response:  # noqa: S310 - loopback URL from the user config
        return json.loads(response.read().decode("utf-8") or "{}")


def local_status(spec: dict, timeout: float = 1.5) -> tuple[bool, str]:
    """Probe a local provider without sending any catalog text."""
    ok, detail = gguf_check(spec)
    if not ok:
        return False, detail
    kind = spec["kind"]
    if kind == "llamacpp-python":
        try:
            import llama_cpp  # noqa: F401
        except ImportError:
            return False, "pip install llama-cpp-python (optional, pin the version)"
        return True, detail
    base = spec.get("base_url", LOCAL_DEFAULT_URL[kind]).rstrip("/")
    try:
        if kind == "ollama":
            names = {m.get("name") for m in _get(base + "/api/tags", timeout).get("models", [])}
            model = spec["model"]
            found = model in names or f"{model}:latest" in names
            return found, f"{base} up" + ("" if found else f", model {model} not pulled (ollama pull {model})")
        _get(base + "/health", timeout)
        return True, f"{base} up, {detail}"
    except (OSError, ValueError) as exc:
        return False, f"{base} not reachable ({exc.__class__.__name__})"


_LLAMA_CACHE: dict[str, object] = {}
_LLAMA_LOCK = threading.Lock()


def _llamacpp_python(spec: dict, prompt: str, system: str) -> str:
    path = spec.get("model_path") or spec["gguf"]
    with _LLAMA_LOCK:
        llm = _LLAMA_CACHE.get(path)
        if llm is None:
            ok, detail = gguf_check({**spec, "gguf": path})
            if not ok:
                raise RuntimeError(f"refusing to load {path}: {detail}")
            from llama_cpp import Llama

            llm = Llama(model_path=str(path), n_ctx=spec.get("num_ctx", 8192), verbose=False)
            _LLAMA_CACHE[path] = llm
        out = llm.create_chat_completion(
            messages=[{"role": "system", "content": system}, {"role": "user", "content": prompt}],
            temperature=spec.get("temperature", 0.2), max_tokens=spec.get("max_tokens", 4096))
    return out["choices"][0]["message"]["content"]


def call_provider(spec: dict, prompt: str, *, system: str, timeout: int = 300) -> str:
    kind, model = spec["kind"], spec.get("model", "")
    if kind == "llamacpp-python":
        return _llamacpp_python(spec, prompt, system)
    if kind == "ollama":
        options = {"temperature": spec.get("temperature", 0.2)}
        if spec.get("num_ctx"):
            options["num_ctx"] = spec["num_ctx"]
        if spec.get("max_tokens"):
            options["num_predict"] = spec["max_tokens"]
        body = {"model": model, "stream": False, "options": options,
                "messages": [{"role": "system", "content": system}, {"role": "user", "content": prompt}]}
        url = spec.get("base_url", LOCAL_DEFAULT_URL["ollama"]).rstrip("/") + "/api/chat"
        return _post(url, body, {"content-type": "application/json"}, timeout)["message"]["content"]
    if kind == "llamacpp":
        spec = {**spec, "base_url": spec.get("base_url", LOCAL_DEFAULT_URL["llamacpp"]).rstrip("/") + "/v1"}
    if kind == "cli":
        command = [part.replace("{model}", model) for part in spec["command"]]
        result = subprocess.run(command, input=system + "\n\n" + prompt, capture_output=True, text=True,
                                encoding="utf-8", timeout=timeout, check=False)
        if result.returncode != 0:
            raise RuntimeError(f"{command[0]} exited with {result.returncode}: {result.stderr.strip()[:300]}")
        return result.stdout
    if kind == "anthropic":
        key = os.environ.get(spec.get("api_key_env", "ANTHROPIC_API_KEY"), "")
        body = {"model": model, "max_tokens": spec.get("max_tokens", 4096), "system": system,
                "messages": [{"role": "user", "content": prompt}]}
        headers = {"x-api-key": key, "anthropic-version": "2023-06-01", "content-type": "application/json"}
        url = spec.get("base_url", "https://api.anthropic.com").rstrip("/") + "/v1/messages"
        data = _post(url, body, headers, timeout, spec.get("retries", 0))
        return "".join(part.get("text", "") for part in data.get("content", []) if part.get("type") == "text")
    key = os.environ.get(spec.get("api_key_env", ""), "") if spec.get("api_key_env") else ""
    body = {"model": model, "messages": [{"role": "system", "content": system}, {"role": "user", "content": prompt}]}
    headers = {"content-type": "application/json", **({"authorization": f"Bearer {key}"} if key else {})}
    data = _post(spec.get("base_url", "https://api.openai.com/v1").rstrip("/") + "/chat/completions", body, headers,
                 timeout, spec.get("retries", 0))
    return data["choices"][0]["message"]["content"]


def _asked_wait(exc: urllib.error.HTTPError) -> int | None:
    """Seconds the service asks to wait: ``Retry-After`` header, else Google's ``retryDelay`` in the body."""
    after = (exc.headers.get("retry-after") or "") if exc.headers else ""
    if after.isdigit():
        return int(after)
    try:
        body = exc.read().decode("utf-8", "replace")
    except (OSError, AttributeError, KeyError, ValueError):
        return None
    delay = re.search(r'"retryDelay":\s*"(\d+)(?:\.\d+)?s"', body)
    return int(delay.group(1)) if delay else None


def _post(url: str, body: dict, headers: dict, timeout: int, retries: int = 0) -> dict:
    request = urllib.request.Request(url, data=json.dumps(body).encode("utf-8"), headers=headers, method="POST")
    for attempt in range(retries + 1):
        try:
            with urllib.request.urlopen(request, timeout=timeout) as response:  # noqa: S310 - URL from the user config
                return json.loads(response.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            wait = _asked_wait(exc)
            if exc.code == 429 and wait is not None and wait > MAX_WAIT:
                raise QuotaExhausted(f"quota used up, free again in {wait // 60} min") from exc
            if exc.code not in RETRY_STATUS or attempt == retries:
                raise
            time.sleep(min(5 * 2 ** attempt if wait is None else wait, MAX_WAIT))
    raise AssertionError("unreachable")


def parse_answer(text: str) -> dict[str, str]:
    """Extract ``[{"id": ..., "target": ...}]`` from a model answer (code fences and prose are ignored).

    Game codes such as ``\\l`` and quotes inside a line make models write broken JSON. A broken list is read row
    by row, so one bad row costs that row (it is asked again) and not the whole batch.
    """
    start, end = text.find("["), text.rfind("]")
    if start < 0:
        raise ValueError("Answer contains no JSON list")
    try:
        rows = json.loads(text[start:end + 1])
    except ValueError:
        rows = [row for match in _ROW.finditer(text, start) if (row := _read_row(match)) is not None]
        if not rows:
            raise ValueError("Answer contains no readable JSON row") from None
    return {row["id"]: row["target"].replace("\r", "").replace("\n", "\\n") for row in rows
            if isinstance(row, dict) and isinstance(row.get("id"), str) and isinstance(row.get("target"), str)}


_BREAK_CODE = re.compile(r"\\[nlp]")
_ROW = re.compile(r'\{\s*"id"\s*:\s*"(?P<id>[^"\\]+)"\s*,(?:(?!"id"\s*:).)*?"target"\s*:\s*"(?P<target>.*?)"\s*\}(?=\s*(?:[,\]]|$))', re.S)


def _read_row(match: re.Match) -> dict[str, str] | None:
    """One row with stray quotes or single backslashes before game codes; ``None`` if it stays unreadable."""
    body = re.sub(r'\\(\\|"|u[0-9a-fA-F]{4}|.)',
                  lambda m: m[0] if m[1] in ("\\", '"') or len(m[1]) > 1 else "\\" + m[0], match["target"], flags=re.S)
    body = re.sub(r'(\\.)|"', lambda m: m[1] or '\\"', body, flags=re.S)
    try:
        return {"id": match["id"], "target": json.loads(f'"{body}"', strict=False)}
    except ValueError:
        return None


def style_prompt(style: StyleRules | None) -> str:
    """The team's style rules as instructions, so drafts start out the way reviewers want them."""
    if style is None:
        return ""
    lines = []
    if style.max_sentence_words:
        lines.append(f"Keep sentences at most {style.max_sentence_words} words.")
    for _regex, pattern, hint in style.avoid:
        lines.append(f"Avoid /{pattern}/" + (f": {hint}" if hint else "."))
    for regex, replacement, hint in style.prefer:
        lines.append(f"Prefer {replacement!r} over /{regex.pattern}/" + (f": {hint}" if hint else "."))
    return (" House style from the review team: " + " ".join(lines)) if lines else ""


def build_prompt(batch: list[dict], catalog: dict, profile: GameProfile, termbase: TermBase | None,
                 feedback: dict[str, list[str]] | None = None, style: StyleRules | None = None,
                 brief: str | None = None, flow: bool = False) -> tuple[str, str]:
    language = catalog.get("language", "the target language")
    system = (
        f"You translate video game text from {catalog.get('source_language', 'en')} into {language}. "
        "Keep every control code exactly: {PLAYER}, {BUFFER1}, [#..] and other brace or bracket codes. "
        + (f"Sources are running text and {PAGE} marks a new page: keep every {PAGE} in its place and never write "
           "\\n, \\l or \\p, line breaks are set later. A source that does contain \\n keeps its breaks. "
           if flow else
           "\\n starts a new line, \\l scrolls, \\p starts a new page; you may move line breaks to fit the window. ")
        +         "Write natural, idiomatic dialogue, not a literal gloss: short sentences, the way people talk. "
        "Use official terms where given."
        + style_prompt(style)
        + (f" About this game: {brief.strip()} " if brief and brief.strip() else " ") +
        'Answer with a JSON list only: [{"id": "...", "target": "..."}].'
    )
    items = []
    for entry in batch:
        flowing = flow and not is_fixed(entry["source"])
        item = {"id": entry["id"], "source": to_flow(entry["source"]) if flowing else entry["source"]}
        window = profile.windows.get(entry.get("window", ""))
        if window and not flowing:
            item["limit"] = f"{window.max_lines} lines per page, {window.limit_px} px per line"
            if window.placeholders:
                item["limit"] += " with the longest possible names in placeholders"
        if entry.get("max_bytes"):
            item["max_bytes"] = entry["max_bytes"]
        if entry.get("context"):
            item["context"] = entry["context"]
        if termbase is not None:
            terms = termbase.required_terms(entry["source"], entry.get("category"))
            if terms:
                item["required_terms"] = terms
        if feedback and entry["id"] in feedback:
            item["previous_attempt_failed"] = feedback[entry["id"]]
        items.append(item)
    return system, json.dumps(items, ensure_ascii=False, indent=1)


@dataclass
class SuggestResult:
    catalog: dict
    accepted: list[str]
    rejected: dict[str, list[str]]
    calls: int
    prompt_chars: int
    planned_batches: int
    usage: dict[str, dict] = field(default_factory=dict)
    provenance: dict[str, str] = field(default_factory=dict)


def suggest(catalog: dict, profile: GameProfile, config: dict, *, role: str = "translate",
            glossary: list[dict] | None = None, ids: list[str] | None = None, limit: int | None = None,
            batch_size: int = 20, dry_run: bool = False, budget: Budget | None = None,
            fonts: FontWidths | None = None, parallel: int = 1, style: StyleRules | None = None,
            brief: str | None = None, flow_px: int | None = None,
            screen_box=None) -> SuggestResult:
    """Draft the open entries. ``screen_box(source, fonts)`` gives ``(px, lines)`` for pages that do not scroll;
    without it such a page gets the room its source uses."""
    l10n.validate_catalog(catalog)
    validate_config(config)
    budget = budget or Budget()
    router = Router(config, role, budget)
    termbase = TermBase(glossary) if glossary else None
    base = fonts or FontWidths.load()
    fonts = FontWidths(base.width_by_byte, profile.buffer_max_px)
    merged = json.loads(json.dumps(catalog))
    wanted = set(ids) if ids else None
    todo = [e for e in merged["entries"] if (e["id"] in wanted if wanted else not e.get("target"))][:limit]
    batches = [todo[i:i + batch_size] for i in range(0, len(todo), batch_size)]
    if dry_run:
        chars = sum(len("".join(build_prompt(b, merged, profile, termbase, style=style, brief=brief,
                                                flow=flow_px is not None)))
                    for b in batches)
        return SuggestResult(merged, [], {}, 0, chars, len(batches), router.usage)
    accepted, rejected, provenance = set(), {}, {}
    lock = threading.Lock()

    def run(batch: list[dict]) -> None:
        feedback: dict[str, list[str]] = {}
        pending = batch
        for attempt in range(2):
            system, prompt = build_prompt(pending, merged, profile, termbase, feedback, style, brief,
                                          flow_px is not None)
            provider, answers = router.call(system, prompt)
            retry = []
            for entry in pending:
                draft = answers.get(entry["id"])
                if draft is None:
                    feedback[entry["id"]] = ["missing in answer"]
                    retry.append(entry)
                    continue
                if flow_px is not None and not is_fixed(entry["source"]):
                    wanted_pages, pages = entry["source"].count("\\p"), draft.count(PAGE)
                    if pages != wanted_pages or _BREAK_CODE.search(draft):
                        feedback[entry["id"]] = [f"layout: {wanted_pages} {PAGE} expected, {pages} found; no \\n, \\l, \\p"]
                        retry.append(entry)
                        continue
                    draft = from_flow(draft, fonts, flow_px)
                elif flow_px is not None and is_screen(entry["source"]):
                    px, rows = (screen_box or box)(entry["source"], fonts)
                    fitted = refit(draft, fonts, px, rows)
                    if fitted is None:
                        feedback[entry["id"]] = [f"too long: the window holds {rows} lines of about {px // 6} characters, "
                                                 "use shorter wording"]
                        retry.append(entry)
                        continue
                    draft = fitted
                findings = [f for f in l10n.check_entry({**entry, "target": draft}, profile, fonts, termbase)
                            if f.severity == "error"]
                if not findings and style is not None and attempt == 0:
                    # style is a soft rule: one redraft with the hints, then the draft is taken as it is
                    findings = style_findings(entry["id"], draft, style)
                if findings:
                    feedback[entry["id"]] = [f"{f.code}: {f.message}" for f in findings]
                    retry.append(entry)
                else:
                    entry["target"], entry["review"] = draft, "ai"
                    feedback.pop(entry["id"], None)
                    with lock:
                        accepted.add(entry["id"])
                        provenance[entry["id"]] = provider
            pending = retry
            if not pending:
                break
        with lock:
            rejected.update({entry["id"]: feedback.get(entry["id"], []) for entry in pending})

    order = [e["id"] for e in todo]

    def result() -> SuggestResult:
        return _result(merged, order, accepted, rejected, budget, len(batches), router, provenance)

    try:
        if parallel <= 1:
            for batch in batches:
                run(batch)
        else:
            with ThreadPoolExecutor(max_workers=parallel) as pool:
                futures = [pool.submit(run, batch) for batch in batches]
                try:
                    for future in futures:
                        future.result()
                except BaseException:
                    for future in futures:
                        future.cancel()
                    raise
    except BudgetExceeded as exc:
        exc.partial = result()  # accepted drafts were paid for; the caller can still save them
        raise
    return result()


def _result(merged: dict, order: list[str], accepted: set[str], rejected: dict[str, list[str]], budget: Budget,
            planned: int, router: Router, provenance: dict[str, str]) -> SuggestResult:
    return SuggestResult(merged, [i for i in order if i in accepted], {i: rejected[i] for i in order if i in rejected},
                         budget.calls, budget.prompt_chars, planned, router.usage,
                         {i: provenance[i] for i in order if i in provenance})
