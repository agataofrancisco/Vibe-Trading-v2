from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import time
from collections import deque
from dataclasses import dataclass
from typing import Any, Callable

import httpx

from backend.agents.jev import JevContext
from backend.agents.setup_scoring import below_model_prefilter
from backend.domain.agent_models import (
    AnalystRiskFlag,
    AnalystVerdict,
    JevVerdict,
    TradeProposal,
)

logger = logging.getLogger(__name__)

# DeepSeek is used as a qualitative analyst, not as the numeric judge. Jev
# remains the typed probabilistic judge; this client adds narrative context and
# risk observations that code may only use to downgrade a decision.
ANALYST_DEFAULT_MODEL = "deepseek/deepseek-v4.1-flash-1017"
ANALYST_DEFAULT_BASE_URL = "https://openrouter.ai/api"
ANALYST_DEFAULT_CHAT_PATH = "/v1/chat/completions"
ANALYST_SCHEMA_VERSION = "trade-analyst-v1"

ANALYST_REGIMES: tuple[str, ...] = (
    "trending",
    "ranging",
    "volatile",
    "quiet",
    "unclear",
)
ANALYST_RECOMMENDATIONS: tuple[str, ...] = ("approve", "reduce", "reject")
ANALYST_SEVERITIES: tuple[str, ...] = ("low", "medium", "high")

_UNSAFE_CONTEXT_MARKERS = (
    "account",
    "token",
    "balance",
    "secret",
    "api_key",
    "password",
)

# Order prices are excluded from the analyst state; ATR/EMA features remain
# because they describe the setup, not an executable order level.
_PRICE_KEYS = {
    "entry",
    "entry_price",
    "stop",
    "stop_loss",
    "stop_price",
    "take_profit",
    "take_profit_price",
    "target",
    "target_price",
    "sl",
    "tp",
    "bid",
    "ask",
    "price",
}

ANALYST_SYSTEM_PROMPT = (
    "You are a qualitative trading analyst. You receive a price-free state and "
    "Jev's typed judgment. Return only a JSON object matching the provided "
    "schema. You must not generate, suggest, or modify entry, stop-loss, "
    "take-profit, position size, or order instructions. You must not output "
    "prices. Base every statement on the supplied state, and flag missing "
    "information instead of inventing it. Your recommendation is advisory; "
    "deterministic code and the Risk Gate own the final decision."
)

_ANALYST_JSON_SCHEMA: dict[str, Any] = {
    "type": "object",
    "additionalProperties": False,
    "required": [
        "summary",
        "regime",
        "conflict",
        "risk_flags",
        "confidence",
        "recommendation",
        "reasons",
        "missing_information",
    ],
    "properties": {
        "summary": {"type": "string", "maxLength": 600},
        "regime": {"type": "string", "enum": list(ANALYST_REGIMES)},
        "conflict": {"type": "string", "maxLength": 280},
        "risk_flags": {
            "type": "array",
            "maxItems": 8,
            "items": {
                "type": "object",
                "additionalProperties": False,
                "required": ["code", "severity", "detail"],
                "properties": {
                    "code": {
                        "type": "string",
                        "minLength": 1,
                        "maxLength": 64,
                    },
                    "severity": {
                        "type": "string",
                        "enum": list(ANALYST_SEVERITIES),
                    },
                    "detail": {"type": "string", "maxLength": 280},
                },
            },
        },
        "confidence": {
            "type": "number",
            "minimum": 0.0,
            "maximum": 1.0,
        },
        "recommendation": {
            "type": "string",
            "enum": list(ANALYST_RECOMMENDATIONS),
        },
        "reasons": {
            "type": "array",
            "maxItems": 5,
            "items": {"type": "string", "maxLength": 200},
        },
        "missing_information": {
            "type": "array",
            "maxItems": 5,
            "items": {"type": "string", "maxLength": 200},
        },
    },
}


class RateLimitExceeded(RuntimeError):
    """Raised internally when the per-minute analyst call cap is exhausted."""


def _env_bool(name: str, default: bool) -> bool:
    raw = os.getenv(name)
    if raw is None or not raw.strip():
        return default
    return raw.strip().lower() in {"1", "true", "yes", "on"}


def _env_float(name: str, default: float) -> float:
    try:
        return float(os.getenv(name, str(default)))
    except (TypeError, ValueError):
        return default


