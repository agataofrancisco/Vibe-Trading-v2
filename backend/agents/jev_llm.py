from __future__ import annotations

import hashlib
import json
import logging
import os
import time
from collections import deque
from dataclasses import asdict, dataclass
from typing import Any, Callable

import httpx

from backend.agents.jev import JevContext
from backend.agents.setup_scoring import below_model_prefilter
from backend.domain.agent_models import JevVerdict, TradeProposal

logger = logging.getLogger(__name__)

# Jev is a System One decision model, not a chat completion model. The
# Decisions API accepts a state plus typed questions and returns typed answers
# with probabilities. See:
# https://openrouter.ai/docs/guides/community/jev
JEV_DEFAULT_MODEL = "typesafe/jev-1.14"
JEV_DEFAULT_BASE_URL = "https://openrouter.ai/api"
JEV_DEFAULT_DECISIONS_PATH = "/alpha/decisions"

_UNSAFE_CONTEXT_MARKERS = (
    "account",
    "token",
    "balance",
    "secret",
    "api_key",
    "password",
)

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

_RECOMMENDATIONS = ("approve", "reduce", "reject")

# A Score question returns a probability-weighted position on this ordered
# rubric. The rubric is intentionally about the setup, not about prices.
QUALITY_LEVELS: tuple[str, ...] = (
    "Unusable: contradictory, incomplete, or unsafe setup.",
    "Weak: material flaws or missing confirmation.",
    "Acceptable: valid setup without a strong edge.",
    "Strong: clear setup with aligned confirmation.",
    "Excellent: high-conviction setup with multiple aligned signals.",
)


class RateLimitExceeded(RuntimeError):
    """Raised internally when the per-minute OpenRouter cap is exhausted."""


@dataclass(frozen=True)
class JevSettings:
    """Configuration for the OpenRouter Jev Decisions API client."""

    api_key: str | None = None
    base_url: str = JEV_DEFAULT_BASE_URL
    model: str = JEV_DEFAULT_MODEL
    decisions_path: str = JEV_DEFAULT_DECISIONS_PATH
    timeout_sec: float = 8.0
    max_calls_per_min: int = 20
    min_quality: float = 55.0
    min_confidence: float = 0.45
    cache_ttl_sec: float = 60.0
    failure_threshold: int = 3
    circuit_open_sec: float = 900.0

    @classmethod
    def from_env(cls) -> "JevSettings":
        def _float(name: str, default: float) -> float:
            try:
                return float(os.getenv(name, str(default)))
            except (TypeError, ValueError):
                return default

        def _int(name: str, default: int) -> int:
            try:
                return int(os.getenv(name, str(default)))
            except (TypeError, ValueError):
                return default

        base_url = (
            os.getenv("OPENROUTER_BASE_URL", cls.base_url).strip().rstrip("/")
            or cls.base_url
        )
        # Older installations used https://openrouter.ai/api/v1 for chat
        # completions. Jev's Decisions API lives under /api, not /api/v1.
        if base_url.endswith("/api/v1"):
            base_url = base_url[: -len("/v1")]

        decisions_path = (
            os.getenv("OPENROUTER_DECISIONS_PATH", cls.decisions_path).strip()
            or cls.decisions_path
        )
        if not decisions_path.startswith("/"):
            decisions_path = "/" + decisions_path

        return cls(
            api_key=(os.getenv("OPENROUTER_API_KEY") or "").strip() or None,
            base_url=base_url,
            model=(
                os.getenv("OPENROUTER_MODEL", cls.model).strip() or cls.model
            ),
            decisions_path=decisions_path,
            timeout_sec=_float("OPENROUTER_TIMEOUT_SEC", cls.timeout_sec),
            max_calls_per_min=_int(
                "OPENROUTER_MAX_CALLS_PER_MIN",
                cls.max_calls_per_min,
            ),
            min_quality=_float("AGENT_JEV_LLM_MIN_QUALITY", cls.min_quality),
            min_confidence=_float(
                "AGENT_JEV_LLM_MIN_CONFIDENCE",
                cls.min_confidence,
            ),
        )


# Backwards-compatible name from before the Jev correction (no longer a chat client).
OpenRouterSettings = JevSettings


def _clamp(value: float, low: float, high: float) -> float:
    return max(low, min(high, float(value)))


