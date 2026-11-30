"""Concrete language-model clients, each built on the provider's OFFICIAL SDK.

    AnthropicClient   anthropic   (Claude)               structured output via output_config.format
    OpenAIClient      openai      (OpenAI and Groq)      response_format json_schema (strict)
    GeminiClient      google-genai (Gemini)              response_json_schema

All three return an LLMResponse holding a parsed JSON object and normalise errors into
ProviderUnavailable (retry later), ProviderConfigError (fix the setup; its subclass
ProviderModelNotFound means the model is unknown or retired) or ProviderOutputError (try
again with a stricter instruction).

Error policy (NFR14)
--------------------
* Rate limits, quotas and spend limits (HTTP 402/413/429, "rate_limit_exceeded",
  "Request too large", "insufficient_quota"), overload, 5xx, timeouts and network errors
  are ProviderUnavailable: the job queue waits and retries, a campaign never fails. When
  the provider says how long to wait (Retry-After, retry-after-ms, x-ratelimit-reset-*,
  Gemini's RetryInfo), that is kept in `retry_after`.
* A request the model cannot answer AS ASKED - its JSON failed the schema in this one
  generation (Groq: "json_validate_failed"), or the input exceeded the context window - is
  ProviderOutputError: the caller retries or escalates that one task.
* Structured outputs are switched off for a client (prompt-only JSON from then on) ONLY
  when the provider says clearly that this model does not support them. A single bad
  generation never flips that switch.

Sampling temperature
--------------------
The current Anthropic API (version 2026-10-21) rejects `temperature` on every Claude
model, and OpenAI's GPT-5-family reasoning models only accept the default. Each client
therefore declares `supports_temperature`; when a caller asks for a temperature the
client cannot honour, the request is sent WITHOUT it and `applied["temperature"]` is
None. Judge runs record this (NFR13) so the consistency study reports what really ran.

Background and interactive clients
----------------------------------
`get_client(spec)` returns the BACKGROUND client (Judge runs): settings.ai_request_timeout_s
per request and the SDK's usual 2 retries. `get_client(spec, interactive=True)` returns the
INTERACTIVE client (Coach, rubric re-parse, admin "Test connection"): every call - pacing
wait, SDK retry and all - must finish within settings.ai_interactive_timeout_s, so the
answer arrives before the CDN's 60-second limit; the SDK retries at most once. Both are
paced by the role's limiter (app.ai.pacing).
"""

from __future__ import annotations

import asyncio
import email.utils
import importlib
import json
import logging
import re
import time
from datetime import UTC, datetime
from typing import Any

from app.ai.base import (
    LLMClient,
    LLMResponse,
    ModelSpec,
    ProviderConfigError,
    ProviderError,
    ProviderModelNotFound,
    ProviderOutputError,
    ProviderUnavailable,
    model_family,
)
from app.ai.pacing import RateLimiter, limiter_for, reset_limiters
from app.config import settings
from app.rag.text import approx_tokens

log = logging.getLogger("pitchfund.ai")

_JSON_OBJECT_RE = re.compile(r"\{.*\}", re.DOTALL)
# Reasoning models served in JSON mode may still put their thinking before the answer.
_THINK_RE = re.compile(r"<think>.*?(?:</think>|$)", re.DOTALL | re.IGNORECASE)
DEFAULT_MAX_TOKENS = 4000
INTERACTIVE_SDK_RETRIES = 1
BACKGROUND_SDK_RETRIES = 2
# An interactive call waits at most this long for a pacing slot before answering "busy".
INTERACTIVE_MAX_PACING_WAIT_S = 10.0
# The smallest answer budget the pacing wrapper will shrink max_tokens to (see PacedClient).
MIN_ANSWER_TOKENS = 1024