def _env_int(name: str, default: int) -> int:
    try:
        return int(os.getenv(name, str(default)))
    except (TypeError, ValueError):
        return default


def _normalise_base_url(value: str | None) -> str:
    base_url = (value or ANALYST_DEFAULT_BASE_URL).strip().rstrip("/")
    if not base_url:
        base_url = ANALYST_DEFAULT_BASE_URL
    # Older installations used https://openrouter.ai/api/v1 for chat
    # completions. Keep the provider root canonical and append the chat path.
    if base_url.endswith("/api/v1"):
        base_url = base_url[: -len("/v1")]
    return base_url


def _normalise_path(value: str | None, default: str) -> str:
    path = (value or default).strip() or default
    if not path.startswith("/"):
        path = "/" + path
    return path


@dataclass(frozen=True)
class AnalystSettings:
    """Configuration for the advisory OpenRouter chat-completions client."""

    enabled: bool = False
    api_key: str | None = None
    base_url: str = ANALYST_DEFAULT_BASE_URL
    chat_path: str = ANALYST_DEFAULT_CHAT_PATH
    model: str = ANALYST_DEFAULT_MODEL
    timeout_sec: float = 12.0
    max_tokens: int = 900
    temperature: float = 0.1
    max_calls_per_min: int = 20
    min_quality: float = 55.0
    cache_ttl_sec: float = 60.0
    failure_threshold: int = 3
    circuit_open_sec: float = 900.0

    def __post_init__(self) -> None:
        object.__setattr__(self, "timeout_sec", max(1.0, float(self.timeout_sec)))
        object.__setattr__(self, "max_tokens", max(128, int(self.max_tokens)))
        object.__setattr__(
            self,
            "temperature",
            max(0.0, min(2.0, float(self.temperature))),
        )
        object.__setattr__(
            self,
            "max_calls_per_min",
            max(1, int(self.max_calls_per_min)),
        )
        object.__setattr__(
            self,
            "min_quality",
            max(0.0, min(100.0, float(self.min_quality))),
        )
        object.__setattr__(
            self,
            "cache_ttl_sec",
            max(0.0, float(self.cache_ttl_sec)),
        )
        object.__setattr__(
            self,
            "failure_threshold",
            max(1, int(self.failure_threshold)),
        )
        object.__setattr__(
            self,
            "circuit_open_sec",
            max(1.0, float(self.circuit_open_sec)),
        )

    @classmethod
    def from_env(cls) -> "AnalystSettings":
        return cls(
            enabled=_env_bool("AGENT_ANALYST_ENABLED", cls.enabled),
            api_key=(os.getenv("OPENROUTER_API_KEY") or "").strip() or None,
            base_url=_normalise_base_url(
                os.getenv("OPENROUTER_BASE_URL", cls.base_url)
            ),
            chat_path=_normalise_path(
                os.getenv("AGENT_ANALYST_CHAT_PATH", cls.chat_path),
                cls.chat_path,
            ),
            model=(
                os.getenv("AGENT_ANALYST_MODEL", cls.model).strip() or cls.model
            ),
            timeout_sec=_env_float(
                "AGENT_ANALYST_TIMEOUT_SEC",
                cls.timeout_sec,
            ),
            max_tokens=_env_int(
                "AGENT_ANALYST_MAX_TOKENS",
                cls.max_tokens,
            ),
            temperature=_env_float(
                "AGENT_ANALYST_TEMPERATURE",
                cls.temperature,
            ),
            max_calls_per_min=_env_int(
                "AGENT_ANALYST_MAX_CALLS_PER_MIN",
                cls.max_calls_per_min,
            ),
            min_quality=_env_float(
                "AGENT_ANALYST_MIN_QUALITY",
                cls.min_quality,
            ),
            cache_ttl_sec=_env_float(
                "AGENT_ANALYST_CACHE_TTL_SEC",
                cls.cache_ttl_sec,
            ),
            failure_threshold=_env_int(
                "AGENT_ANALYST_FAILURE_THRESHOLD",
                cls.failure_threshold,
            ),
            circuit_open_sec=_env_float(
                "AGENT_ANALYST_CIRCUIT_OPEN_SEC",
                cls.circuit_open_sec,
            ),
        )


def _clamp(value: float, low: float, high: float) -> float:
    return max(low, min(high, float(value)))