def _as_probability(value: Any, default: float = 0.0) -> float:
    try:
        return _clamp(float(value), 0.0, 1.0)
    except (TypeError, ValueError):
        return default


def _sanitize_context(value: Any) -> Any:
    """Recursively remove secrets and executable order prices."""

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
    return normalized if normalized in _RECOMMENDATIONS else None


def _choice_from_probabilities(probabilities: dict[str, Any]) -> str | None:
    candidates = {
        name: _as_probability(probabilities.get(name))
        for name in _RECOMMENDATIONS
    }
    if max(candidates.values(), default=0.0) <= 0.0:
        return None
    return max(candidates, key=candidates.get)


class JevClient:
    """OpenRouter client for TypeSafe's Jev System One decision model.

    The client sends one Decisions API request containing a structured state
    and several atomic questions. Jev returns typed answers; this class only
    maps those answers into the existing ``JevVerdict`` contract. It never
    sends or accepts entry, stop, or take-profit prices.
    """

    def __init__(
        self,
        settings: JevSettings | None = None,
        *,
        http_client: Any = None,
        clock: Callable[[], float] | None = None,
    ) -> None:
        self.settings = settings or JevSettings.from_env()
        self._http = http_client or httpx.Client(timeout=self.settings.timeout_sec)
        self._clock = clock or time.monotonic
        self._cache: dict[str, tuple[float, JevVerdict]] = {}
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
                "Jev circuit opened for %.0fs after repeated failures.",
                self.settings.circuit_open_sec,
            )

    def _record_success(self) -> None:
        self._failures = 0
        self._open_until = 0.0
        self.last_error = None

    def _cache_key(self, proposal: TradeProposal, context: JevContext) -> str:
        payload = {
            "model": self.settings.model,
            "decisions_path": self.settings.decisions_path,
            "proposal": proposal.model_dump(mode="json"),
            "context": asdict(context),
        }
        serialized = json.dumps(payload, sort_keys=True, default=str)
        return hashlib.sha256(serialized.encode("utf-8")).hexdigest()

    def _state(self, proposal: TradeProposal, context: JevContext) -> dict[str, Any]:
        """Build a price-free state for Jev.

        Entry, stop, and target are deliberately absent. Jev only needs the
        setup's semantics and the deterministic facts already computed by the
        trading system.
        """

        return {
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

    def _questions(self) -> dict[str, Any]:
        """Atomic, typed questions. Code combines the answers into a verdict."""

        return {
            "recommendation": {
                "type": "choice",
                "instructions": (
                    "What should the trading system do with `proposal`? "
                    "Judge the setup described by the state, not a generated price."
                ),
                "criteria": {
                    "approve": (
                        "The setup is supported by the state, execution conditions "
                        "are acceptable, and no material risk is apparent."
                    ),
                    "reduce": (
                        "The setup is plausible, but at least one material "
                        "condition is uncertain or weak."
                    ),
                    "reject": (
                        "The setup is unsupported, unsafe, or the state is "
                        "insufficient to judge it."
                    ),
                },
            },
            "setup_quality": {
                "type": "score",
                "instructions": "How strong is `proposal` as a trade setup?",
                "criteria": list(QUALITY_LEVELS),
            },
            "direction_supported": {
                "type": "noul",
                "instructions": (
                    "The state supports the direction in `proposal.direction`."
                ),
            },
            "regime_fit": {
                "type": "noul",
                "instructions": (
                    "The market regime in `market.regime` supports this trade."
                ),
            },
            "execution_fit": {
                "type": "noul",
                "instructions": (
                    "The session, volatility, and spread conditions are "
                    "acceptable for this trade."
                ),
            },
            "risk_reward_ok": {
                "type": "noul",
                "instructions": (
                    "The reward-to-risk ratio in `proposal.rr` is adequate for "
                    "this setup."
                ),
            },
            "state_sufficient": {
                "type": "noul",
                "instructions": (
                    "The state contains enough information to judge this proposal."
                ),
            },
        }

    def _payload(
        self,
        proposal: TradeProposal,
        context: JevContext,
    ) -> dict[str, Any]:
        return {
            "model": self.settings.model,
            "state": self._state(proposal, context),
            "questions": self._questions(),
        }

    def _request(
        self,
        proposal: TradeProposal,
        context: JevContext,
    ) -> tuple[dict[str, Any], float]:
        if self._rate_limited():
            raise RateLimitExceeded("OpenRouter per-minute call cap reached.")
        self._calls.append(self._clock())
        started = self._clock()
        response = self._http.post(
            f"{self.settings.base_url}{self.settings.decisions_path}",
            headers={
                "Authorization": f"Bearer {self.settings.api_key}",
                "HTTP-Referer": "https://localhost/tradeagent",
                "X-Title": "TradeAgent Jev",
            },
            json=self._payload(proposal, context),
            timeout=self.settings.timeout_sec,
        )
        response.raise_for_status()
        data = response.json()
        if not isinstance(data, dict):
            raise ValueError("Jev response is not a JSON object.")
        latency_ms = (self._clock() - started) * 1000.0
        return data, latency_ms

    @staticmethod
    def _answer(answers: dict[str, Any], name: str) -> dict[str, Any]:
        answer = answers.get(name)
        if not isinstance(answer, dict):
            return {}
        return answer

    def _parse_response(
        self,
        data: dict[str, Any],
        proposal: TradeProposal,
        context: JevContext,
        latency_ms: float,
    ) -> JevVerdict:
        answers = data.get("answers")
        if not isinstance(answers, dict):
            raise ValueError("Jev response is missing `answers`.")

        recommendation_answer = self._answer(answers, "recommendation")
        probabilities = recommendation_answer.get("probabilities")
        if not isinstance(probabilities, dict):
            probabilities = {}

        p_approve = _as_probability(probabilities.get("approve"))
        p_reduce = _as_probability(probabilities.get("reduce"))
        p_reject = _as_probability(probabilities.get("reject"))
        accept_probability = _clamp(p_approve + p_reduce, 0.0, 1.0)

        original_recommendation = _normalise_recommendation(
            recommendation_answer.get("choice")
        )
        if original_recommendation is None:
            original_recommendation = _choice_from_probabilities(probabilities)
        if original_recommendation is None:
            raise ValueError("Jev response has no usable recommendation answer.")

        choice_confidence = _as_probability(
            recommendation_answer.get("confidence")
        )

        quality_answer = self._answer(answers, "setup_quality")
        try:
            quality_score = float(quality_answer.get("score"))
        except (TypeError, ValueError):
            raise ValueError("Jev response has no usable setup_quality score.")
        quality_score = max(0.0, min(float(len(QUALITY_LEVELS) - 1), quality_score))
        quality_probability = _clamp(
            quality_score / float(len(QUALITY_LEVELS) - 1),
            0.0,
            1.0,
        )
        quality_confidence = _as_probability(quality_answer.get("confidence"))

        noul_names = (
            "direction_supported",
            "regime_fit",
            "execution_fit",
            "risk_reward_ok",
            "state_sufficient",
        )
        nouls: dict[str, float] = {}
        missing_answers: list[str] = []
        for name in noul_names:
            answer = self._answer(answers, name)
            if "noul" not in answer:
                missing_answers.append(name)
                nouls[name] = 0.5
            else:
                nouls[name] = _as_probability(answer.get("noul"), default=0.5)

        recommendation = original_recommendation
        size_multiplier = {
            "approve": 1.0,
            "reduce": 0.5,
            "reject": 0.0,
        }[recommendation]

        reasons: list[str] = [
            f"jev_model={data.get('model') or self.settings.model}",
            f"jev_recommendation={original_recommendation}",
            f"jev_approve_p={p_approve:.3f}",
            f"jev_reduce_p={p_reduce:.3f}",
            f"jev_reject_p={p_reject:.3f}",
            f"jev_accept_p={accept_probability:.3f}",
            f"jev_choice_confidence={choice_confidence:.3f}",
            f"jev_quality_score={quality_score:.2f}",
            f"jev_quality_probability={quality_probability:.3f}",
            f"jev_quality_confidence={quality_confidence:.3f}",
            *(
                f"jev_{name}={nouls[name]:.3f}"
                for name in noul_names
            ),
        ]
        for name in missing_answers:
            reasons.append(f"jev_missing_answer:{name}")

        # Jev makes judgments; this code owns the final action. Only downgrade
        # an answer, never upgrade it. This keeps the Risk Gate in control and
        # makes each rule observable in the verdict reasons.
        if nouls["state_sufficient"] < 0.30:
            recommendation = "reject"
            size_multiplier = 0.0
            reasons.append("jev_state_insufficient")
        elif nouls["direction_supported"] < 0.30:
            recommendation = "reject"
            size_multiplier = 0.0
            reasons.append("jev_direction_unsupported")
        else:
            weak_checks = [
                name
                for name in ("regime_fit", "execution_fit", "risk_reward_ok")
                if nouls[name] < 0.30
            ]
            if weak_checks:
                reasons.extend(f"jev_weak:{name}" for name in weak_checks)
                if recommendation == "approve":
                    recommendation = "reduce"
                    size_multiplier = 0.5

        if quality_probability < 0.25:
            recommendation = "reject"
            size_multiplier = 0.0
            reasons.append("jev_quality_unusable")
        elif quality_probability < 0.45 and recommendation == "approve":
            recommendation = "reduce"
            size_multiplier = 0.5
            reasons.append("jev_quality_weak")

        if (
            recommendation == "approve"
            and choice_confidence < self.settings.min_confidence
        ):
            recommendation = "reduce"
            size_multiplier = 0.5
            reasons.append("jev_low_confidence")

        conflict: str | None = None
        if p_reject > 0.50 and recommendation != "reject":
            conflict = f"jev_choice_conflict:reject_p={p_reject:.2f}"
        elif p_approve < 0.50 and recommendation == "approve":
            conflict = f"jev_choice_conflict:approve_p={p_approve:.2f}"

        usage = data.get("usage")
        if not isinstance(usage, dict):
            usage = {}
        cost = usage.get("cost")
        if cost is not None:
            try:
                reasons.append(f"jev_cost_usd={float(cost):.6f}")
            except (TypeError, ValueError):
                pass

        signals: dict[str, Any] = {
            "approve_probability": p_approve,
            "reduce_probability": p_reduce,
            "reject_probability": p_reject,
            "accept_probability": accept_probability,
            "choice_confidence": choice_confidence,
            "quality_score": quality_score,
            "quality_probability": quality_probability,
            "quality_confidence": quality_confidence,
            **nouls,
            "usage": usage,
        }

        return JevVerdict(
            proposal_id=proposal.proposal_id,
            source="llm",
            probability=accept_probability,
            # Provider-declared likelihood is not a calibrated P(win) until
            # the OOS calibration protocol accepts it.
            score_semantics="provider_probability",
            confidence=choice_confidence,
            regime=context.regime,
            conflict=conflict,
            recommendation=recommendation,
            size_multiplier=size_multiplier,
            reasons=reasons,
            latency_ms=latency_ms,
            model=str(data.get("model") or self.settings.model),
            signals=signals,
        )

    def evaluate(
        self,
        proposal: TradeProposal,
        context: JevContext | None = None,
    ) -> JevVerdict | None:
        if not self.settings.api_key:
            self.last_error = "missing_api_key"
            return None
        if below_model_prefilter(proposal, self.settings.min_quality):
            self.last_error = "below_min_quality"
            return None

        ctx = context or JevContext()
        now = self._clock()
        if self._circuit_open():
            self.last_error = "circuit_open"
            return None

        key = self._cache_key(proposal, ctx)
        cached = self._cache.get(key)
        if cached is not None and now - cached[0] < self.settings.cache_ttl_sec:
            return cached[1]

        try:
            data, latency_ms = self._request(proposal, ctx)
            verdict = self._parse_response(data, proposal, ctx, latency_ms)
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
                data, latency_ms = self._request(proposal, ctx)
                verdict = self._parse_response(data, proposal, ctx, latency_ms)
            except Exception as retry_exc:
                self.last_error = f"{type(retry_exc).__name__}:{retry_exc}"
                self._record_failure()
                return None
        except Exception as exc:
            self.last_error = f"retryable:{type(exc).__name__}:{exc}"
            try:
                data, latency_ms = self._request(proposal, ctx)
                verdict = self._parse_response(data, proposal, ctx, latency_ms)
            except Exception as retry_exc:
                self.last_error = f"{type(retry_exc).__name__}:{retry_exc}"
                self._record_failure()
                return None

        self._record_success()
        self._cache[key] = (self._clock(), verdict)
        return verdict


# Backwards-compatible alias. Prefer ``JevClient`` in new code.
JevLLMClient = JevClient