def parse_json_object(text: str) -> dict[str, Any]:
    """Parse a JSON object, tolerating code fences, a <think> block or stray prose around it."""
    cleaned = _THINK_RE.sub("", text).strip()
    if cleaned.startswith("```"):
        cleaned = re.sub(r"^```(?:json)?\s*|\s*```$", "", cleaned, flags=re.IGNORECASE | re.DOTALL).strip()
    try:
        value = json.loads(cleaned)
    except json.JSONDecodeError:
        match = _JSON_OBJECT_RE.search(cleaned)
        if not match:
            raise ProviderOutputError("The model did not return JSON.") from None
        try:
            value = json.loads(match.group(0))
        except json.JSONDecodeError as exc:
            raise ProviderOutputError(f"The model returned malformed JSON: {exc}") from exc
    if not isinstance(value, dict):
        raise ProviderOutputError("The model returned JSON that is not an object.")
    return value


def _schema_instruction(schema: dict[str, Any]) -> str:
    return (
        "\n\nReturn ONLY a JSON object (no prose, no code fences) that matches this JSON schema:\n"
        + json.dumps(schema, separators=(",", ":"))
    )


# =============================================================================
# Shared error helpers
# =============================================================================
_DURATION_PART = re.compile(r"(\d+(?:\.\d+)?)(ms|h|m|s)")
_UNSUPPORTED_WORDS = ("not supported", "unsupported", "does not support", "not available for this model")
_CONTEXT_WORDS = (
    "context length", "context_length", "context window", "maximum context", "prompt is too long",
    "input is too long", "too many tokens", "exceeds the maximum number of tokens",
)
_QUOTA_WORDS = ("rate_limit", "rate limit", "request too large", "quota", "spend limit", "spending limit", "billing")


def duration_seconds(value: str | None) -> float | None:
    """'7.66s', '2m59.56s', '1h2m', '250ms' or a plain number of seconds -> seconds."""
    if not value:
        return None
    text = str(value).strip().lower()
    try:
        return max(0.0, float(text))
    except ValueError:
        pass
    parts = _DURATION_PART.findall(text)
    if not parts:
        return None
    return sum(float(amount) * {"ms": 0.001, "s": 1.0, "m": 60.0, "h": 3600.0}[unit] for amount, unit in parts)


def retry_after_from_headers(headers: Any) -> float | None:
    """How long the provider asked us to wait, from the standard and vendor headers."""
    if headers is None:
        return None
    try:
        get = headers.get
    except AttributeError:
        return None
    milliseconds = get("retry-after-ms")
    if milliseconds:
        try:
            return max(0.0, float(milliseconds) / 1000)
        except ValueError:
            pass
    retry_after = get("retry-after")
    if retry_after:
        seconds = duration_seconds(retry_after)
        if seconds is not None:
            return seconds
        try:  # Retry-After may also be an HTTP date
            when = email.utils.parsedate_to_datetime(retry_after)
            return max(0.0, (when - datetime.now(UTC)).total_seconds())
        except (TypeError, ValueError):
            pass
    resets = [duration_seconds(get(name)) for name in ("x-ratelimit-reset-tokens", "x-ratelimit-reset-requests")]
    known = [seconds for seconds in resets if seconds is not None]
    return max(known) if known else None


def _headers_of(exc: BaseException) -> Any:
    return getattr(getattr(exc, "response", None), "headers", None)


def _unavailable(message: str, exc: BaseException, retry_after: float | None = None) -> ProviderUnavailable:
    return ProviderUnavailable(message, retry_after=retry_after if retry_after is not None else retry_after_from_headers(_headers_of(exc)))


def _mentions(text: str, words: tuple[str, ...]) -> bool:
    return any(word in text for word in words)


def _transport_errors() -> tuple[type[BaseException], ...]:
    """Network and timeout exceptions the SDKs may let through. google-genai 3.5 talks
    HTTP through httpx2 (or httpx), whose TransportError covers timeouts (ReadTimeout,
    ConnectTimeout ...), connection errors and protocol errors; none of them is a
    TimeoutError/OSError, so both packages are named explicitly."""
    classes: list[type[BaseException]] = [TimeoutError, ConnectionError, OSError]
    for name in ("httpx", "httpx2"):
        try:
            module = importlib.import_module(name)
        except ImportError:  # pragma: no cover - depends on the installed SDK version
            continue
        classes.append(module.TransportError)
    return tuple(classes)


