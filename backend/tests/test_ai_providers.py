"""AI configuration presets (NFR3, NFR14) and provider plumbing. No network: SDK clients
are replaced by fakes, and every key is a made-up string."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest

from app.ai import providers
from app.ai.base import (
    OFFLINE_COACH,
    LLMResponse,
    ModelSpec,
    ProviderConfigError,
    ProviderModelNotFound,
    ProviderOutputError,
    ProviderUnavailable,
    resolve_ai_config,
)
from app.config import Settings

KEYS = ("openai_api_key", "anthropic_api_key", "gemini_api_key", "groq_api_key")
OVERRIDES = (
    "ai_coach_provider", "ai_coach_model", "ai_coach_fallback_model", "ai_coach_effort",
    "ai_judge_provider", "ai_judge_model", "ai_judge_fallback_model", "ai_judge_effort", "ai_judge_concurrency",
)
PACING = ("ai_coach_rpm", "ai_coach_tpm", "ai_judge_rpm", "ai_judge_tpm")


@pytest.fixture(autouse=True)
def _fresh_clients() -> Any:
    """Clients, limiters and learned model capabilities are process-wide: start clean."""
    providers.reset_clients()
    yield
    providers.reset_clients()


def _settings(preset: str, **values: Any) -> Settings:
    """Settings isolated from .env files and the environment (explicit values win)."""
    base: dict[str, Any] = dict.fromkeys(KEYS + OVERRIDES)
    base.update(dict.fromkeys(PACING, 0))
    base.update(ai_preset=preset, ai_allow_same_family=False)
    base.update(values)
    return Settings(_env_file=None, **base)


# =============================================================================
# resolve_ai_config
# =============================================================================
def test_paid_preset_uses_openai_coach_and_anthropic_judge() -> None:
    config = resolve_ai_config(_settings("paid", openai_api_key="sk-fake", anthropic_api_key="sk-ant-fake"))
    assert (config.coach.provider, config.judge.provider) == ("openai", "anthropic")
    assert config.coach.family != config.judge.family
    assert config.judge_blocked is None and not config.errors


def test_missing_key_falls_back_to_offline_with_a_warning() -> None:
    config = resolve_ai_config(_settings("paid"))
    assert config.coach.is_offline and config.judge.is_offline
    assert any("OPENAI_API_KEY is empty" in w for w in config.warnings)
    assert any("ANTHROPIC_API_KEY is empty" in w for w in config.warnings)


def test_free_preset_warns_about_gemini_free_tier() -> None:
    config = resolve_ai_config(_settings("free", gemini_api_key="g-fake", groq_api_key="gsk-fake"))
    assert (config.coach.family, config.judge.family) == ("google", "openai")  # gpt-oss on Groq is OpenAI's
    assert any("Gemini free tier" in w for w in config.warnings)
    assert not config.errors


def test_offline_preset_never_blocks() -> None:
    config = resolve_ai_config(_settings("offline", openai_api_key="sk-fake", anthropic_api_key="sk-ant-fake"))
    assert config.coach.is_offline and config.judge.is_offline
    assert not config.same_family and config.judge_blocked is None


def test_auto_preset_refuses_same_family_coach_and_judge() -> None:
    # OpenAI coach + gpt-oss judge on Groq: both trained by OpenAI -> NFR3 violation.
    cfg = _settings("auto", openai_api_key="sk-fake", groq_api_key="gsk-fake")
    config = resolve_ai_config(cfg)
    assert config.same_family
    assert config.judge_blocked and "different model family" in config.judge_blocked
    allowed = resolve_ai_config(_settings("auto", openai_api_key="sk-fake", groq_api_key="gsk-fake", ai_allow_same_family=True))
    assert allowed.judge_blocked is None


def test_auto_preset_without_keys_is_offline() -> None:
    config = resolve_ai_config(_settings("auto"))
    assert config.coach == OFFLINE_COACH and config.judge.is_offline and not config.warnings


def test_overrides_replace_model_provider_and_concurrency() -> None:
    config = resolve_ai_config(
        _settings(
            "paid",
            openai_api_key="sk-fake",
            anthropic_api_key="sk-ant-fake",
            gemini_api_key="g-fake",
            ai_judge_model="claude-sonnet-x",
            ai_judge_concurrency=7,
            ai_coach_provider="Gemini",
        )
    )
    assert config.judge.model == "claude-sonnet-x" and config.judge.concurrency == 7
    assert config.coach.provider == "gemini" and config.coach.model.startswith("gemini")


def test_unknown_provider_is_a_configuration_error() -> None:
    config = resolve_ai_config(_settings("custom", ai_judge_provider="acme", ai_judge_model="m1"))
    assert config.judge_blocked and "Unknown AI provider 'acme'" in config.judge_blocked


def test_auto_preset_with_only_a_groq_key_runs_both_roles_on_groq() -> None:
    """One free Groq key: Alibaba's Qwen coaches and OpenAI's gpt-oss judges (NFR3), and no
    student text goes to a free tier that trains on it (no Gemini warning)."""
    config = resolve_ai_config(_settings("auto", groq_api_key="gsk-fake"))
    assert (config.coach.provider, config.coach.model) == ("groq", "qwen/qwen3.8-27b")
    assert (config.judge.provider, config.judge.model) == ("groq", "openai/gpt-oss-120b")
    assert (config.coach.family, config.judge.family) == ("alibaba", "openai")
    assert not config.errors and not any("Gemini" in w for w in config.warnings)
    # Gemini stays the free Coach whenever its key is set.
    both = resolve_ai_config(_settings("auto", groq_api_key="gsk-fake", gemini_api_key="g-fake"))
    assert both.coach.provider == "gemini" and both.judge.provider == "groq"


def test_free_presets_carry_their_published_rate_limits_and_settings_override_them() -> None:
    config = resolve_ai_config(_settings("free", gemini_api_key="g-fake", groq_api_key="gsk-fake"))
    assert (config.judge.rpm, config.judge.tpm, config.judge.concurrency) == (30, 8000, 1)
    assert (config.coach.rpm, config.coach.tpm) == (10, 0)
    paid = resolve_ai_config(_settings("paid", openai_api_key="sk-fake", anthropic_api_key="sk-ant-fake"))
    assert (paid.judge.rpm, paid.judge.tpm, paid.coach.rpm) == (0, 0, 0)  # 0 = unlimited
    tuned = resolve_ai_config(
        _settings("free", gemini_api_key="g-fake", groq_api_key="gsk-fake", ai_judge_tpm=6000, ai_coach_rpm=5)
    )
    assert (tuned.judge.rpm, tuned.judge.tpm, tuned.coach.rpm) == (30, 6000, 5)
    assert tuned.as_dict()["judge"]["tpm"] == 6000


def test_nfr3_also_checks_the_fallback_models() -> None:
    """A fallback answers when the primary model is retired, so its family counts too."""
    config = resolve_ai_config(
        _settings("paid", openai_api_key="sk-fake", anthropic_api_key="sk-ant-fake", ai_judge_fallback_model="gpt-6-mini")
    )
    assert config.same_family and config.judge_blocked and "fallback" in config.judge_blocked


# =============================================================================
# parse_json_object
# =============================================================================
@pytest.mark.parametrize(
    "text",
    ['{"score": 3}', '```json\n{"score": 3}\n```', 'Here you go: {"score": 3} Hope that helps.'],
)
def test_parse_json_object_tolerates_wrappers(text: str) -> None:
    assert providers.parse_json_object(text) == {"score": 3}


@pytest.mark.parametrize("text", ["no json here", '{"score": 3', "[1, 2]"])
def test_parse_json_object_rejects_non_objects(text: str) -> None:
    with pytest.raises(ProviderOutputError):
        providers.parse_json_object(text)


# =============================================================================
# Clients (SDK replaced by fakes)
# =============================================================================
def test_offline_spec_has_no_client() -> None:
    assert providers.get_client(OFFLINE_COACH) is None


class _FakeMessages:
    def __init__(self, response: Any) -> None:
        self.response = response
        self.calls: list[dict[str, Any]] = []

    async def create(self, **kwargs: Any) -> Any:
        self.calls.append(kwargs)
        return self.response


def _anthropic_response(text: str, stop_reason: str = "end_turn") -> Any:
    usage = SimpleNamespace(input_tokens=10, output_tokens=5, cache_read_input_tokens=90, cache_creation_input_tokens=None)
    return SimpleNamespace(stop_reason=stop_reason, content=[SimpleNamespace(type="text", text=text)], usage=usage, model="claude-test")


async def test_anthropic_client_parses_structured_output() -> None:
    client = providers.AnthropicClient("claude-test", "sk-ant-fake", timeout=5)
    fake = _FakeMessages(_anthropic_response('{"evidence_found": false}'))
    client._client = SimpleNamespace(messages=fake)
    response = await client.generate_json(system="rules", user="data", schema={"type": "object"}, schema_name="t", temperature=0.7)
    assert response.data == {"evidence_found": False}
    assert response.input_tokens == 100 and response.applied["temperature"] is None  # temperature not sent
    assert "temperature" not in fake.calls[0]
    assert fake.calls[0]["output_config"]["format"]["type"] == "json_schema"


async def test_anthropic_refusal_is_an_output_error() -> None:
    client = providers.AnthropicClient("claude-test", "sk-ant-fake", timeout=5)
    client._client = SimpleNamespace(messages=_FakeMessages(_anthropic_response("", stop_reason="refusal")))
    with pytest.raises(ProviderOutputError):
        await client.generate_json(system="s", user="u", schema={"type": "object"}, schema_name="t")


class _Scripted:
    """A stand-in LLMClient that raises or answers as scripted."""

    provider, family, supports_temperature = "openai", "openai", False

    def __init__(self, model: str, error: Exception | None = None) -> None:
        self.model, self.error, self.calls = model, error, 0

    async def generate_json(self, **kwargs: Any) -> LLMResponse:
        self.calls += 1
        if self.error:
            raise self.error
        return LLMResponse(data={"ok": True}, raw_text="{}", provider=self.provider, model=self.model, latency_ms=1)


async def test_fallback_client_switches_when_the_model_is_retired() -> None:
    primary = _Scripted("gpt-old", ProviderModelNotFound("OpenAI does not know the model 'gpt-old'."))
    fallback = _Scripted("gpt-new")
    client = providers.FallbackClient(primary, fallback)
    response = await client.generate_json(system="s", user="u", schema={}, schema_name="t")
    assert response.model == "gpt-new" and response.applied["fallback_used"] is True  # NFR13: who answered
    await client.generate_json(system="s", user="u", schema={}, schema_name="t")
    assert primary.calls == 1 and fallback.calls == 2  # stays on the fallback
    assert client.model == "gpt-new"


@pytest.mark.parametrize(
    "error",
    [
        ProviderUnavailable("Request too large for model openai/gpt-oss-120b on tokens per minute"),
        ProviderOutputError("This model's maximum context length is 131072 tokens."),
        ProviderConfigError("groq rejected the request: the model field is malformed"),
    ],
)
async def test_fallback_client_keeps_the_model_for_other_errors(error: Exception) -> None:
    """Only a missing/retired model switches: "model" in an error text is not enough."""
    primary, fallback = _Scripted("gpt-x", error), _Scripted("gpt-y")
    client = providers.FallbackClient(primary, fallback)
    with pytest.raises(type(error)):
        await client.generate_json(system="s", user="u", schema={}, schema_name="t")
    assert fallback.calls == 0 and client.model == "gpt-x"


async def test_a_busy_coach_model_lets_the_fallback_answer_for_a_while(monkeypatch: pytest.MonkeyPatch) -> None:
    """Coach only: an overloaded primary (Gemini "504 DEADLINE_EXCEEDED") does not keep
    students waiting. The lighter fallback answers, and keeps answering for BUSY_COOLDOWN_S
    so nobody pays the same timeout again; then the primary is tried again."""
    providers.reset_clients()
    clock = [1000.0]
    monkeypatch.setattr(providers.time, "monotonic", lambda: clock[0])
    primary = _Scripted("gemini-flash", ProviderUnavailable("Gemini is unavailable right now (HTTP 504 DEADLINE_EXCEEDED)."))
    fallback = _Scripted("gemini-flash-lite")
    client = providers.FallbackClient(primary, fallback, fallback_when_busy=True)
    response = await client.generate_json(system="s", user="u", schema={}, schema_name="t")
    assert response.model == "gemini-flash-lite" and response.applied["fallback_used"] is True  # NFR13
    primary.error = None
    clock[0] += providers.BUSY_COOLDOWN_S - 1
    assert (await client.generate_json(system="s", user="u", schema={}, schema_name="t")).model == "gemini-flash-lite"
    assert primary.calls == 1  # resting: not asked again
    clock[0] += 2
    assert (await client.generate_json(system="s", user="u", schema={}, schema_name="t")).model == "gemini-flash"
    providers.reset_clients()


async def test_when_both_models_are_busy_the_primarys_wait_is_kept() -> None:
    providers.reset_clients()
    primary = _Scripted("gemini-flash", ProviderUnavailable("primary busy", retry_after=41))
    fallback = _Scripted("gemini-flash-lite", ProviderUnavailable("fallback busy"))
    client = providers.FallbackClient(primary, fallback, fallback_when_busy=True)
    with pytest.raises(ProviderUnavailable) as caught:
        await client.generate_json(system="s", user="u", schema={}, schema_name="t")
    assert caught.value.retry_after == 41 and fallback.calls == 1


def test_only_the_coach_falls_back_when_busy(monkeypatch: pytest.MonkeyPatch) -> None:
    """The Judge keeps one model per run (FR24); only the Coach trades model for speed."""
    monkeypatch.setattr(providers.settings, "openai_api_key", "sk-test")
    monkeypatch.setattr(providers.settings, "anthropic_api_key", "sk-ant-test")
    coach = providers._new_client(ModelSpec("coach", "openai", "gpt-a", fallback_model="gpt-b"), interactive=False)
    judge = providers._new_client(ModelSpec("judge", "anthropic", "claude-a", fallback_model="claude-b"), interactive=False)
    assert isinstance(coach.inner, providers.FallbackClient) and coach.inner.fallback_when_busy is True
    assert isinstance(judge.inner, providers.FallbackClient) and judge.inner.fallback_when_busy is False
    # The Coach's primary gets one short try (the fallback is its retry); the Judge's does not.
    assert coach.inner.primary._client.timeout == providers.COACH_PRIMARY_TIMEOUT_S
    assert coach.inner.primary._client.max_retries == 0
    assert judge.inner.primary._client.max_retries == providers.BACKGROUND_SDK_RETRIES


async def test_fallback_client_does_not_hide_a_bad_key() -> None:
    primary = _Scripted("gpt-x", ProviderConfigError("The OpenAI API key was rejected."))
    client = providers.FallbackClient(primary, _Scripted("gpt-y"))
    with pytest.raises(ProviderConfigError):
        await client.generate_json(system="s", user="u", schema={}, schema_name="t")
