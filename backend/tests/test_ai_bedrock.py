"""Amazon Bedrock (Converse API) client, Bedrock presets, model families and the
event-loop-safe client cache. No network: a real boto3 client with botocore's Stubber, or
fakes that raise botocore's own exceptions; credentials are made-up strings."""

from __future__ import annotations

import asyncio
import threading
from typing import Any

import boto3
import pytest
from botocore import exceptions as boto_errors
from botocore.stub import ANY, Stubber

from app.ai import pacing, providers
from app.ai.base import (
    BEDROCK_COACH,
    BEDROCK_JUDGE,
    ModelSpec,
    ProviderConfigError,
    ProviderModelNotFound,
    ProviderOutputError,
    ProviderUnavailable,
    model_family,
    resolve_ai_config,
)
from app.config import Settings, settings
from app.schemas.admin import AIConfigOut

NOVA = "global.amazon.nova-2-lite-v1:0"
HAIKU = "global.anthropic.claude-haiku-5-5"
SCHEMA = {"type": "object", "properties": {"ok": {"type": "boolean"}}, "required": ["ok"], "additionalProperties": False}


@pytest.fixture(autouse=True)
def _fresh_clients() -> Any:
    """Clients, limiters and learned model capabilities are process-wide: start clean."""
    providers.reset_clients()
    yield
    providers.reset_clients()


def _boto() -> Any:
    return boto3.session.Session().client(
        "bedrock-runtime", region_name="ap-southeast-1", aws_access_key_id="testing", aws_secret_access_key="testing"
    )


def _answer(content: list[dict[str, Any]], stop: str = "tool_use", **usage: int) -> dict[str, Any]:
    tokens = {"inputTokens": 120, "outputTokens": 9, "totalTokens": 129, **usage}
    return {
        "output": {"message": {"role": "assistant", "content": content}},
        "stopReason": stop,
        "usage": tokens,
        "metrics": {"latencyMs": 412},
        "ResponseMetadata": {"RequestId": "req-123", "HTTPStatusCode": 200},
    }


def _tool_answer(data: dict[str, Any], **usage: int) -> dict[str, Any]:
    return _answer([{"toolUse": {"toolUseId": "t1", "name": "judge_score", "input": data}}], **usage)


async def _ask(client: providers.BedrockClient, **overrides: Any) -> Any:
    call = {"system": "rules", "user": "data", "schema": SCHEMA, "schema_name": "judge_score", "max_tokens": 300}
    return await client.generate_json(**{**call, **overrides})


def _error(stub: Stubber, code: str, status: int, message: str, headers: dict[str, str] | None = None) -> None:
    stub.add_client_error(
        "converse", service_error_code=code, service_message=message, http_status_code=status,
        response_meta={"HTTPHeaders": headers or {}},
    )


# =============================================================================
# Converse: structured JSON through a forced tool
# =============================================================================
async def test_tool_use_answer_is_the_json_object() -> None:
    boto = _boto()
    client = providers.BedrockClient(HAIKU, "ap-southeast-1", 45, client=boto)
    expected = {
        "modelId": HAIKU,
        "system": [{"text": "rules"}],
        "messages": [{"role": "user", "content": [{"text": "data"}]}],
        "inferenceConfig": {"maxTokens": 300},  # Claude: no temperature, even when asked
        "toolConfig": {
            "tools": [{"toolSpec": {"name": "judge_score", "description": ANY, "inputSchema": {"json": SCHEMA}}}],
            "toolChoice": {"tool": {"name": "judge_score"}},
        },
    }
    with Stubber(boto) as stub:
        stub.add_response("converse", _tool_answer({"ok": True}, cacheReadInputTokens=30), expected)
        response = await _ask(client, temperature=0.7)
        stub.assert_no_pending_responses()
    assert response.data == {"ok": True} and response.provider == "bedrock" and response.model == HAIKU
    assert response.input_tokens == 150 and response.output_tokens == 9 and response.request_id == "req-123"
    assert response.applied["temperature"] is None and response.applied["structured_output"] == "tool"
    assert response.applied["max_tokens"] == 300 and response.latency_ms >= 0
    assert not client.supports_temperature and client.family == "anthropic"