# =============================================================================
# Anthropic (Claude) - official `anthropic` SDK
# =============================================================================
class AnthropicClient:
    provider = "anthropic"
    supports_temperature = False  # sampling parameters are rejected by the current API

    def __init__(self, model: str, api_key: str, timeout: float, max_retries: int = BACKGROUND_SDK_RETRIES) -> None:
        import anthropic

        self._anthropic = anthropic
        self.model = model
        self.family = model_family(self.provider, model)
        self._client = anthropic.AsyncAnthropic(api_key=api_key, timeout=timeout, max_retries=max_retries)
        self._structured_ok = True  # False once the API says this model has no structured outputs

    @staticmethod
    def _rejects_structured_output(exc: Any) -> bool:
        """Only a clear 'this model does not support structured outputs' switches to
        prompt-only JSON; any other 400 is a real request problem. The SDK's stable
        `error_code` is checked first, the message second."""
        message = str(exc).lower()
        code = str(getattr(exc, "error_code", None) or "").lower()
        about_format = (
            "structured" in code or "format" in code or "structured output" in message
            or ("format" in message and "output_config" in message)
        )
        unsupported = "unsupported" in code or "not_supported" in code or _mentions(message, _UNSUPPORTED_WORDS)
        return about_format and unsupported

    def _status_error(self, exc: Any) -> ProviderError:
        a = self._anthropic
        message = str(exc).lower()
        status = int(getattr(exc, "status_code", 0) or 0)
        if isinstance(exc, (a.AuthenticationError, a.PermissionDeniedError)) and not _mentions(message, _QUOTA_WORDS):
            return ProviderConfigError("The Anthropic API key was rejected. Check ANTHROPIC_API_KEY.")
        if isinstance(exc, a.NotFoundError) or status == 404:
            return ProviderModelNotFound(f"Anthropic does not know the model '{self.model}'.")
        if status in (402, 408, 409, 413, 429) or status >= 500 or _mentions(message, _QUOTA_WORDS):
            return _unavailable(f"Anthropic is unavailable right now (HTTP {status}: {exc.__class__.__name__}).", exc)
        if _mentions(message, _CONTEXT_WORDS):
            return ProviderOutputError("The request was longer than the model's context window.")
        return ProviderConfigError(f"Anthropic rejected the request (HTTP {status}): {exc}")

    async def generate_json(
        self,
        *,
        system: str,
        user: str,
        schema: dict[str, Any],
        schema_name: str,
        max_tokens: int = DEFAULT_MAX_TOKENS,
        temperature: float | None = None,
        effort: str | None = None,
    ) -> LLMResponse:
        a = self._anthropic
        output_config: dict[str, Any] = {}
        if effort:
            output_config["effort"] = effort
        structured = self._structured_ok
        system_text = system if structured else system + _schema_instruction(schema)
        if structured:
            output_config["format"] = {"type": "json_schema", "schema": schema}
        kwargs: dict[str, Any] = {
            "model": self.model,
            "max_tokens": max_tokens,
            # Stable instructions first, cached across the many calls of one judging run.
            "system": [{"type": "text", "text": system_text, "cache_control": {"type": "ephemeral"}}],
            "messages": [{"role": "user", "content": user}],
        }
        if output_config:
            kwargs["output_config"] = output_config

        started = time.perf_counter()
        try:
            response = await self._client.messages.create(**kwargs)
        except a.BadRequestError as exc:
            if structured and self._rejects_structured_output(exc):
                log.warning("model %s does not support structured output; using prompt-only JSON", self.model)
                self._structured_ok = False  # a capability of the model: remembered for this client
                return await self.generate_json(
                    system=system, user=user, schema=schema, schema_name=schema_name,
                    max_tokens=max_tokens, temperature=temperature, effort=effort,
                )
            raise self._status_error(exc) from exc
        except a.APIStatusError as exc:
            raise self._status_error(exc) from exc
        except (a.APITimeoutError, a.APIConnectionError) as exc:
            raise ProviderUnavailable(f"Anthropic could not be reached: {exc.__class__.__name__}") from exc
        latency = int((time.perf_counter() - started) * 1000)

        if response.stop_reason == "refusal":
            raise ProviderOutputError("The model declined to answer.")
        if response.stop_reason == "max_tokens":
            raise ProviderOutputError("The model's answer was cut off (max_tokens).")
        if response.stop_reason == "model_context_window_exceeded":
            raise ProviderOutputError(
                "The model's context window was full before it finished the answer (model_context_window_exceeded)."
            )
        text = next((block.text for block in response.content if block.type == "text"), "")
        data = parse_json_object(text)
        usage = response.usage
        input_tokens = (usage.input_tokens or 0) + (usage.cache_read_input_tokens or 0) + (usage.cache_creation_input_tokens or 0)
        return LLMResponse(
            data=data,
            raw_text=text,
            provider=self.provider,
            model=response.model or self.model,
            latency_ms=latency,
            input_tokens=input_tokens,
            output_tokens=usage.output_tokens,
            request_id=getattr(response, "_request_id", None),
            applied={"temperature": None, "effort": effort, "structured_output": structured, "max_tokens": max_tokens},
        )


