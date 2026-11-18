"""Language-model configuration shared by the Pitch Coach and the AI Judge.

The IR requires the Coach and the Judge to use DIFFERENT models from DIFFERENT families,
with different prompts and no shared conversation state (NFR3, IR 2.4.7 and Figure 60).
This module decides which model plays each role and checks that rule.

Presets (AI_PRESET):
    paid     Coach = OpenAI GPT-5 Nano (falls back to gpt-6-luna)  | Judge = Claude Haiku 5.5
    free     Coach = Gemini Flash (free tier)                       | Judge = gpt-oss-120b on Groq (free tier)
    offline  built-in deterministic Coach and Judge, no network, no key
    auto     (default) picks per role from the API keys that are present:
               Coach: OPENAI_API_KEY -> GEMINI_API_KEY -> offline
               Judge: ANTHROPIC_API_KEY -> GROQ_API_KEY -> offline
    custom   exactly the AI_COACH_* / AI_JUDGE_* variables
Any AI_COACH_* / AI_JUDGE_* variable that is set overrides the preset value.
"""

from __future__ import annotations

from dataclasses import dataclass, field, replace
from typing import Any, Protocol

from app.config import Settings, settings

PROVIDERS = ("offline", "openai", "anthropic", "gemini", "groq")


# --------------------------------------------------------------------------- errors
class ProviderError(Exception):
    """Base class. `retryable` tells the job queue whether waiting can fix it."""

    retryable = False


class ProviderUnavailable(ProviderError):
    """Rate limit, overload, timeout, network or 5xx. NFR14: queue and retry later."""

    retryable = True


class ProviderConfigError(ProviderError):
    """Bad or missing API key, unknown model, invalid request. Waiting will not fix it."""

    retryable = False


class ProviderOutputError(ProviderError):
    """The model answered, but not with valid JSON for the schema (or it refused / was
    truncated). The caller may try again with a stricter instruction."""

    retryable = False


# --------------------------------------------------------------------------- results
@dataclass
class LLMResponse:
    data: dict[str, Any]
    raw_text: str
    provider: str
    model: str
    latency_ms: int
    input_tokens: int | None = None
    output_tokens: int | None = None
    request_id: str | None = None
    applied: dict[str, Any] = field(default_factory=dict)  # parameters actually sent


class LLMClient(Protocol):
    provider: str
    model: str
    family: str
    supports_temperature: bool

    async def generate_json(
        self,
        *,
        system: str,
        user: str,
        schema: dict[str, Any],
        schema_name: str,
        max_tokens: int = 8000,
        temperature: float | None = None,
        effort: str | None = None,
    ) -> LLMResponse:
        """Return one JSON object that should satisfy `schema`. Callers must still
        validate it (e.g. with Pydantic): providers differ in how strictly they enforce it."""
        ...


# --------------------------------------------------------------------------- families
def model_family(provider: str, model: str | None) -> str:
    """Model family (the organisation that trained it), used for the NFR3 check.
    gpt-oss on Groq is an OpenAI model even though Groq serves it."""
    if provider == "offline" or not model:
        return "offline"
    m = model.lower().split("/")[-1]
    if m.startswith("claude"):
        return "anthropic"
    if m.startswith(("gpt", "o1", "o3", "o4", "chatgpt")):
        return "openai"
    if m.startswith(("gemini", "gemma")):
        return "google"
    if m.startswith(("llama", "muse")) or "llama" in m:
        return "meta"
    if m.startswith("qwen"):
        return "alibaba"
    if m.startswith(("mistral", "mixtral", "magistral", "codestral")):
        return "mistral"
    if m.startswith("kimi"):
        return "moonshot"
    if m.startswith("deepseek"):
        return "deepseek"
    if m.startswith("minimax"):
        return "minimax"
    if m.startswith("grok"):
        return "xai"
    return {"anthropic": "anthropic", "openai": "openai", "gemini": "google"}.get(provider, f"unknown:{m}")


# --------------------------------------------------------------------------- specs
@dataclass(frozen=True)
class ModelSpec:
    role: str  # "coach" | "judge"
    provider: str
    model: str
    fallback_model: str | None = None
    effort: str | None = None
    concurrency: int = 2
    has_key: bool = True

    @property
    def family(self) -> str:
        return model_family(self.provider, self.model)

    @property
    def is_offline(self) -> bool:
        return self.provider == "offline"

    @property
    def label(self) -> str:
        return "Offline (built-in)" if self.is_offline else f"{self.provider} / {self.model}"


OFFLINE_COACH = ModelSpec("coach", "offline", "pitchfund-offline-coach-v1", concurrency=4)
OFFLINE_JUDGE = ModelSpec("judge", "offline", "pitchfund-offline-judge-v1", concurrency=4)

PAID_COACH = ModelSpec("coach", "openai", "gpt-5-nano", fallback_model="gpt-6-luna", effort="low", concurrency=4)
PAID_JUDGE = ModelSpec("judge", "anthropic", "claude-haiku-5-5", effort="medium", concurrency=4)
FREE_COACH = ModelSpec("coach", "gemini", "gemini-3.8-flash", fallback_model="gemini-3.5-flash-lite", effort="low", concurrency=2)
FREE_JUDGE = ModelSpec("judge", "groq", "openai/gpt-oss-120b", effort="medium", concurrency=2)