async def test_nova_accepts_a_temperature() -> None:
    boto = _boto()
    client = providers.BedrockClient(NOVA, "ap-southeast-1", 45, client=boto)
    with Stubber(boto) as stub:
        stub.add_response(
            "converse", _tool_answer({"ok": True}),
            {"modelId": NOVA, "system": ANY, "messages": ANY, "toolConfig": ANY,
             "inferenceConfig": {"maxTokens": 300, "temperature": 0.7}},
        )
        response = await _ask(client, temperature=0.7)
    assert response.applied["temperature"] == 0.7 and client.supports_temperature and client.family == "amazon"


async def test_models_without_forced_tools_step_down_to_prompt_only_json() -> None:
    boto = _boto()
    client = providers.BedrockClient("apac.amazon.nova-micro-v1:0", "ap-southeast-1", 45, client=boto)
    with Stubber(boto) as stub:
        _error(stub, "ValidationException", 400, "This model doesn't support the toolConfig.toolChoice.tool field.")
        _error(stub, "ValidationException", 400, "This model doesn't support tool use.")
        stub.add_response(
            "converse", _answer([{"text": 'Here: {"ok": true}'}], stop="end_turn"),
            {"modelId": ANY, "system": ANY, "messages": ANY, "inferenceConfig": ANY},  # no toolConfig any more
        )
        response = await _ask(client)
        stub.assert_no_pending_responses()
    assert response.data == {"ok": True} and response.applied["structured_output"] == "prompt"
    # Remembered per process: a client in another event loop starts in prompt mode at once.
    assert providers.BedrockClient("apac.amazon.nova-micro-v1:0", "ap-southeast-1", 45, client=boto)._mode == "prompt"


async def test_a_bad_request_does_not_switch_off_tools() -> None:
    boto = _boto()
    client = providers.BedrockClient(NOVA, "ap-southeast-1", 45, client=boto)
    with Stubber(boto) as stub:
        _error(stub, "ValidationException", 400, "Malformed input request: #/messages: expected minimum item count: 1")
        with pytest.raises(ProviderConfigError) as info:
            await _ask(client)
    assert not isinstance(info.value, ProviderModelNotFound) and client._mode == "tool"


# =============================================================================
# Error mapping
# =============================================================================
@pytest.mark.parametrize(
    ("code", "status", "message", "expected"),
    [
        ("ThrottlingException", 429, "Too many requests, please wait before trying again.", ProviderUnavailable),
        ("ServiceUnavailableException", 503, "Service unavailable.", ProviderUnavailable),
        ("ModelNotReadyException", 429, "Model is not ready.", ProviderUnavailable),
        ("InternalServerException", 500, "Internal error.", ProviderUnavailable),
        ("ModelTimeoutException", 408, "Model timed out.", ProviderUnavailable),
        ("ResourceNotFoundException", 404, "Model not found.", ProviderModelNotFound),
        ("ValidationException", 400, "The provided model identifier is invalid.", ProviderModelNotFound),
        ("ValidationException", 400, "Input is too long for requested model.", ProviderOutputError),
        ("ValidationException", 400, "Extra inputs are not permitted", ProviderConfigError),
        ("ExpiredTokenException", 403, "The security token included in the request is expired", ProviderConfigError),
    ],
)
async def test_bedrock_errors_are_classified(code: str, status: int, message: str, expected: type[Exception]) -> None:
    boto = _boto()
    client = providers.BedrockClient(NOVA, "ap-southeast-1", 45, client=boto)
    with Stubber(boto) as stub:
        _error(stub, code, status, message)
        with pytest.raises(expected) as info:
            await _ask(client)
    if expected is ProviderConfigError:
        assert not isinstance(info.value, ProviderModelNotFound)


async def test_throttling_keeps_the_retry_after_header_and_access_denied_says_what_to_do() -> None:
    boto = _boto()
    client = providers.BedrockClient(HAIKU, "ap-southeast-1", 45, client=boto)
    with Stubber(boto) as stub:
        _error(stub, "ThrottlingException", 429, "Rate exceeded", headers={"retry-after": "3"})
        _error(stub, "AccessDeniedException", 403, "You don't have access to the model with the specified model ID.")
        with pytest.raises(ProviderUnavailable) as busy:
            await _ask(client)
        with pytest.raises(ProviderConfigError) as denied:
            await _ask(client)
    assert busy.value.retry_after == 3
    assert "Model access" in str(denied.value) and "bedrock:InvokeModel" in str(denied.value) and HAIKU in str(denied.value)


