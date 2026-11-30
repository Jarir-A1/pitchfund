"""Provider error mapping, pacing and interactive clients (NFR14, free-tier safety).

No network: the official SDK exception classes are built from fake HTTP responses (the
SDKs use httpx2), and SDK clients are replaced by fakes."""

from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace
from typing import Any

import anthropic
import httpx
import httpx2
import openai
import pytest
from google.genai import errors as genai_errors

from app.ai import pacing, providers
from app.ai.base import (
    LLMResponse,
    ModelSpec,
    ProviderConfigError,
    ProviderModelNotFound,
    ProviderOutputError,
    ProviderUnavailable,
)
from app.config import settings

SCHEMA = {"type": "object", "properties": {"ok": {"type": "boolean"}}, "required": ["ok"], "additionalProperties": False}


@pytest.fixture(autouse=True)
def _fresh_clients() -> Any:
    """Clients, limiters and learned model capabilities are process-wide: start clean."""
    providers.reset_clients()
    yield
    providers.reset_clients()


def _response(status: int, body: dict[str, Any], headers: dict[str, str] | None = None) -> httpx2.Response:
    request = httpx2.Request("POST", "https://api.example.test/v1/chat/completions")
    return httpx2.Response(status, request=request, headers=headers or {}, content=json.dumps(body).encode())


def _openai_error(cls: type[openai.APIStatusError], status: int, error: dict[str, Any], headers: dict[str, str] | None = None) -> Exception:
    body = {"error": error}
    return cls(f"Error code: {status} - {body}", response=_response(status, body, headers), body=error)


class _Completions:
    """Fake `client.chat.completions`: raises the scripted errors, then answers."""

    def __init__(self, *script: Any) -> None:
        self.script = list(script)
        self.calls: list[dict[str, Any]] = []

    async def create(self, **kwargs: Any) -> Any:
        self.calls.append(kwargs)
        item = self.script.pop(0)
        if isinstance(item, Exception):
            raise item
        message = SimpleNamespace(content=json.dumps(item), refusal=None)
        usage = SimpleNamespace(prompt_tokens=50, completion_tokens=5)
        return SimpleNamespace(choices=[SimpleNamespace(message=message, finish_reason="stop")], usage=usage, model="m")


def _groq(model: str, *script: Any) -> tuple[providers.OpenAIClient, _Completions]:
    client = providers.OpenAIClient("groq", model, "gsk-fake", None, timeout=5)
    fake = _Completions(*script)
    client._client = SimpleNamespace(chat=SimpleNamespace(completions=fake))
    return client, fake


async def _ask(client: Any) -> LLMResponse:
    return await client.generate_json(system="s", user="u", schema=SCHEMA, schema_name="t", max_tokens=3000)


# =============================================================================
# OpenAI / Groq
# =============================================================================
async def test_groq_413_request_too_large_waits_with_the_providers_delay() -> None:
    """Groq answers 413 when prompt + max_tokens exceeds the free tier's tokens per minute:
    waiting fixes it, so it must not fail the run (was ProviderConfigError)."""
    error = _openai_error(
        openai.APIStatusError, 413,
        {"message": "Request too large for model `openai/gpt-oss-120b` on tokens per minute (TPM): Limit 8000, "
                    "Requested 16234", "type": "tokens", "code": "rate_limit_exceeded"},
        headers={"retry-after": "12"},
    )
    client, _ = _groq("openai/gpt-oss-120b", error)
    with pytest.raises(ProviderUnavailable) as info:
        await _ask(client)
    assert info.value.retry_after == 12


async def test_rate_limit_reset_headers_give_the_retry_delay() -> None:
    error = _openai_error(
        openai.RateLimitError, 429, {"message": "Rate limit reached", "code": "rate_limit_exceeded"},
        headers={"x-ratelimit-reset-tokens": "7.66s", "x-ratelimit-reset-requests": "2m59.56s"},
    )
    client, _ = _groq("openai/gpt-oss-120b", error)
    with pytest.raises(ProviderUnavailable) as info:
        await _ask(client)
    assert info.value.retry_after == pytest.approx(179.56)  # both limits must have reset