# =============================================================================
# OpenAI and Groq - official `openai` SDK (Groq serves an OpenAI-compatible API)
# =============================================================================
_REASONING_PREFIXES = ("gpt-5", "gpt-6", "o1", "o3", "o4", "gpt-oss")
# Groq enforces json_schema only on some models (its "Structured Outputs" list); the others
# (e.g. qwen/qwen3.8-27b) support JSON mode, so they start in json_object mode instead of
# spending a request on a predictable 400.
_GROQ_JSON_SCHEMA_PREFIXES = ("openai/gpt-oss", "moonshotai/kimi-k2", "meta-llama/llama-4")
# Groq's Qwen models think before they answer; reasoning_format "hidden" keeps the thinking
# out of the JSON answer (and out of the stored raw response).
_GROQ_HIDDEN_REASONING_PREFIXES = ("qwen/",)
# Groq's answer when ONE generation did not produce schema-valid JSON.
_GENERATION_FAILED = ("json_validate_failed", "failed to generate json", "does not match the expected schema", "failed_generation")


class OpenAIClient:
    def __init__(
        self,
        provider: str,
        model: str,
        api_key: str,
        base_url: str | None,
        timeout: float,
        max_retries: int = BACKGROUND_SDK_RETRIES,
    ) -> None:
        import openai

        self._openai = openai
        self.provider = provider
        self.model = model
        self.family = model_family(provider, model)
        bare = model.lower().split("/")[-1]
        self._reasoning = bare.startswith(_REASONING_PREFIXES)
        # OpenAI's reasoning models accept only the default temperature; Groq's open models accept it.
        self.supports_temperature = provider == "groq" or not self._reasoning
        self._client = openai.AsyncOpenAI(api_key=api_key, base_url=base_url, timeout=timeout, max_retries=max_retries)
        schema_ok = provider != "groq" or model.lower().startswith(_GROQ_JSON_SCHEMA_PREFIXES)
        self._schema_mode = "json_schema" if schema_ok else "json_object"
        hide = provider == "groq" and model.lower().startswith(_GROQ_HIDDEN_REASONING_PREFIXES)
        self._reasoning_format: str | None = "hidden" if hide else None  # None once the endpoint rejects it

    def _effort(self, effort: str | None) -> str | None:
        if not effort or not self._reasoning:
            return None
        if self.provider == "groq" and effort not in ("low", "medium", "high"):
            return "low" if effort in ("minimal", "none") else "high"
        return effort

    @staticmethod
    def _error_fields(exc: Any) -> tuple[int, str, str, str]:
        code = str(getattr(exc, "code", None) or "").lower()
        param = str(getattr(exc, "param", None) or "").lower()
        return int(getattr(exc, "status_code", 0) or 0), code, param, str(exc).lower()

    def _rejects_reasoning_format(self, exc: Any) -> bool:
        _, code, param, message = self._error_fields(exc)
        return param == "reasoning_format" or ("reasoning_format" in message and (
            code in ("unsupported_parameter", "unsupported_value") or _mentions(message, _UNSUPPORTED_WORDS)
            or "unknown" in message or "unrecognized" in message
        ))

    def _rejects_json_schema(self, exc: Any) -> bool:
        """True only when the endpoint says this MODEL does not support json_schema."""
        _, code, param, message = self._error_fields(exc)
        about_format = param.startswith("response_format") or "response_format" in message or "json_schema" in message
        unsupported = code in ("unsupported_parameter", "unsupported_value") or _mentions(message, _UNSUPPORTED_WORDS)
        return about_format and unsupported

    def _status_error(self, exc: Any) -> ProviderError:
        o = self._openai
        status, code, _, message = self._error_fields(exc)
        if status == 404 or code == "model_not_found" or "decommissioned" in message or "does not exist" in message:
            return ProviderModelNotFound(f"{self.provider} does not know the model '{self.model}' (it may be retired).")
        if code == "json_validate_failed" or _mentions(message, _GENERATION_FAILED):
            return ProviderOutputError("The model's JSON did not match the required schema in this answer.")
        if code in ("context_length_exceeded",) or _mentions(message, _CONTEXT_WORDS):
            return ProviderOutputError("The request was longer than the model's context window.")
        quota = code in ("rate_limit_exceeded", "insufficient_quota") or _mentions(message, _QUOTA_WORDS)
        if status in (402, 408, 409, 413, 429) or status >= 500 or quota:
            return _unavailable(f"{self.provider} is unavailable right now (HTTP {status}: {code or exc.__class__.__name__}).", exc)
        if isinstance(exc, (o.AuthenticationError, o.PermissionDeniedError)):
            return ProviderConfigError(f"The {self.provider} API key was rejected.")
        return ProviderConfigError(f"{self.provider} rejected the request (HTTP {status}): {exc}")

    async def generate_json(
        self,
        *,
        system: str,
        user: str,
        schema: dict[str, Any],
        schema_name: str,
        max_tokens: int = DEFAULT_MAX_TOKENS,
        temperature: float | None = None,
        effort: str | None = None,
    ) -> LLMResponse:
        o = self._openai
        mode = self._schema_mode
        system_text = system if mode == "json_schema" else system + _schema_instruction(schema)
        params: dict[str, Any] = {
            "model": self.model,
            "messages": [{"role": "system", "content": system_text}, {"role": "user", "content": user}],
            "max_completion_tokens": max_tokens,
        }
        if mode == "json_schema":
            params["response_format"] = {
                "type": "json_schema",
                "json_schema": {"name": schema_name, "schema": schema, "strict": True},
            }
        else:
            params["response_format"] = {"type": "json_object"}
        applied_effort = self._effort(effort)
        if applied_effort:
            params["reasoning_effort"] = applied_effort
        applied_temperature = temperature if (temperature is not None and self.supports_temperature) else None
        if applied_temperature is not None:
            params["temperature"] = applied_temperature
        reasoning_format = self._reasoning_format
        if reasoning_format:
            params["extra_body"] = {"reasoning_format": reasoning_format}  # a Groq parameter

        started = time.perf_counter()
        try:
            response = await self._client.chat.completions.create(**params)
        except o.BadRequestError as exc:
            if reasoning_format and self._rejects_reasoning_format(exc):
                log.warning("%s/%s does not accept reasoning_format; sending without it", self.provider, self.model)
                self._reasoning_format = None  # an unsupported parameter: remembered for this client
                return await self.generate_json(
                    system=system, user=user, schema=schema, schema_name=schema_name,
                    max_tokens=max_tokens, temperature=temperature, effort=effort,
                )
            if mode == "json_schema" and self._rejects_json_schema(exc):
                log.warning("%s/%s does not support json_schema; using json_object mode", self.provider, self.model)
                self._schema_mode = "json_object"  # a capability of the model: remembered for this client
                return await self.generate_json(
                    system=system, user=user, schema=schema, schema_name=schema_name,
                    max_tokens=max_tokens, temperature=temperature, effort=effort,
                )
            raise self._status_error(exc) from exc
        except o.APIStatusError as exc:
            raise self._status_error(exc) from exc
        except (o.APITimeoutError, o.APIConnectionError) as exc:
            raise ProviderUnavailable(f"{self.provider} could not be reached: {exc.__class__.__name__}") from exc
        latency = int((time.perf_counter() - started) * 1000)

        choice = response.choices[0]
        if getattr(choice.message, "refusal", None):
            raise ProviderOutputError("The model declined to answer.")
        if choice.finish_reason == "length":
            raise ProviderOutputError("The model's answer was cut off (length).")
        text = choice.message.content or ""
        data = parse_json_object(text)
        usage = response.usage
        return LLMResponse(
            data=data,
            raw_text=text,
            provider=self.provider,
            model=response.model or self.model,
            latency_ms=latency,
            input_tokens=getattr(usage, "prompt_tokens", None),
            output_tokens=getattr(usage, "completion_tokens", None),
            request_id=getattr(response, "_request_id", None),
            applied={
                "temperature": applied_temperature, "effort": applied_effort, "schema_mode": mode, "max_tokens": max_tokens,
                "reasoning_format": reasoning_format,
            },
        )


