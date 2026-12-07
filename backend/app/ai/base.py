"""Language-model configuration shared by the Pitch Coach and the AI Judge.

The IR requires the Coach and the Judge to use DIFFERENT models from DIFFERENT families,
with different prompts and no shared conversation state (NFR3, IR 2.4.7 and Figure 60).
This module decides which model plays each role and checks that rule.

Presets (AI_PRESET):
    paid     Coach = OpenAI gpt-6-luna                              | Judge = Claude Haiku 5.5
    free     Coach = Gemini 3.8 Flash (free tier)                   | Judge = gpt-oss-120b on Groq (free tier)
    offline  built-in deterministic Coach and Judge, no network, no key
    auto     (default) picks per role from the API keys that are present:
               Coach: OPENAI_API_KEY -> GEMINI_API_KEY -> GROQ_API_KEY (Qwen 3.8 27B) -> offline
               Judge: ANTHROPIC_API_KEY -> GROQ_API_KEY -> offline
             With ONE free Groq key both roles run on Groq with models from different
             families (Alibaba's Qwen coaches, OpenAI's gpt-oss judges: NFR3), and no student
             text goes to a free tier that may train on it.
    bedrock  both roles on Amazon Bedrock, paid through the AWS account:
               Coach = Amazon Nova 2 Lite  (global.amazon.nova-2-lite-v1:0,
                       fallback apac.amazon.nova-lite-v1:0)
               Judge = Claude Haiku 5.5    (global.anthropic.claude-haiku-5-5,
                       fallback global.anthropic.claude-haiku-4-5-20251001-v1:0)
             Amazon coaches, Anthropic judges: different families (NFR3).
    custom   exactly the AI_COACH_* / AI_JUDGE_* variables
Any AI_COACH_* / AI_JUDGE_* variable that is set overrides the preset value;
AI_COACH_PROVIDER=bedrock / AI_JUDGE_PROVIDER=bedrock put a single role on Bedrock.

Amazon Bedrock needs NO API key: boto3 finds credentials itself (the EC2 instance role in
production, the developer's `aws login` session on a laptop). The role needs
bedrock:InvokeModel (the Converse API uses it) on the inference profiles and on the
foundation models behind them, and each model must be enabled once in the Bedrock console
(Anthropic models ask for a short use-case form). Region: BEDROCK_REGION, else S3_REGION, else AWS_REGION / AWS_DEFAULT_REGION, else
ap-southeast-1 (Singapore); the "global." and "apac." model ids are cross-region inference
profiles, so the region only decides where the request enters AWS. `auto` never chooses
Bedrock by itself, because it is billed to the AWS account.

Pacing (app.ai.pacing): every spec carries the requests and tokens per minute its provider
allows (0 = unlimited). Free tiers publish theirs; AI_{ROLE}_RPM / AI_{ROLE}_TPM override them.
"""

from __future__ import annotations

from dataclasses import dataclass, field, replace
from typing import Any, Protocol

from app.config import Settings, settings

PROVIDERS = ("offline", "openai", "anthropic", "gemini", "groq", "bedrock")
# Providers that authenticate with the server's AWS role instead of an API key.
ROLE_AUTH_PROVIDERS = ("bedrock",)


# --------------------------------------------------------------------------- errors
class ProviderError(Exception):
    """Base class. `retryable` tells the job queue whether waiting can fix it."""

    retryable = False


class ProviderUnavailable(ProviderError):
    """Rate limit, quota, overload, timeout, network or 5xx. NFR14: queue and retry later.

    `retry_after` is how long the provider asked us to wait (Retry-After and similar
    headers), in seconds, or None when it did not say."""

    retryable = True

    def __init__(self, message: str = "", *, retry_after: float | None = None) -> None:
        super().__init__(message)
        self.retry_after = retry_after if retry_after is None or retry_after >= 0 else None


class ProviderConfigError(ProviderError):
    """Bad or missing API key, unknown model, invalid request. Waiting will not fix it."""

    retryable = False