async def test_one_bad_generation_is_an_output_error_and_keeps_strict_json_schema() -> None:
    """Groq's 400 json_validate_failed is about ONE answer: the caller retries; the client
    must not fall back to prompt-only JSON for ever."""
    error = _openai_error(
        openai.BadRequestError, 400,
        {"message": "Generated JSON does not match the expected schema. Please adjust your prompt.",
         "type": "invalid_request_error", "code": "json_validate_failed"},
    )
    client, fake = _groq("openai/gpt-oss-120b", error, {"ok": True})
    with pytest.raises(ProviderOutputError):
        await _ask(client)
    response = await _ask(client)
    assert response.applied["schema_mode"] == "json_schema"
    assert fake.calls[-1]["response_format"]["type"] == "json_schema"


async def test_unsupported_json_schema_switches_to_json_mode_once() -> None:
    error = _openai_error(
        openai.BadRequestError, 400,
        {"message": "This model does not support response format `json_schema`.", "type": "invalid_request_error",
         "param": "response_format"},
    )
    client = providers.OpenAIClient("openai", "gpt-old-model", "sk-fake", None, timeout=5)
    fake = _Completions(error, {"ok": True}, {"ok": True})
    client._client = SimpleNamespace(chat=SimpleNamespace(completions=fake))
    first = await _ask(client)
    assert first.data == {"ok": True} and first.applied["schema_mode"] == "json_object"
    await _ask(client)
    assert [call["response_format"]["type"] for call in fake.calls] == ["json_schema", "json_object", "json_object"]
    assert "JSON schema" in fake.calls[1]["messages"][0]["content"]  # the schema moved into the prompt


def test_groq_models_without_structured_outputs_start_in_json_mode() -> None:
    assert _groq("qwen/qwen3.8-27b")[0]._schema_mode == "json_object"
    assert _groq("openai/gpt-oss-120b")[0]._schema_mode == "json_schema"


async def test_qwen_thinking_is_hidden_and_the_parameter_dropped_if_unsupported() -> None:
    client, fake = _groq("qwen/qwen3.8-27b", {"ok": True})
    assert (await _ask(client)).applied["reasoning_format"] == "hidden"
    assert fake.calls[0]["extra_body"] == {"reasoning_format": "hidden"}

    rejected = _openai_error(
        openai.BadRequestError, 400,
        {"message": "reasoning_format is not supported with this model", "type": "invalid_request_error",
         "param": "reasoning_format"},
    )
    client, fake = _groq("qwen/qwen3.8-27b", rejected, {"ok": True})
    assert (await _ask(client)).data == {"ok": True}
    assert "extra_body" not in fake.calls[1] and client._reasoning_format is None


def test_a_think_block_before_the_json_is_ignored() -> None:
    text = '<think>The rubric says {criterion}... so</think>\n{"ok": true}'
    assert providers.parse_json_object(text) == {"ok": True}


@pytest.mark.parametrize(
    ("cls", "status", "error", "expected"),
    [
        (openai.NotFoundError, 404, {"message": "The model `x` does not exist", "code": "model_not_found"}, ProviderModelNotFound),
        (openai.BadRequestError, 400, {"message": "The model `llama3-70b-8192` has been decommissioned", "code": "model_decommissioned"}, ProviderModelNotFound),
        (openai.BadRequestError, 400, {"message": "This model's maximum context length is 8192 tokens", "code": "context_length_exceeded"}, ProviderOutputError),
        (openai.RateLimitError, 429, {"message": "You exceeded your current quota", "code": "insufficient_quota"}, ProviderUnavailable),
        (openai.AuthenticationError, 401, {"message": "Invalid API key", "code": "invalid_api_key"}, ProviderConfigError),
        (openai.BadRequestError, 400, {"message": "Invalid schema for response_format 'judge_score'", "param": "response_format"}, ProviderConfigError),
    ],
)
async def test_openai_errors_are_classified(cls: Any, status: int, error: dict[str, Any], expected: type[Exception]) -> None:
    client, _ = _groq("openai/gpt-oss-120b", _openai_error(cls, status, error))
    with pytest.raises(expected) as info:
        await _ask(client)
    if expected is ProviderConfigError:
        assert not isinstance(info.value, ProviderModelNotFound)


# =============================================================================
# Anthropic
# =============================================================================
class _Messages:
    def __init__(self, *script: Any) -> None:
        self.script = list(script)
        self.calls: list[dict[str, Any]] = []

    async def create(self, **kwargs: Any) -> Any:
        self.calls.append(kwargs)
        item = self.script.pop(0)
        if isinstance(item, Exception):
            raise item
        return item


