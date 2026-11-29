"""Concrete language-model clients, each built on the provider's OFFICIAL SDK.

    AnthropicClient   anthropic   (Claude)               structured output via output_config.format
    OpenAIClient      openai      (OpenAI and Groq)      response_format json_schema (strict)
    GeminiClient      google-genai (Gemini)              response_json_schema

All three return an LLMResponse holding a parsed JSON object and normalise errors into
ProviderUnavailable (retry later), ProviderConfigError (fix the setup) or
ProviderOutputError (try again with a stricter instruction).

Sampling temperature
--------------------
The current Anthropic API (version 2026-10-21) rejects `temperature` on every Claude
model, and OpenAI's GPT-5-family reasoning models only accept the default. Each client
therefore declares `supports_temperature`; when a caller asks for a temperature the
client cannot honour, the request is sent WITHOUT it and `applied["temperature"]` is
None. Judge runs record this (NFR13) so the consistency study reports what really ran.
"""

from __future__ import annotations

import json
import logging
import re
import time
from typing import Any

from app.ai.base import (
    LLMClient,
    LLMResponse,
    ModelSpec,
    ProviderConfigError,
    ProviderError,
    ProviderOutputError,
    ProviderUnavailable,
    model_family,
)
from app.config import settings

log = logging.getLogger("pitchfund.ai")

_JSON_OBJECT_RE = re.compile(r"\{.*\}", re.DOTALL)


def parse_json_object(text: str) -> dict[str, Any]:
    """Parse a JSON object, tolerating code fences or stray prose around it."""
    cleaned = text.strip()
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
# Anthropic (Claude) - official `anthropic` SDK
# =============================================================================
class AnthropicClient:
    provider = "anthropic"
    supports_temperature = False  # sampling parameters are rejected by the current API

    def __init__(self, model: str, api_key: str, timeout: float) -> None:
        import anthropic

        self._anthropic = anthropic
        self.model = model
        self.family = model_family(self.provider, model)
        self._client = anthropic.AsyncAnthropic(api_key=api_key, timeout=timeout, max_retries=2)
        self._structured_ok = True  # flips to False if the model rejects output_config.format

    async def generate_json(
        self,
        *,
        system: str,
        user: str,
        schema: dict[str, Any],
        schema_name: str,
        max_tokens: int = 16000,
        temperature: float | None = None,
        effort: str | None = None,
    ) -> LLMResponse:
        a = self._anthropic
        output_config: dict[str, Any] = {}
        if effort:
            output_config["effort"] = effort
        system_text = system if self._structured_ok else system + _schema_instruction(schema)
        if self._structured_ok:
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
            message = str(exc)
            if self._structured_ok and ("output_config" in message or "format" in message or "schema" in message):
                log.warning("model %s rejected structured output; falling back to prompt-only JSON", self.model)
                self._structured_ok = False
                return await self.generate_json(
                    system=system, user=user, schema=schema, schema_name=schema_name,
                    max_tokens=max_tokens, temperature=temperature, effort=effort,
                )
            raise ProviderConfigError(f"Anthropic rejected the request: {message}") from exc
        except (a.AuthenticationError, a.PermissionDeniedError) as exc:
            raise ProviderConfigError("The Anthropic API key was rejected. Check ANTHROPIC_API_KEY.") from exc
        except a.NotFoundError as exc:
            raise ProviderConfigError(f"Anthropic does not know the model '{self.model}'.") from exc
        except (a.RateLimitError, a.APITimeoutError, a.APIConnectionError, a.InternalServerError) as exc:
            raise ProviderUnavailable(f"Anthropic is unavailable right now: {exc.__class__.__name__}") from exc
        except a.APIStatusError as exc:
            if exc.status_code >= 500 or exc.status_code in (408, 409, 429):
                raise ProviderUnavailable(f"Anthropic error {exc.status_code}") from exc
            raise ProviderConfigError(f"Anthropic error {exc.status_code}: {exc}") from exc
        latency = int((time.perf_counter() - started) * 1000)

        if response.stop_reason == "refusal":
            raise ProviderOutputError("The model declined to answer.")
        if response.stop_reason == "max_tokens":
            raise ProviderOutputError("The model's answer was cut off (max_tokens).")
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
            applied={"temperature": None, "effort": effort, "structured_output": self._structured_ok},
        )


# =============================================================================
# OpenAI and Groq - official `openai` SDK (Groq serves an OpenAI-compatible API)
# =============================================================================
_REASONING_PREFIXES = ("gpt-5", "gpt-6", "o1", "o3", "o4", "gpt-oss")