class ProviderModelNotFound(ProviderConfigError):
    """The provider does not know the model or has retired it (HTTP 404, model_not_found,
    "decommissioned"). The only error that makes a FallbackClient switch models."""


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
        max_tokens: int = 4000,
        temperature: float | None = None,
        effort: str | None = None,
    ) -> LLMResponse:
        """Return one JSON object that should satisfy `schema`. Callers must still
        validate it (e.g. with Pydantic): providers differ in how strictly they enforce it.
        Pass max_tokens explicitly: free tiers count the REQUESTED maximum against their
        tokens-per-minute budget (settings.ai_judge_max_tokens / ai_coach_max_tokens)."""
        ...


# --------------------------------------------------------------------------- families
# Amazon Bedrock model ids: "<geo>.<vendor>.<model>" for a cross-region inference profile
# ("global.anthropic.claude-haiku-5-5", "apac.amazon.nova-lite-v1:0") or "<vendor>.<model>".
_BEDROCK_GEO_PREFIXES = ("global.", "apac.", "us-gov.", "us.", "eu.", "jp.", "au.", "ca.")
_BEDROCK_VENDORS = {
    "amazon": "amazon",        # Nova, Titan
    "anthropic": "anthropic",  # Claude
    "meta": "meta",            # Llama
    "mistral": "mistral",
    "deepseek": "deepseek",
    "qwen": "alibaba",
    "openai": "openai",        # gpt-oss
    "cohere": "cohere",
    "ai21": "ai21",
    "writer": "writer",
    "google": "google",
    "moonshot": "moonshot",
    "minimax": "minimax",
}


def _bedrock_vendor(model: str) -> str | None:
    """The family named by a Bedrock id's vendor prefix, after an optional geo prefix."""
    rest = model
    for geo in _BEDROCK_GEO_PREFIXES:
        if rest.startswith(geo) and rest[len(geo):].split(".", 1)[0] in _BEDROCK_VENDORS:
            rest = rest[len(geo):]
            break
    vendor, dot, _ = rest.partition(".")
    return _BEDROCK_VENDORS.get(vendor) if dot else None


def model_family(provider: str, model: str | None) -> str:
    """Model family (the organisation that trained it), used for the NFR3 check.
    gpt-oss on Groq is an OpenAI model even though Groq serves it; on Bedrock the vendor
    prefix decides ("global.anthropic.claude-..." is Anthropic, "amazon.nova-..." Amazon)."""
    if provider == "offline" or not model:
        return "offline"
    vendor = _bedrock_vendor(model.lower())
    if vendor is not None:
        return vendor
    m = model.lower().split("/")[-1]
    if m.startswith(("nova", "titan")) and provider == "bedrock":
        return "amazon"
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
    # Client-side pacing (app.ai.pacing): requests / tokens per minute, 0 = unlimited.
    rpm: int = 0
    tpm: int = 0
    # The provider's daily token allowance, 0 = none known. The evaluation lab warns before a
    # run that would exceed it (the run would then wait for the quota to reset).
    daily_tokens: int = 0

    @property
    def family(self) -> str:
        return model_family(self.provider, self.model)

    @property
    def fallback_family(self) -> str | None:
        return model_family(self.provider, self.fallback_model) if self.fallback_model else None

    @property
    def is_offline(self) -> bool:
        return self.provider == "offline"

    @property
    def auth(self) -> str:
        """How the provider is authenticated: 'aws-role' (Bedrock: the server's IAM role,
        no key), 'api-key', or 'none' (offline)."""
        if self.is_offline:
            return "none"
        return "aws-role" if self.provider in ROLE_AUTH_PROVIDERS else "api-key"

    @property
    def label(self) -> str:
        return "Offline (built-in)" if self.is_offline else f"{self.provider} / {self.model}"


OFFLINE_COACH = ModelSpec("coach", "offline", "pitchfund-offline-coach-v1", concurrency=4)
OFFLINE_JUDGE = ModelSpec("judge", "offline", "pitchfund-offline-judge-v1", concurrency=4)