def _as_probability(value: Any, default: float = 0.0) -> float:
    try:
        return _clamp(float(value), 0.0, 1.0)
    except (TypeError, ValueError):
        return default


def _clean_text(value: Any, max_length: int) -> str:
    if value is None:
        return ""
    text = re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f]", "", str(value)).strip()
    return text[:max_length]


def _string_list(value: Any, *, max_items: int, max_length: int) -> list[str]:
    if not isinstance(value, list):
        return []
    items: list[str] = []
    for item in value:
        text = _clean_text(item, max_length)
        if text:
            items.append(text)
        if len(items) >= max_items:
            break
    return items


def _sanitize_context(value: Any) -> Any:
    """Recursively remove secrets and executable price levels."""

    if isinstance(value, dict):
        sanitized: dict[str, Any] = {}
        for key, item in value.items():
            lowered = str(key).lower()
            if any(marker in lowered for marker in _UNSAFE_CONTEXT_MARKERS):
                continue
            if (
                lowered in _PRICE_KEYS
                or lowered.endswith("_price")
                or lowered.endswith("_prices")
            ):
                continue
            sanitized[key] = _sanitize_context(item)
        return sanitized
    if isinstance(value, (list, tuple)):
        return [_sanitize_context(item) for item in value]
    return value


def _normalise_recommendation(value: Any) -> str | None:
    normalized = str(value or "").strip().lower()
    return normalized if normalized in ANALYST_RECOMMENDATIONS else None


def _strip_code_fence(value: str) -> str:
    text = value.strip()
    if text.startswith("```"):
        text = re.sub(r"^```(?:json)?\s*", "", text, flags=re.IGNORECASE)
        text = re.sub(r"\s*```$", "", text)
    return text.strip()


