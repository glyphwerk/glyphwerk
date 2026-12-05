"""Local model providers: Ollama, llama.cpp server and in-process GGUF (no network, no model needed)."""
import io
import json

import pytest

from glyphwerk import ai


class _Response(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


def _fake_urlopen(answers, seen):
    def fake(request, timeout):
        url = request if isinstance(request, str) else request.full_url
        body = None if isinstance(request, str) or request.data is None else json.loads(request.data)
        seen.append((url, body))
        for suffix, answer in answers.items():
            if url.endswith(suffix):
                return _Response(json.dumps(answer).encode("utf-8"))
        raise OSError("connection refused")
    return fake


def test_local_providers_must_stay_on_loopback():
    with pytest.raises(ValueError, match="allow_remote"):
        ai.validate_config({"providers": {"x": {"kind": "ollama", "model": "m", "base_url": "http://10.0.0.5:11434"}}})
    ai.validate_config({"providers": {"x": {"kind": "ollama", "model": "m", "base_url": "http://10.0.0.5:11434",
                                            "allow_remote": True}}})
    ai.validate_config({"providers": {"x": {"kind": "llamacpp", "model": "m", "base_url": "http://127.0.0.1:8080"}}})
    with pytest.raises(ValueError, match="model_path"):
        ai.validate_config({"providers": {"x": {"kind": "llamacpp-python"}}})
    with pytest.raises(ValueError, match="num_ctx"):
        ai.validate_config({"providers": {"x": {"kind": "ollama", "model": "m", "num_ctx": 0}}})


def test_ollama_request_shape_and_status(monkeypatch):
    seen = []
    answers = {"/api/chat": {"message": {"content": '[{"id": "e0", "target": "Hallo"}]'}},
               "/api/tags": {"models": [{"name": "qwen3:8b"}]}}
    monkeypatch.setattr(ai.urllib.request, "urlopen", _fake_urlopen(answers, seen))
    spec = {"kind": "ollama", "model": "qwen3:8b", "num_ctx": 8192, "max_tokens": 512}
    assert ai.parse_answer(ai.call_provider(spec, "[]", system="rules")) == {"e0": "Hallo"}
    url, body = seen[-1]
    assert url == "http://127.0.0.1:11434/api/chat"
    assert body["stream"] is False and body["messages"][0] == {"role": "system", "content": "rules"}
    assert body["options"] == {"temperature": 0.2, "num_ctx": 8192, "num_predict": 512}
    assert ai.local_status(spec) == (True, "http://127.0.0.1:11434 up")
    ready, detail = ai.local_status({"kind": "ollama", "model": "llama3"})
    assert not ready and "ollama pull llama3" in detail


def test_llamacpp_server_uses_openai_route_and_reports_down(monkeypatch):
    seen = []
    answers = {"/v1/chat/completions": {"choices": [{"message": {"content": '[{"id": "e0", "target": "Hi"}]'}}]}}
    monkeypatch.setattr(ai.urllib.request, "urlopen", _fake_urlopen(answers, seen))
    spec = {"kind": "llamacpp", "model": "local"}
    assert ai.parse_answer(ai.call_provider(spec, "[]", system="s")) == {"e0": "Hi"}
    assert seen[-1][0] == "http://127.0.0.1:8080/v1/chat/completions"
    ready, detail = ai.local_status(spec)
    assert not ready and "not reachable" in detail


def test_gguf_pin_is_checked_before_use(tmp_path, monkeypatch):
    model = tmp_path / "m.gguf"
    model.write_bytes(b"GGUF fake weights")
    good = ai.file_sha256(model)
    assert ai.gguf_check({"gguf": str(model), "sha256": good}) == (True, "sha256 ok")
    ok, detail = ai.gguf_check({"gguf": str(model), "sha256": "0" * 64})
    assert not ok and "mismatch" in detail
    ok, detail = ai.gguf_check({"gguf": str(model)})
    assert not ok and "no sha256 pin" in detail
    assert not ai.gguf_check({"gguf": str(tmp_path / "missing.gguf"), "sha256": good})[0]
    with pytest.raises(RuntimeError, match="refusing to load"):
        ai.call_provider({"kind": "llamacpp-python", "model_path": str(model), "sha256": "0" * 64}, "[]", system="s")


def test_status_lists_local_kinds_without_sending_text(monkeypatch):
    seen = []
    monkeypatch.setattr(ai.urllib.request, "urlopen", _fake_urlopen({"/health": {"status": "ok"}}, seen))
    rows = ai.provider_status({"providers": {"srv": {"kind": "llamacpp", "model": "local"}}})
    assert rows[0]["ready"] and rows[0]["kind"] == "llamacpp"
    assert all(body is None for _, body in seen)