class _Raising:
    def __init__(self, error: BaseException) -> None:
        self.error = error

    def converse(self, **_: Any) -> Any:
        raise self.error


@pytest.mark.parametrize(
    "error",
    [
        boto_errors.EndpointConnectionError(endpoint_url="https://bedrock-runtime.ap-southeast-1.amazonaws.com"),
        boto_errors.ReadTimeoutError(endpoint_url="https://bedrock-runtime.ap-southeast-1.amazonaws.com"),
        boto_errors.ConnectTimeoutError(endpoint_url="https://bedrock-runtime.ap-southeast-1.amazonaws.com"),
    ],
)
async def test_network_errors_are_unavailable(error: BaseException) -> None:
    with pytest.raises(ProviderUnavailable):
        await _ask(providers.BedrockClient(NOVA, "ap-southeast-1", 45, client=_Raising(error)))


async def test_missing_aws_credentials_are_a_setup_problem() -> None:
    client = providers.BedrockClient(NOVA, "ap-southeast-1", 45, client=_Raising(boto_errors.NoCredentialsError()))
    with pytest.raises(ProviderConfigError, match="aws login"):
        await _ask(client)


@pytest.mark.parametrize(
    ("stop", "words"),
    [
        ("max_tokens", "cut off"),
        ("content_filtered", "declined"),
        ("guardrail_intervened", "declined"),
        ("malformed_tool_use", "malformed"),
        ("model_context_window_exceeded", "context window"),
    ],
)
async def test_stop_reasons_are_output_errors(stop: str, words: str) -> None:
    boto = _boto()
    client = providers.BedrockClient(NOVA, "ap-southeast-1", 45, client=boto)
    with Stubber(boto) as stub:
        stub.add_response("converse", _answer([{"text": '{"ok": tr'}], stop=stop))
        with pytest.raises(ProviderOutputError, match=words):
            await _ask(client)


async def test_retired_primary_falls_back_to_the_second_model() -> None:
    boto = _boto()
    primary = providers.BedrockClient(BEDROCK_JUDGE.model, "ap-southeast-1", 45, client=boto)
    fallback = providers.BedrockClient(str(BEDROCK_JUDGE.fallback_model), "ap-southeast-1", 45, client=boto)
    client = providers.FallbackClient(primary, fallback)
    with Stubber(boto) as stub:
        _error(stub, "ResourceNotFoundException", 404, "Model not found.")
        stub.add_response("converse", _tool_answer({"ok": True}), {"modelId": BEDROCK_JUDGE.fallback_model, "system": ANY,
                                                                    "messages": ANY, "inferenceConfig": ANY, "toolConfig": ANY})
        response = await _ask(client)
    assert response.model == BEDROCK_JUDGE.fallback_model and response.applied["fallback_used"] is True


# =============================================================================
# Families, presets, region and the System status
# =============================================================================
@pytest.mark.parametrize(
    ("provider", "model", "family"),
    [
        ("bedrock", "global.amazon.nova-2-lite-v1:0", "amazon"),
        ("bedrock", "apac.amazon.nova-lite-v1:0", "amazon"),
        ("bedrock", "amazon.titan-text-express-v1", "amazon"),
        ("bedrock", "global.anthropic.claude-haiku-5-5", "anthropic"),
        ("bedrock", "us.anthropic.claude-sonnet-5-5", "anthropic"),
        ("bedrock", "us-gov.anthropic.claude-haiku-4-5-20251001-v1:0", "anthropic"),
        ("bedrock", "eu.meta.llama3-2-3b-instruct-v1:0", "meta"),
        ("bedrock", "mistral.mistral-large-2407-v1:0", "mistral"),
        ("bedrock", "jp.deepseek.r1-v1:0", "deepseek"),
        ("bedrock", "qwen.qwen3-32b-v1:0", "alibaba"),
        ("bedrock", "openai.gpt-oss-120b-1:0", "openai"),
        ("openai", "gpt-5.1", "openai"),  # a dotted name that is not a Bedrock id
        ("gemini", "gemini-3.8-flash", "google"),
        ("groq", "qwen/qwen3.8-27b", "alibaba"),
    ],
)
def test_model_families_of_bedrock_ids(provider: str, model: str, family: str) -> None:
    assert model_family(provider, model) == family