# gpt-6-luna is OpenAI's named replacement for gpt-5-nano (retired on 11 Dec 2026).
# Paid tiers: no client-side pacing (rpm/tpm 0); the provider's own limits are far higher.
PAID_COACH = ModelSpec("coach", "openai", "gpt-6-luna", effort="low", concurrency=4)
PAID_JUDGE = ModelSpec("judge", "anthropic", "claude-haiku-5-5", effort="medium", concurrency=4)
# Gemini free tier: about 10 requests per minute; its token budget is far above our use.
FREE_COACH = ModelSpec(
    "coach", "gemini", "gemini-3.8-flash", fallback_model="gemini-3.5-flash-lite", effort="low", concurrency=2, rpm=10
)
# Groq free tier for openai/gpt-oss-120b: 30 requests and 8,000 tokens per minute (also
# 1,000 requests and 200,000 tokens per day). One call at a time keeps each request whole.
FREE_JUDGE = ModelSpec(
    "judge", "groq", "openai/gpt-oss-120b", effort="medium", concurrency=1, rpm=30, tpm=8000, daily_tokens=200_000
)
# The Groq account's only non-OpenAI chat model (checked 30 Nov 2026): Alibaba's Qwen 3.8
# 27B (preview, 131k context). Its free-tier limits are not published for this account, so
# the pacing is conservative (Groq's free Qwen limits: 30 requests, 6,000 tokens per minute);
# check console.groq.com/settings/limits and raise AI_COACH_RPM / AI_COACH_TPM if allowed.
GROQ_COACH = ModelSpec("coach", "groq", "qwen/qwen3.8-27b", concurrency=2, rpm=30, tpm=6000)
# Amazon Bedrock (AI_PRESET=bedrock): billed per token to the AWS account, no free-tier
# limits to pace (rpm/tpm 0; AWS quotas answer ThrottlingException, which the queue retries).
# Ids verified in ap-southeast-1 on 30 Nov 2026 (cross-region inference profiles).
BEDROCK_COACH = ModelSpec(
    "coach", "bedrock", "global.amazon.nova-2-lite-v1:0", fallback_model="apac.amazon.nova-lite-v1:0",
    effort="low", concurrency=2,
)
BEDROCK_JUDGE = ModelSpec(
    "judge", "bedrock", "global.anthropic.claude-haiku-5-5",
    fallback_model="global.anthropic.claude-haiku-4-5-20251001-v1:0", concurrency=2,
)


@dataclass(frozen=True)
class AIConfig:
    preset: str
    coach: ModelSpec
    judge: ModelSpec
    warnings: tuple[str, ...] = ()
    errors: tuple[str, ...] = ()

    @property
    def same_family(self) -> bool:
        """NFR3 is broken when ANY model that may answer for the Coach (primary or
        fallback) comes from the same family as any model that may answer for the Judge."""
        if self.coach.is_offline or self.judge.is_offline:
            return False
        return bool(_families(self.coach) & _families(self.judge))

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
                "fallback_family": s.fallback_family,
                "effort": s.effort,
                "concurrency": s.concurrency,
                "has_key": s.has_key,
                "auth": s.auth,  # 'aws-role' (Bedrock: the server's IAM role), 'api-key' or 'none'
                "label": s.label,
                "rpm": s.rpm,
                "tpm": s.tpm,
                "daily_tokens": s.daily_tokens,
            }

        return {
            "preset": self.preset,
            "coach": spec(self.coach),
            "judge": spec(self.judge),
            "same_family": self.same_family,
            "warnings": list(self.warnings),
            "errors": list(self.errors),
        }