class OpenAIClient:
    def __init__(self, provider: str, model: str, api_key: str, base_url: str | None, timeout: float) -> None:
        import openai

        self._openai = openai
        self.provider = provider
        self.model = model
        self.family = model_family(provider, model)
        bare = model.lower().split("/")[-1]
        self._reasoning = bare.startswith(_REASONING_PREFIXES)
        # OpenAI's reasoning models accept only the default temperature; Groq's open models accept it.
        self.supports_temperature = provider == "groq" or not self._reasoning
        self._client = openai.AsyncOpenAI(api_key=api_key, base_url=base_url, timeout=timeout, max_retries=2)
        self._schema_mode = "json_schema"  # -> "json_object" if the endpoint rejects schemas

    def _effort(self, effort: str | None) -> str | None:
        if not effort or not self._reasoning:
            return None
        if self.provider == "groq" and effort not in ("low", "medium", "high"):
            return "low" if effort in ("minimal", "none") else "high"
        return effort

    async def generate_json(
        self,
        *,
        system: str,
        user: str,
        schema: dict[str, Any],
        schema_name: str,
        max_tokens: int = 16000,
        temperature: float | None = None,
        effort: str | None = None,
    ) -> LLMResponse:
        o = self._openai
        system_text = system if self._schema_mode == "json_schema" else system + _schema_instruction(schema)
        params: dict[str, Any] = {
            "model": self.model,
            "messages": [{"role": "system", "content": system_text}, {"role": "user", "content": user}],
            "max_completion_tokens": max_tokens,
        }
        if self._schema_mode == "json_schema":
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

        started = time.perf_counter()
        try:
            response = await self._client.chat.completions.create(**params)
        except o.BadRequestError as exc:
            message = str(exc).lower()
            if self._schema_mode == "json_schema" and ("response_format" in message or "json_schema" in message or "schema" in message):
                log.warning("%s/%s rejected json_schema; retrying with json_object", self.provider, self.model)
                self._schema_mode = "json_object"
                return await self.generate_json(
                    system=system, user=user, schema=schema, schema_name=schema_name,
                    max_tokens=max_tokens, temperature=temperature, effort=effort,
                )
            raise ProviderConfigError(f"{self.provider} rejected the request: {exc}") from exc
        except (o.AuthenticationError, o.PermissionDeniedError) as exc:
            raise ProviderConfigError(f"The {self.provider} API key was rejected.") from exc
        except o.NotFoundError as exc:
            raise ProviderConfigError(f"{self.provider} does not know the model '{self.model}'.") from exc
        except (o.RateLimitError, o.APITimeoutError, o.APIConnectionError, o.InternalServerError) as exc:
            raise ProviderUnavailable(f"{self.provider} is unavailable right now: {exc.__class__.__name__}") from exc
        except o.APIStatusError as exc:
            if exc.status_code >= 500 or exc.status_code in (408, 409, 429):
                raise ProviderUnavailable(f"{self.provider} error {exc.status_code}") from exc
            raise ProviderConfigError(f"{self.provider} error {exc.status_code}: {exc}") from exc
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
            applied={"temperature": applied_temperature, "effort": applied_effort, "schema_mode": self._schema_mode},
        )


# =============================================================================
# Google Gemini - official `google-genai` SDK
# =============================================================================
class GeminiClient:
    provider = "gemini"
    supports_temperature = True

    def __init__(self, model: str, api_key: str, timeout: float) -> None:
        from google import genai
        from google.genai import errors, types

        self._types = types
        self._errors = errors
        self.model = model
        self.family = model_family(self.provider, model)
        self._client = genai.Client(api_key=api_key, http_options=types.HttpOptions(timeout=int(timeout * 1000)))

    async def generate_json(
        self,
        *,
        system: str,
        user: str,
        schema: dict[str, Any],
        schema_name: str,
        max_tokens: int = 16000,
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
            code = getattr(exc, "code", 0) or 0
            if code in (408, 429) or code >= 500:
                raise ProviderUnavailable(f"Gemini is unavailable right now (HTTP {code}).") from exc
            if code in (401, 403):
                raise ProviderConfigError("The Gemini API key was rejected. Check GEMINI_API_KEY.") from exc
            if code == 404:
                raise ProviderConfigError(f"Gemini does not know the model '{self.model}'.") from exc
            raise ProviderConfigError(f"Gemini rejected the request (HTTP {code}): {exc}") from exc
        except (TimeoutError, ConnectionError, OSError) as exc:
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
            applied={"temperature": temperature, "effort": effort},
        )


# =============================================================================
# Fallback wrapper: switches to the fallback model if the primary model disappears
# =============================================================================
class FallbackClient:
    """Wraps a primary and a fallback client. If the primary model is unknown or retired
    (ProviderConfigError mentioning the model), every later call goes to the fallback.
    This keeps a role alive when a provider retires a model (set AI_*_FALLBACK_MODEL)."""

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
            return await self.fallback.generate_json(**kwargs)
        try:
            return await self.primary.generate_json(**kwargs)
        except ProviderConfigError as exc:
            text = str(exc).lower()
            if "model" in text or "deprecat" in text or "not found" in text or "does not know" in text:
                log.warning("primary model %s unavailable (%s); switching to fallback %s", self.primary.model, exc, self.fallback.model)
                self._use_fallback = True
                return await self.fallback.generate_json(**kwargs)
            raise


# =============================================================================
# Factory
# =============================================================================
def _build(provider: str, model: str) -> LLMClient:
    timeout = settings.ai_request_timeout_s
    if provider == "anthropic":
        return AnthropicClient(model, settings.anthropic_api_key or "", timeout)
    if provider == "openai":
        return OpenAIClient("openai", model, settings.openai_api_key or "", settings.openai_base_url, timeout)
    if provider == "groq":
        return OpenAIClient("groq", model, settings.groq_api_key or "", settings.groq_base_url, timeout)
    if provider == "gemini":
        return GeminiClient(model, settings.gemini_api_key or "", timeout)
    raise ProviderConfigError(f"Unknown provider '{provider}'.")


_clients: dict[tuple[str, str, str | None], LLMClient] = {}


def get_client(spec: ModelSpec) -> LLMClient | None:
    """Client for a role, or None when the role runs offline. Clients are cached per spec."""
    if spec.is_offline:
        return None
    key = (spec.provider, spec.model, spec.fallback_model)
    client = _clients.get(key)
    if client is None:
        primary = _build(spec.provider, spec.model)
        client = FallbackClient(primary, _build(spec.provider, spec.fallback_model)) if spec.fallback_model else primary
        _clients[key] = client
    return client


def reset_clients() -> None:
    _clients.clear()


__all__ = [
    "AnthropicClient",
    "FallbackClient",
    "GeminiClient",
    "OpenAIClient",
    "ProviderError",
    "get_client",
    "parse_json_object",
    "reset_clients",
]