def _settings(**values: Any) -> Settings:
    keys = ("openai_api_key", "anthropic_api_key", "gemini_api_key", "groq_api_key", "ai_coach_provider",
            "ai_coach_model", "ai_coach_fallback_model", "ai_judge_provider", "ai_judge_model", "ai_judge_fallback_model")
    base: dict[str, Any] = {**dict.fromkeys(keys), "ai_preset": "auto", "ai_allow_same_family": False}
    preset = values.pop("ai_preset", "auto")
    cfg = Settings(_env_file=None, **{**base, **values})
    # config.py does not list "bedrock" among the AI_PRESET values yet (the lead's file).
    return cfg.model_copy(update={"ai_preset": preset})


def test_bedrock_preset_puts_amazon_coach_and_anthropic_judge_on_bedrock() -> None:
    config = resolve_ai_config(_settings(ai_preset="bedrock"))
    assert (config.coach, config.judge) == (BEDROCK_COACH, BEDROCK_JUDGE)
    assert (config.coach.family, config.judge.family) == ("amazon", "anthropic")  # NFR3
    assert not config.errors and not config.warnings and config.judge_blocked is None  # no API key needed
    status = config.as_dict()
    assert status["coach"]["auth"] == status["judge"]["auth"] == "aws-role" and status["judge"]["has_key"] is True
    assert status["judge"]["fallback_family"] == "anthropic" and status["coach"]["rpm"] == 0
    AIConfigOut.model_validate(status)  # the System status page still accepts the shape


def test_single_roles_on_bedrock_and_auto_never_picks_it() -> None:
    coach_only = resolve_ai_config(_settings(ai_preset="paid", anthropic_api_key="sk-ant-fake", ai_coach_provider="bedrock"))
    assert coach_only.coach.provider == "bedrock" and coach_only.judge.provider == "anthropic" and not coach_only.errors
    assert coach_only.as_dict()["judge"]["auth"] == "api-key"
    judge_only = resolve_ai_config(_settings(ai_preset="free", gemini_api_key="g-fake", ai_judge_provider="bedrock"))
    assert judge_only.judge == BEDROCK_JUDGE and judge_only.coach.provider == "gemini"
    assert resolve_ai_config(_settings()).judge.is_offline  # it costs money: never chosen automatically
    same = resolve_ai_config(_settings(ai_preset="bedrock", ai_coach_model="global.anthropic.claude-sonnet-5-5"))
    assert same.judge_blocked and "different model family" in same.judge_blocked