# =============================================================================
# Google Gemini - official `google-genai` SDK
# =============================================================================
def _gemini_retry_delay(details: Any) -> float | None:
    """Gemini puts the wait into the error body: {"error": {"details": [{"@type":
    "...RetryInfo", "retryDelay": "41s"}]}}."""
    error = details.get("error", details) if isinstance(details, dict) else {}
    for item in error.get("details", []) if isinstance(error, dict) else []:
        if isinstance(item, dict) and str(item.get("@type", "")).endswith("RetryInfo"):
            return duration_seconds(item.get("retryDelay"))
    return None


class GeminiClient:
    provider = "gemini"
    supports_temperature = True

    def __init__(self, model: str, api_key: str, timeout: float, *, interactive: bool = False) -> None:
        from google import genai
        from google.genai import errors, types

        self._types = types
        self._errors = errors
        self._transport_errors = _transport_errors()
        self.model = model
        self.family = model_family(self.provider, model)
        options: dict[str, Any] = {"timeout": int(timeout * 1000)}
        if interactive:
            # One quick SDK retry for a transient 5xx/429 inside the interactive budget;
            # background calls are retried by the job queue instead.
            options["retry_options"] = types.HttpRetryOptions(attempts=1 + INTERACTIVE_SDK_RETRIES)
        self._client = genai.Client(api_key=api_key, http_options=types.HttpOptions(**options))

    def _api_error(self, exc: Any) -> ProviderError:
        code = int(getattr(exc, "code", 0) or 0)
        status = str(getattr(exc, "status", "") or "").upper()
        message = str(getattr(exc, "message", None) or exc).lower()
        if code == 404 or status == "NOT_FOUND":
            return ProviderModelNotFound(f"Gemini does not know the model '{self.model}' (it may be retired).")
        if code in (402, 408, 413, 429) or code >= 500 or status in ("RESOURCE_EXHAUSTED", "UNAVAILABLE", "DEADLINE_EXCEEDED"):
            retry_after = _gemini_retry_delay(getattr(exc, "details", None))
            return _unavailable(f"Gemini is unavailable right now (HTTP {code} {status}).", exc, retry_after)
        if code in (401, 403) or status in ("UNAUTHENTICATED", "PERMISSION_DENIED"):
            return ProviderConfigError("The Gemini API key was rejected. Check GEMINI_API_KEY.")
        if _mentions(message, _CONTEXT_WORDS) or ("token" in message and "exceed" in message):
            return ProviderOutputError("The request was longer than the model's context window.")
        return ProviderConfigError(f"Gemini rejected the request (HTTP {code}): {exc}")

    async def generate_json(
        self,
        *,
        system: str,
        user: str,
        schema: dict[str, Any],
        schema_name: str,
        max_tokens: int = DEFAULT_MAX_TOKENS,
        temperature: float | None = None,
        effort: str | None = None,
    ) -> LLMResponse:
        types = self._types
        config_args: dict[str, Any] = {
            "system_instruction": system,
            "response_mime_type": "application/json",
            "response_json_schema": schema,
            "max_output_tokens": max_tokens,
        }
        if temperature is not None:
            config_args["temperature"] = temperature
        if effort:
            level = {"minimal": "MINIMAL", "low": "LOW", "medium": "MEDIUM", "high": "HIGH", "xhigh": "XHIGH"}.get(effort)
            if level:
                config_args["thinking_config"] = types.ThinkingConfig(thinking_level=level)
        started = time.perf_counter()
        try:
            response = await self._client.aio.models.generate_content(
                model=self.model, contents=user, config=types.GenerateContentConfig(**config_args)
            )
        except self._errors.APIError as exc:
            raise self._api_error(exc) from exc
        except self._errors.UnknownApiResponseError as exc:
            raise ProviderOutputError("Gemini returned a response that could not be read.") from exc
        except self._transport_errors as exc:
            raise ProviderUnavailable(f"Gemini could not be reached: {exc.__class__.__name__}") from exc
        latency = int((time.perf_counter() - started) * 1000)

        text = response.text or ""
        if not text:
            raise ProviderOutputError("Gemini returned an empty answer (possibly blocked).")
        data = parse_json_object(text)
        usage = response.usage_metadata
        return LLMResponse(
            data=data,
            raw_text=text,
            provider=self.provider,
            model=getattr(response, "model_version", None) or self.model,
            latency_ms=latency,
            input_tokens=getattr(usage, "prompt_token_count", None) if usage else None,
            output_tokens=getattr(usage, "candidates_token_count", None) if usage else None,
            applied={"temperature": temperature, "effort": effort, "max_tokens": max_tokens},
        )