def _claude_answer(text: str, stop_reason: str = "end_turn") -> Any:
    usage = SimpleNamespace(input_tokens=10, output_tokens=5, cache_read_input_tokens=0, cache_creation_input_tokens=0)
    return SimpleNamespace(stop_reason=stop_reason, content=[SimpleNamespace(type="text", text=text)], usage=usage, model="claude-x")


def _claude(*script: Any) -> tuple[providers.AnthropicClient, _Messages]:
    client = providers.AnthropicClient("claude-x", "sk-ant-fake", timeout=5)
    fake = _Messages(*script)
    client._client = SimpleNamespace(messages=fake)
    return client, fake


def _anthropic_error(cls: Any, status: int, message: str) -> Exception:
    body = {"type": "error", "error": {"type": "invalid_request_error", "message": message}}
    return cls(f"Error code: {status} - {body}", response=_response(status, body), body=body)


async def test_anthropic_context_window_stop_is_an_output_error() -> None:
    client, _ = _claude(_claude_answer('{"ok": tr', stop_reason="model_context_window_exceeded"))
    with pytest.raises(ProviderOutputError, match="context window"):
        await _ask(client)


async def test_anthropic_switches_to_prompt_json_only_when_structured_output_is_unsupported() -> None:
    unsupported = _anthropic_error(
        anthropic.BadRequestError, 400, "output_config.format: structured outputs are not supported for this model"
    )
    client, fake = _claude(unsupported, _claude_answer('{"ok": true}'))
    assert (await _ask(client)).applied["structured_output"] is False
    assert "format" in fake.calls[0]["output_config"] and "format" not in fake.calls[1].get("output_config", {})

    providers.reset_clients()  # what was learned about "claude-x" above is process-wide
    other = _anthropic_error(anthropic.BadRequestError, 400, "output_config.format.schema: invalid JSON schema")
    client, fake = _claude(other, _claude_answer('{"ok": true}'))
    with pytest.raises(ProviderConfigError):
        await _ask(client)
    assert client._structured_ok is True  # a bad request is not a missing feature


async def test_anthropic_spend_limit_and_413_wait_instead_of_failing() -> None:
    for cls, status in ((anthropic.RateLimitError, 429), (anthropic.APIStatusError, 413)):
        client, _ = _claude(_anthropic_error(cls, status, "Request too large / spend limit reached"))
        with pytest.raises(ProviderUnavailable):
            await _ask(client)


# =============================================================================
# Gemini
# =============================================================================
class _Models:
    def __init__(self, error: Exception) -> None:
        self.error = error

    async def generate_content(self, **_: Any) -> Any:
        raise self.error


def _gemini(error: Exception) -> providers.GeminiClient:
    client = providers.GeminiClient("gemini-3.8-flash", "g-fake", timeout=5)
    client._client = SimpleNamespace(aio=SimpleNamespace(models=_Models(error)))
    return client


@pytest.mark.parametrize(
    "error",
    [
        httpx2.ReadTimeout("timed out"),
        httpx2.ConnectError("connection refused"),
        httpx.ReadTimeout("timed out"),
        httpx2.RemoteProtocolError("peer closed connection"),
    ],
)
async def test_gemini_transport_errors_are_unavailable(error: Exception) -> None:
    """google-genai 3.5 raises httpx/httpx2 errors, which are not TimeoutError/OSError:
    they used to escape as generic errors (HTTP 500 in the Coach, a crash in the Judge)."""
    with pytest.raises(ProviderUnavailable):
        await _ask(_gemini(error))


async def test_gemini_rate_limit_reads_retry_info_and_404_is_a_retired_model() -> None:
    body = {"error": {"code": 429, "status": "RESOURCE_EXHAUSTED", "message": "quota",
                      "details": [{"@type": "type.googleapis.com/google.rpc.RetryInfo", "retryDelay": "41s"}]}}
    with pytest.raises(ProviderUnavailable) as info:
        await _ask(_gemini(genai_errors.ClientError(429, body)))
    assert info.value.retry_after == 41
    missing = {"error": {"code": 404, "status": "NOT_FOUND", "message": "models/gemini-x is not found"}}
    with pytest.raises(ProviderModelNotFound):
        await _ask(_gemini(genai_errors.ClientError(404, missing)))