def _families(spec: ModelSpec) -> set[str]:
    """Every family that may answer for a role: its model and its fallback model."""
    return {spec.family} | ({spec.fallback_family} if spec.fallback_family else set())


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
    concurrency = cfg.ai_judge_concurrency if role == "judge" else None
    rpm, tpm = int(getattr(cfg, f"ai_{role}_rpm", 0) or 0), int(getattr(cfg, f"ai_{role}_tpm", 0) or 0)
    if provider:
        provider = provider.strip().lower()
        if provider != spec.provider:
            # A different provider invalidates the preset's model choice unless one is given.
            defaults = {
                ("coach", "openai"): PAID_COACH,
                ("coach", "gemini"): FREE_COACH,
                ("coach", "groq"): GROQ_COACH,
                ("coach", "bedrock"): BEDROCK_COACH,
                ("judge", "anthropic"): PAID_JUDGE,
                ("judge", "groq"): FREE_JUDGE,
                ("judge", "bedrock"): BEDROCK_JUDGE,
                ("coach", "offline"): OFFLINE_COACH,
                ("judge", "offline"): OFFLINE_JUDGE,
            }
            base = defaults.get((role, provider))
            spec = replace(base, role=role) if base else ModelSpec(role, provider, model or "", effort=effort)
    if model:
        # The provider's pacing values are kept: free tiers give most models of one provider
        # similar limits, and pacing too slowly is safer than being refused (set AI_*_TPM).
        spec = replace(spec, model=model, fallback_model=fallback)
    elif fallback:
        spec = replace(spec, fallback_model=fallback)
    if effort:
        spec = replace(spec, effort=effort)
    if concurrency:
        spec = replace(spec, concurrency=max(1, int(concurrency)))
    # Pacing: an explicit AI_{ROLE}_RPM / AI_{ROLE}_TPM above 0 wins over the preset value.
    if rpm > 0:
        spec = replace(spec, rpm=rpm)
    if tpm > 0:
        spec = replace(spec, tpm=tpm)
    daily = int(getattr(cfg, f"ai_{role}_daily_tokens", 0) or 0)
    if daily > 0:
        spec = replace(spec, daily_tokens=daily)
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
    elif preset == "bedrock":
        coach, judge = BEDROCK_COACH, BEDROCK_JUDGE
    elif preset == "custom":
        coach, judge = OFFLINE_COACH, OFFLINE_JUDGE
    else:  # auto - never Bedrock: it is billed to the AWS account, so it must be chosen explicitly
        if cfg.openai_api_key:
            coach = PAID_COACH
        elif cfg.gemini_api_key:
            coach = FREE_COACH
        elif cfg.groq_api_key:
            # One free Groq key runs both roles: Alibaba's Qwen coaches, OpenAI's gpt-oss judges
            # (different families, NFR3), and Groq does not train on API data (NFR11).
            coach = GROQ_COACH
        else:
            coach = OFFLINE_COACH
        judge = PAID_JUDGE if cfg.anthropic_api_key else FREE_JUDGE if cfg.groq_api_key else OFFLINE_JUDGE

    coach = _apply_overrides(coach, cfg, "coach")
    judge = _apply_overrides(judge, cfg, "judge")

    for spec in (coach, judge):
        if spec.provider not in PROVIDERS:
            errors.append(f"Unknown AI provider '{spec.provider}' for the {spec.role}.")
            continue
        if spec.auth == "api-key" and not _key_for(spec.provider, cfg):
            # (Bedrock has no key to check: boto3 finds the AWS role's credentials itself, and
            # a missing role or model access is reported by the first call / Test connection.)
            # Missing key: fall back to the offline component rather than failing at runtime.
            env = {"openai": "OPENAI_API_KEY", "anthropic": "ANTHROPIC_API_KEY", "gemini": "GEMINI_API_KEY", "groq": "GROQ_API_KEY"}[spec.provider]
            warnings.append(f"The {spec.role} is set to {spec.provider} but {env} is empty, so the offline {spec.role} is used.")
            if spec.role == "coach":
                coach = replace(OFFLINE_COACH)
            else:
                judge = replace(OFFLINE_JUDGE)

    config = AIConfig(preset=preset, coach=coach, judge=judge, warnings=tuple(warnings), errors=tuple(errors))
    if config.same_family and not cfg.ai_allow_same_family:
        shared = ", ".join(sorted(_families(coach) & _families(judge)))
        if coach.family == judge.family:
            detail = f"are both from the '{shared}' model family"
        else:
            # A fallback model would answer for a role when its primary model is retired.
            detail = f"could both be answered by the '{shared}' model family once a fallback model is used"
        errors.append(
            f"The Coach ({coach.label}) and the Judge ({judge.label}) {detail}. The Judge must come from a "
            "different model family than the Coach, so that it does not share the Coach's blind spots. Use "
            "models from different families, or set AI_ALLOW_SAME_FAMILY=true for testing only."
        )
    if coach.provider == "gemini" and not coach.is_offline:
        warnings.append(
            "Gemini free tier: Google may use the prompts it receives to improve its products. Use "
            "synthetic or consented data, or a paid Gemini key, for real student work."
        )
    return AIConfig(preset=preset, coach=coach, judge=judge, warnings=tuple(warnings), errors=tuple(errors))


_cached: AIConfig | None = None


def get_ai_config(refresh: bool = False) -> AIConfig:
    global _cached
    if _cached is None or refresh:
        _cached = resolve_ai_config()
    return _cached