# =============================================================================
# Fallback wrapper: switches to the fallback model if the primary model disappears
# =============================================================================
class FallbackClient:
    """Wraps a primary and a fallback client. Only when the primary model is unknown or
    retired (ProviderModelNotFound: HTTP 404, model_not_found, "decommissioned") do this
    and every later call go to the fallback (set AI_*_FALLBACK_MODEL). Any other error -
    "maximum context length", "Request too large for model", a bad key - is passed on,
    because another model would not fix it. The response names the model that actually
    answered, so runs and coach sessions record it (NFR13)."""

    def __init__(self, primary: LLMClient, fallback: LLMClient) -> None:
        self.primary = primary
        self.fallback = fallback
        self._use_fallback = False

    @property
    def active(self) -> LLMClient:
        return self.fallback if self._use_fallback else self.primary

    @property
    def provider(self) -> str:
        return self.active.provider

    @property
    def model(self) -> str:
        return self.active.model

    @property
    def family(self) -> str:
        return self.active.family

    @property
    def supports_temperature(self) -> bool:
        return self.active.supports_temperature

    async def generate_json(self, **kwargs: Any) -> LLMResponse:
        if self._use_fallback:
            return self._mark(await self.fallback.generate_json(**kwargs))
        try:
            return await self.primary.generate_json(**kwargs)
        except ProviderModelNotFound as exc:
            log.warning("primary model %s unavailable (%s); switching to fallback %s", self.primary.model, exc, self.fallback.model)
            self._use_fallback = True
            return self._mark(await self.fallback.generate_json(**kwargs))

    @staticmethod
    def _mark(response: LLMResponse) -> LLMResponse:
        response.applied = {**response.applied, "fallback_used": True}
        return response