# =============================================================================
# Retry-After parsing
# =============================================================================
@pytest.mark.parametrize(
    ("headers", "seconds"),
    [
        ({"retry-after-ms": "1500"}, 1.5),
        ({"retry-after": "30"}, 30.0),
        ({"x-ratelimit-reset-tokens": "6m0s"}, 360.0),
        ({"x-ratelimit-reset-requests": "250ms"}, 0.25),
        ({}, None),
    ],
)
def test_retry_after_headers(headers: dict[str, str], seconds: float | None) -> None:
    assert providers.retry_after_from_headers(httpx2.Headers(headers)) == (pytest.approx(seconds) if seconds else None)


# =============================================================================
# Pacing (requests and tokens per minute, per role)
# =============================================================================
def test_rate_limiter_waits_for_the_minute_window() -> None:
    limiter = pacing.RateLimiter(rpm=2, tpm=8000)
    limiter._calls.extend([(0.0, 5000), (10.0, 2000)])
    assert limiter.delay(500, now=20.0) == pytest.approx(40.0)    # rpm: the call at t=0 must leave first
    limiter = pacing.RateLimiter(rpm=0, tpm=8000)
    limiter._calls.extend([(0.0, 5000), (10.0, 2000)])
    assert limiter.delay(500, now=20.0) == 0                       # 7,500 tokens fit
    assert limiter.delay(2000, now=20.0) == pytest.approx(40.0)    # needs the 5,000 from t=0 to expire
    assert limiter.delay(20000, now=20.0) == pytest.approx(50.0)   # bigger than the budget: wait for an empty window


async def test_interactive_pacing_answers_busy_instead_of_waiting_long() -> None:
    limiter = pacing.RateLimiter(rpm=1)
    await limiter.acquire(100)
    with pytest.raises(ProviderUnavailable) as info:
        await limiter.acquire(100, max_wait=1.0)
    assert info.value.retry_after and 55 < info.value.retry_after <= 60


class _Inner:
    provider, model, family, supports_temperature = "groq", "m", "meta", True

    def __init__(self, delay: float = 0.0) -> None:
        self.delay, self.kwargs = delay, []

    async def generate_json(self, **kwargs: Any) -> LLMResponse:
        self.kwargs.append(kwargs)
        await asyncio.sleep(self.delay)
        return LLMResponse(data={"ok": True}, raw_text="", provider="groq", model="m", latency_ms=1)


async def test_paced_client_shrinks_max_tokens_to_fit_the_token_budget() -> None:
    inner = _Inner()
    client = providers.PacedClient(inner, pacing.RateLimiter(tpm=8000), interactive=False)
    # ~5,750 prompt tokens + 3,000 would exceed Groq's 8,000 TPM: the request would be refused.
    await client.generate_json(system="rules " * 5000, user="u", schema=SCHEMA, schema_name="t", max_tokens=3000)
    sent = inner.kwargs[0]["max_tokens"]
    assert providers.MIN_ANSWER_TOKENS <= sent < 3000
    # A prompt that fits keeps the requested maximum (a fresh limiter: the window above is full).
    client = providers.PacedClient(inner, pacing.RateLimiter(tpm=8000), interactive=False)
    await client.generate_json(system="rules", user="u", schema=SCHEMA, schema_name="t", max_tokens=3000)
    assert inner.kwargs[1]["max_tokens"] == 3000


async def test_interactive_client_has_one_overall_deadline(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "ai_interactive_timeout_s", 1.0)
    client = providers.PacedClient(_Inner(delay=3.0), pacing.RateLimiter(), interactive=True)
    with pytest.raises(ProviderUnavailable, match="did not answer"):
        await client.generate_json(system="s", user="u", schema=SCHEMA, schema_name="t", max_tokens=100)


def test_get_client_builds_interactive_and_background_sdk_clients(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "groq_api_key", "gsk-fake")
    providers.reset_clients()
    spec = ModelSpec("judge", "groq", "openai/gpt-oss-120b", rpm=30, tpm=8000)
    try:
        background = providers.get_client(spec)
        interactive = providers.get_client(spec, interactive=True)
        assert isinstance(background, providers.PacedClient) and isinstance(interactive, providers.PacedClient)
        assert background is not interactive and background.limiter is interactive.limiter  # one budget per role
        assert interactive.inner._client.max_retries == providers.INTERACTIVE_SDK_RETRIES == 1
        assert interactive.inner._client.timeout == settings.ai_interactive_timeout_s
        assert background.inner._client.timeout == settings.ai_request_timeout_s
    finally:
        providers.reset_clients()