@dataclass(frozen=True)
class AIConfig:
    preset: str
    coach: ModelSpec
    judge: ModelSpec
    warnings: tuple[str, ...] = ()
    errors: tuple[str, ...] = ()

    @property
    def same_family(self) -> bool:
        return (
            not self.coach.is_offline
            and not self.judge.is_offline
            and self.coach.family == self.judge.family
        )

    @property
    def judge_blocked(self) -> str | None:
        """Reason the Judge must not run, or None."""
        if self.errors:
            return self.errors[0]
        return None

    def as_dict(self) -> dict[str, Any]:
        def spec(s: ModelSpec) -> dict[str, Any]:
            return {
                "provider": s.provider,
                "model": s.model,
                "fallback_model": s.fallback_model,
                "family": s.family,
                "effort": s.effort,
                "concurrency": s.concurrency,
                "has_key": s.has_key,
                "label": s.label,
            }

        return {
            "preset": self.preset,
            "coach": spec(self.coach),
            "judge": spec(self.judge),
            "same_family": self.same_family,
            "warnings": list(self.warnings),
            "errors": list(self.errors),
        }


def _key_for(provider: str, cfg: Settings) -> str | None:
    return {
        "openai": cfg.openai_api_key,
        "anthropic": cfg.anthropic_api_key,
        "gemini": cfg.gemini_api_key,
        "groq": cfg.groq_api_key,
    }.get(provider)


def _apply_overrides(spec: ModelSpec, cfg: Settings, role: str) -> ModelSpec:
    provider = getattr(cfg, f"ai_{role}_provider")
    model = getattr(cfg, f"ai_{role}_model")
    fallback = getattr(cfg, f"ai_{role}_fallback_model")
    effort = getattr(cfg, f"ai_{role}_effort")
    concurrency = getattr(cfg, "ai_judge_concurrency") if role == "judge" else None
    if provider:
        provider = provider.strip().lower()
        if provider != spec.provider:
            # A different provider invalidates the preset's model choice unless one is given.
            defaults = {
                ("coach", "openai"): PAID_COACH,
                ("coach", "gemini"): FREE_COACH,
                ("judge", "anthropic"): PAID_JUDGE,
                ("judge", "groq"): FREE_JUDGE,
                ("coach", "offline"): OFFLINE_COACH,
                ("judge", "offline"): OFFLINE_JUDGE,
            }
            base = defaults.get((role, provider))
            spec = replace(base, role=role) if base else ModelSpec(role, provider, model or "", effort=effort)
    if model:
        spec = replace(spec, model=model, fallback_model=fallback)
    elif fallback:
        spec = replace(spec, fallback_model=fallback)
    if effort:
        spec = replace(spec, effort=effort)
    if concurrency:
        spec = replace(spec, concurrency=max(1, int(concurrency)))
    return spec


def resolve_ai_config(cfg: Settings | None = None) -> AIConfig:
    cfg = cfg or settings
    preset = cfg.ai_preset
    warnings: list[str] = []
    errors: list[str] = []

    if preset == "paid":
        coach, judge = PAID_COACH, PAID_JUDGE
    elif preset == "free":
        coach, judge = FREE_COACH, FREE_JUDGE
    elif preset == "offline":
        coach, judge = OFFLINE_COACH, OFFLINE_JUDGE
    elif preset == "custom":
        coach, judge = OFFLINE_COACH, OFFLINE_JUDGE
    else:  # auto
        coach = PAID_COACH if cfg.openai_api_key else FREE_COACH if cfg.gemini_api_key else OFFLINE_COACH
        judge = PAID_JUDGE if cfg.anthropic_api_key else FREE_JUDGE if cfg.groq_api_key else OFFLINE_JUDGE

    coach = _apply_overrides(coach, cfg, "coach")
    judge = _apply_overrides(judge, cfg, "judge")

    for spec in (coach, judge):
        if spec.provider not in PROVIDERS:
            errors.append(f"Unknown AI provider '{spec.provider}' for the {spec.role}.")
            continue
        if not spec.is_offline and not _key_for(spec.provider, cfg):
            # Missing key: fall back to the offline component rather than failing at runtime.
            env = {"openai": "OPENAI_API_KEY", "anthropic": "ANTHROPIC_API_KEY", "gemini": "GEMINI_API_KEY", "groq": "GROQ_API_KEY"}[spec.provider]
            warnings.append(f"The {spec.role} is set to {spec.provider} but {env} is empty, so the offline {spec.role} is used.")
            if spec.role == "coach":
                coach = replace(OFFLINE_COACH)
            else:
                judge = replace(OFFLINE_JUDGE)

    config = AIConfig(preset=preset, coach=coach, judge=judge, warnings=tuple(warnings), errors=tuple(errors))
    if config.same_family and not cfg.ai_allow_same_family:
        errors.append(
            f"NFR3: the Coach ({coach.label}) and the Judge ({judge.label}) are both from the "
            f"'{coach.family}' model family. Use models from different families, or set "
            "AI_ALLOW_SAME_FAMILY=true for testing only."
        )
    if coach.provider == "gemini" and not coach.is_offline:
        warnings.append(
            "Gemini free tier: Google may use prompts to improve its products. Use synthetic or "
            "consented data, or a paid Gemini key, for real student work (NFR11, PDPA)."
        )
    if coach.model == "gpt-5-nano":
        warnings.append(
            "OpenAI lists gpt-5-nano as deprecated (shutdown 11 Dec 2026). The Coach will switch "
            "to its fallback model gpt-6-luna automatically if the model is no longer available."
        )
    return AIConfig(preset=preset, coach=coach, judge=judge, warnings=tuple(warnings), errors=tuple(errors))


_cached: AIConfig | None = None


def get_ai_config(refresh: bool = False) -> AIConfig:
    global _cached
    if _cached is None or refresh:
        _cached = resolve_ai_config()
    return _cached