# =============================================================================
# Pacing and deadlines: the client get_client() hands out
# =============================================================================
class PacedClient:
    """Paces every call with the role's limiter (app.ai.pacing) and, for an interactive
    client, enforces ONE overall deadline of settings.ai_interactive_timeout_s.

    Token estimate for pacing: approx_tokens(system + user + schema) + max_tokens. When the
    role has a tokens-per-minute budget and the request would not fit into it, max_tokens
    is lowered to what fits (never below MIN_ANSWER_TOKENS): the provider would refuse the
    whole request otherwise (Groq answers HTTP 413). The value actually sent is in
    response.applied["max_tokens"] (NFR13)."""

    def __init__(self, inner: LLMClient, limiter: RateLimiter, *, interactive: bool) -> None:
        self.inner = inner
        self.limiter = limiter
        self.interactive = interactive

    @property
    def provider(self) -> str:
        return self.inner.provider

    @property
    def model(self) -> str:
        return self.inner.model

    @property
    def family(self) -> str:
        return self.inner.family

    @property
    def supports_temperature(self) -> bool:
        return self.inner.supports_temperature

    def _fit(self, prompt_tokens: int, max_tokens: int) -> int:
        if not self.limiter.tpm:
            return max_tokens
        room = int(self.limiter.tpm * 0.95) - prompt_tokens  # 5% margin: the estimate is approximate
        return max_tokens if room >= max_tokens else max(MIN_ANSWER_TOKENS, room)

    async def generate_json(
        self,
        *,
        system: str,
        user: str,
        schema: dict[str, Any],
        schema_name: str,
        max_tokens: int = DEFAULT_MAX_TOKENS,
        temperature: float | None = None,
        effort: str | None = None,
    ) -> LLMResponse:
        prompt_tokens = approx_tokens(system) + approx_tokens(user) + approx_tokens(json.dumps(schema))
        max_tokens = self._fit(prompt_tokens, max_tokens)
        call = {
            "system": system, "user": user, "schema": schema, "schema_name": schema_name,
            "max_tokens": max_tokens, "temperature": temperature, "effort": effort,
        }
        if not self.interactive:
            await self.limiter.acquire(prompt_tokens + max_tokens)
            return await self.inner.generate_json(**call)
        budget = settings.ai_interactive_timeout_s
        started = time.monotonic()
        await self.limiter.acquire(prompt_tokens + max_tokens, max_wait=min(INTERACTIVE_MAX_PACING_WAIT_S, budget / 3))
        remaining = budget - (time.monotonic() - started)
        try:
            return await asyncio.wait_for(self.inner.generate_json(**call), timeout=max(1.0, remaining))
        except TimeoutError as exc:
            raise ProviderUnavailable(f"The AI provider did not answer within {budget:.0f} seconds.") from exc