def test_bedrock_region_resolution(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in ("AWS_REGION", "AWS_DEFAULT_REGION"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setattr(settings, "bedrock_region", None, raising=False)
    monkeypatch.setattr(settings, "s3_region", None)
    assert providers.bedrock_region() == "ap-southeast-1"
    monkeypatch.setenv("AWS_DEFAULT_REGION", "us-east-1")
    assert providers.bedrock_region() == "us-east-1"
    monkeypatch.setattr(settings, "s3_region", "eu-west-1")
    assert providers.bedrock_region() == "eu-west-1"
    monkeypatch.setattr(settings, "bedrock_region", "ap-northeast-1", raising=False)
    assert providers.bedrock_region() == "ap-northeast-1"


def _isolated_aws(monkeypatch: pytest.MonkeyPatch, tmp_path: Any) -> None:
    """Made-up credentials from the environment; the developer's ~/.aws files are not read."""
    monkeypatch.setenv("AWS_CONFIG_FILE", str(tmp_path / "config"))
    monkeypatch.setenv("AWS_SHARED_CREDENTIALS_FILE", str(tmp_path / "credentials"))
    monkeypatch.setenv("AWS_ACCESS_KEY_ID", "testing")
    monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", "testing")
    monkeypatch.setattr(settings, "bedrock_region", "ap-southeast-1", raising=False)
    providers._boto_clients.clear()


async def test_one_boto3_client_per_process_with_interactive_limits(monkeypatch: pytest.MonkeyPatch, tmp_path: Any) -> None:
    _isolated_aws(monkeypatch, tmp_path)
    background = providers.get_client(BEDROCK_JUDGE)
    interactive = providers.get_client(BEDROCK_JUDGE, interactive=True)
    assert background.inner.primary._client is None  # nothing is created on the event loop
    # Created lazily in a worker thread, once per process (and per timeout), shared by all clients.
    first = await asyncio.to_thread(providers._bedrock_runtime, "ap-southeast-1", settings.ai_request_timeout_s, 2)
    second = await asyncio.to_thread(providers._bedrock_runtime, "ap-southeast-1", settings.ai_request_timeout_s, 2)
    quick = await asyncio.to_thread(providers._bedrock_runtime, "ap-southeast-1", settings.ai_interactive_timeout_s, 1)
    assert first is second and quick is not first
    assert quick.meta.config.retries["total_max_attempts"] == 2  # interactive: at most ONE retry
    assert first.meta.config.retries["total_max_attempts"] == 3 and quick.meta.config.read_timeout == settings.ai_interactive_timeout_s
    assert interactive.inner.primary._timeout == settings.ai_interactive_timeout_s and interactive.inner.primary._retries == 1
    providers._boto_clients.clear()


async def test_aws_login_without_its_optional_dependency_is_explained(monkeypatch: pytest.MonkeyPatch, tmp_path: Any) -> None:
    error = boto_errors.MissingDependencyException(msg='You will need to pip install "botocore[crt]"')
    client = providers.BedrockClient(NOVA, "ap-southeast-1", 45, client=_Raising(error))
    with pytest.raises(ProviderConfigError, match="export-credentials"):
        await _ask(client)


# =============================================================================
# Event loops: one client per loop, one pacing budget per process
# =============================================================================
def test_get_client_gives_each_event_loop_its_own_client_but_one_pacing_budget(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "groq_api_key", "gsk-fake")
    spec = ModelSpec("judge", "groq", "openai/gpt-oss-120b", rpm=1)

    async def in_a_loop() -> tuple[Any, Any, float]:
        client = providers.get_client(spec)
        assert providers.get_client(spec) is client  # cached inside one loop
        waited = client.limiter.delay(10)  # how long until this loop may call (shared window)
        await client.limiter.acquire(10, max_wait=100)
        return client, client.limiter, waited

    first, limiter_a, waited_a = asyncio.run(in_a_loop())
    with pytest.raises(ProviderUnavailable):  # the second loop sees the first loop's call (rpm = 1)
        asyncio.run(asyncio.wait_for(pacing.RateLimiter.acquire(limiter_a, 10, max_wait=0.1), 5))
    second = asyncio.run(_client_in_loop(spec))
    assert first is not second and first.inner is not second.inner  # no SDK client crosses loops
    assert second.limiter is limiter_a and waited_a == 0
    assert all(not loop.is_closed() for loop in providers._clients)  # closed loops were dropped


async def _client_in_loop(spec: ModelSpec) -> Any:
    return providers.get_client(spec)


def test_loops_in_different_threads_share_the_budget_without_double_booking(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "groq_api_key", "gsk-fake")
    spec = ModelSpec("coach", "groq", "qwen/qwen3.8-27b", rpm=3)
    granted: list[bool] = []
    clients: list[Any] = []

    def request() -> None:  # like a web request: its own thread, its own event loop
        async def run() -> None:
            client = providers.get_client(spec, interactive=True)
            clients.append(client)
            try:
                await client.limiter.acquire(10, max_wait=0)
                granted.append(True)
            except ProviderUnavailable:
                granted.append(False)

        asyncio.run(run())

    threads = [threading.Thread(target=request) for _ in range(6)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(10)
    assert granted.count(True) == 3 and len(granted) == 6  # exactly the budget, never more
    assert len({id(c) for c in clients}) == 6 and len({id(c.limiter) for c in clients}) == 1