class AnalystClient:
    """OpenRouter chat-completions client for the qualitative analyst.

    The client sends a price-free state plus Jev's typed judgment and requests
    a strict JSON object. It never sends entry, stop, or target prices, and it
    ignores any price-like fields the model might return.
    """

    def __init__(
        self,
        settings: AnalystSettings | None = None,
        *,
        http_client: Any = None,
        clock: Callable[[], float] | None = None,
    ) -> None:
        self.settings = settings or AnalystSettings.from_env()
        self._http = http_client or httpx.Client(timeout=self.settings.timeout_sec)
        self._clock = clock or time.monotonic
        self._cache: dict[str, tuple[float, AnalystVerdict]] = {}
        self._calls: deque[float] = deque()
        self._failures = 0
        self._open_until = 0.0
        self.last_error: str | None = None

    def close(self) -> None:
        close = getattr(self._http, "close", None)
        if callable(close):
            close()

    def _prune_calls(self) -> None:
        now = self._clock()
        while self._calls and now - self._calls[0] >= 60.0:
            self._calls.popleft()

    def _rate_limited(self) -> bool:
        self._prune_calls()
        return len(self._calls) >= self.settings.max_calls_per_min

    def _circuit_open(self) -> bool:
        return self._clock() < self._open_until

    def _record_failure(self) -> None:
        self._failures += 1
        if self._failures >= self.settings.failure_threshold:
            self._open_until = self._clock() + self.settings.circuit_open_sec
            self._failures = 0
            logger.warning(
                "Analyst circuit opened for %.0fs after repeated failures.",
                self.settings.circuit_open_sec,
            )

    def _record_success(self) -> None:
        self._failures = 0
        self._open_until = 0.0
        self.last_error = None

    def _state(
        self,
        proposal: TradeProposal,
        context: JevContext,
        jev_verdict: JevVerdict | None,
    ) -> dict[str, Any]:
        state: dict[str, Any] = {
            "proposal": {
                "symbol": proposal.symbol,
                "agent": proposal.agent,
                "timeframe": proposal.timeframe,
                "direction": proposal.direction,
                "rr": proposal.rr,
                "quality_score": proposal.quality_score,
                "confidence": proposal.confidence,
                "session": proposal.session,
                "features": _sanitize_context(
                    proposal.features.model_dump(mode="json")
                ),
                "proposal_context": _sanitize_context(proposal.context),
            },
            "market": {
                "regime": context.regime,
                "regime_alignment": context.regime_alignment,
                "session_alignment": context.session_alignment,
                "volatility_fit": context.volatility_fit,
                "spread_quality": context.spread_quality,
                "recent_expectancy": context.recent_expectancy,
                "atr_percentile": context.atr_percentile,
            },
        }
        if jev_verdict is not None:
            state["jev"] = {
                "probability": jev_verdict.probability,
                "confidence": jev_verdict.confidence,
                "recommendation": jev_verdict.recommendation,
                "size_multiplier": jev_verdict.size_multiplier,
                "regime": jev_verdict.regime,
                "conflict": jev_verdict.conflict,
                "reasons": list(jev_verdict.reasons),
                "signals": _sanitize_context(jev_verdict.signals),
            }
        return state

    def _cache_key(
        self,
        proposal: TradeProposal,
        context: JevContext,
        jev_verdict: JevVerdict | None,
    ) -> str:
        payload = {
            "schema": ANALYST_SCHEMA_VERSION,
            "model": self.settings.model,
            "state": self._state(proposal, context, jev_verdict),
        }
        serialized = json.dumps(payload, sort_keys=True, default=str)
        return hashlib.sha256(serialized.encode("utf-8")).hexdigest()

    def _payload(
        self,
        proposal: TradeProposal,
        context: JevContext,
        jev_verdict: JevVerdict | None,
    ) -> dict[str, Any]:
        state = self._state(proposal, context, jev_verdict)
        return {
            "model": self.settings.model,
            "messages": [
                {"role": "system", "content": ANALYST_SYSTEM_PROMPT},
                {
                    "role": "user",
                    "content": (
                        "Analyze this price-free state and return only JSON:\n"
                        + json.dumps(state, sort_keys=True, default=str)
                    ),
                },
            ],
            "temperature": self.settings.temperature,
            "max_tokens": self.settings.max_tokens,
            # Some OpenRouter providers route reasoning-enabled variants by
            # default; they can burn the token budget on reasoning and return
            # empty content. This analyst only needs the final JSON verdict.
            "reasoning": {"enabled": False},
            "response_format": {
                "type": "json_schema",
                "json_schema": {
                    "name": "trade_analyst",
                    "strict": True,
                    "schema": _ANALYST_JSON_SCHEMA,
                },
            },
            "provider": {"require_parameters": True},
        }

    def _request(
        self,
        proposal: TradeProposal,
        context: JevContext,
        jev_verdict: JevVerdict | None,
    ) -> tuple[dict[str, Any], float]:
        if self._rate_limited():
            raise RateLimitExceeded("OpenRouter analyst per-minute call cap reached.")
        self._calls.append(self._clock())
        started = self._clock()
        response = self._http.post(
            f"{self.settings.base_url}{self.settings.chat_path}",
            headers={
                "Authorization": f"Bearer {self.settings.api_key}",
                "HTTP-Referer": "https://localhost/tradeagent",
                "X-Title": "TradeAgent Analyst",
            },
            json=self._payload(proposal, context, jev_verdict),
            timeout=self.settings.timeout_sec,
        )
        response.raise_for_status()
        data = response.json()
        if not isinstance(data, dict):
            raise ValueError("Analyst response is not a JSON object.")
        latency_ms = (self._clock() - started) * 1000.0
        return data, latency_ms

    @staticmethod
    def _extract_content(data: dict[str, Any]) -> str:
        choices = data.get("choices")
        if not isinstance(choices, list) or not choices:
            raise ValueError("Analyst response is missing `choices`.")
        first = choices[0]
        message = first.get("message") if isinstance(first, dict) else None
        content = message.get("content") if isinstance(message, dict) else None
        if isinstance(content, str) and content.strip():
            return content
        if isinstance(content, list):
            parts: list[str] = []
            for part in content:
                if isinstance(part, dict):
                    text = part.get("text")
                    if isinstance(text, str) and text.strip():
                        parts.append(text)
                elif isinstance(part, str) and part.strip():
                    parts.append(part)
            if parts:
                return "\n".join(parts)
        raise ValueError("Analyst response has no usable message content.")

    def _parse_response(
        self,
        data: dict[str, Any],
        proposal: TradeProposal,
        latency_ms: float,
    ) -> AnalystVerdict:
        content = _strip_code_fence(self._extract_content(data))
        try:
            raw = json.loads(content)
        except json.JSONDecodeError as exc:
            raise ValueError(f"Analyst response is not valid JSON: {exc}") from exc
        if not isinstance(raw, dict):
            raise ValueError("Analyst JSON payload is not an object.")

        recommendation = _normalise_recommendation(raw.get("recommendation"))
        if recommendation is None:
            raise ValueError("Analyst response has no usable recommendation.")

        regime_text = str(raw.get("regime") or "").strip().lower()
        if not regime_text:
            regime: str | None = None
        elif regime_text in ANALYST_REGIMES:
            regime = regime_text
        else:
            regime = "unclear"

        risk_flags: list[AnalystRiskFlag] = []
        raw_flags = raw.get("risk_flags")
        if isinstance(raw_flags, list):
            for item in raw_flags:
                if not isinstance(item, dict):
                    continue
                code = _clean_text(item.get("code"), 64)
                if not code:
                    continue
                severity = str(item.get("severity") or "low").strip().lower()
                if severity not in ANALYST_SEVERITIES:
                    severity = "low"
                risk_flags.append(
                    AnalystRiskFlag(
                        code=code,
                        severity=severity,
                        detail=_clean_text(item.get("detail"), 280),
                    )
                )
                if len(risk_flags) >= 8:
                    break

        usage = data.get("usage")
        if not isinstance(usage, dict):
            usage = {}

        return AnalystVerdict(
            proposal_id=proposal.proposal_id,
            source="deepseek",
            model=str(data.get("model") or self.settings.model),
            summary=_clean_text(raw.get("summary"), 600),
            regime=regime,
            conflict=_clean_text(raw.get("conflict"), 280) or None,
            risk_flags=risk_flags,
            confidence=_as_probability(raw.get("confidence")),
            recommendation=recommendation,
            reasons=_string_list(
                raw.get("reasons"),
                max_items=5,
                max_length=200,
            ),
            missing_information=_string_list(
                raw.get("missing_information"),
                max_items=5,
                max_length=200,
            ),
            latency_ms=latency_ms,
            usage=usage,
        )

    def evaluate(
        self,
        proposal: TradeProposal,
        context: JevContext | None = None,
        *,
        jev_verdict: JevVerdict | None = None,
    ) -> AnalystVerdict | None:
        if not self.settings.enabled:
            self.last_error = "disabled"
            return None
        if not self.settings.api_key:
            self.last_error = "missing_api_key"
            return None
        if below_model_prefilter(proposal, min_quality=self.settings.min_quality):
            self.last_error = "below_min_quality"
            return None

        ctx = context or JevContext()
        now = self._clock()
        if self._circuit_open():
            self.last_error = "circuit_open"
            return None

        key = self._cache_key(proposal, ctx, jev_verdict)
        cached = self._cache.get(key)
        if cached is not None and now - cached[0] < self.settings.cache_ttl_sec:
            return cached[1]

        try:
            data, latency_ms = self._request(proposal, ctx, jev_verdict)
            verdict = self._parse_response(data, proposal, latency_ms)
        except httpx.TimeoutException as exc:
            self.last_error = f"timeout:{exc}"
            self._record_failure()
            return None
        except RateLimitExceeded as exc:
            self.last_error = str(exc)
            return None
        except httpx.HTTPStatusError as exc:
            status = exc.response.status_code
            if 400 <= status < 500 and status != 429:
                self.last_error = f"http_{status}:{exc}"
                self._record_failure()
                return None
            self.last_error = f"retryable:{type(exc).__name__}:{exc}"
            try:
                data, latency_ms = self._request(proposal, ctx, jev_verdict)
                verdict = self._parse_response(data, proposal, latency_ms)
            except Exception as retry_exc:
                self.last_error = f"{type(retry_exc).__name__}:{retry_exc}"
                self._record_failure()
                return None
        except Exception as exc:
            self.last_error = f"retryable:{type(exc).__name__}:{exc}"
            try:
                data, latency_ms = self._request(proposal, ctx, jev_verdict)
                verdict = self._parse_response(data, proposal, latency_ms)
            except Exception as retry_exc:
                self.last_error = f"{type(retry_exc).__name__}:{retry_exc}"
                self._record_failure()
                return None

        self._record_success()
        self._cache[key] = (self._clock(), verdict)
        return verdict


# Descriptive alias for callers that prefer to name the model role.
DeepSeekAnalystClient = AnalystClient