# =============================================================================
# Factory
# =============================================================================
def _build(provider: str, model: str, *, interactive: bool) -> LLMClient:
    timeout = settings.ai_interactive_timeout_s if interactive else settings.ai_request_timeout_s
    retries = INTERACTIVE_SDK_RETRIES if interactive else BACKGROUND_SDK_RETRIES
    if provider == "anthropic":
        return AnthropicClient(model, settings.anthropic_api_key or "", timeout, retries)
    if provider == "openai":
        return OpenAIClient("openai", model, settings.openai_api_key or "", settings.openai_base_url, timeout, retries)
    if provider == "groq":
        return OpenAIClient("groq", model, settings.groq_api_key or "", settings.groq_base_url, timeout, retries)
    if provider == "gemini":
        return GeminiClient(model, settings.gemini_api_key or "", timeout, interactive=interactive)
    raise ProviderConfigError(f"Unknown provider '{provider}'.")


_clients: dict[tuple[str, str, str, str | None, bool], LLMClient] = {}


def get_client(spec: ModelSpec, *, interactive: bool = False) -> LLMClient | None:
    """Client for a role, or None when the role runs offline. Cached per spec.

    interactive=False  background calls (the Judge): settings.ai_request_timeout_s, 2 SDK retries
    interactive=True   a person is waiting (Coach, rubric re-parse, admin Test connection):
                       the whole call finishes within settings.ai_interactive_timeout_s
                       (below a CDN's 60-second limit), at most 1 SDK retry
    Both are paced per role (requests and tokens per minute, app.ai.pacing)."""
    if spec.is_offline:
        return None
    key = (spec.role, spec.provider, spec.model, spec.fallback_model, interactive)
    client = _clients.get(key)
    if client is None:
        primary = _build(spec.provider, spec.model, interactive=interactive)
        inner: LLMClient = (
            FallbackClient(primary, _build(spec.provider, spec.fallback_model, interactive=interactive))
            if spec.fallback_model
            else primary
        )
        client = PacedClient(inner, limiter_for(spec), interactive=interactive)
        _clients[key] = client
    elif isinstance(client, PacedClient):
        client.limiter = limiter_for(spec)  # pacing settings may have changed since
    return client


def reset_clients() -> None:
    _clients.clear()
    reset_limiters()


__all__ = [
    "AnthropicClient",
    "FallbackClient",
    "GeminiClient",
    "OpenAIClient",
    "PacedClient",
    "ProviderError",
    "duration_seconds",
    "get_client",
    "parse_json_object",
    "reset_clients",
    "retry_after_from_headers",
]
