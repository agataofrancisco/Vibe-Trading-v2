"""Reproducible, research-only discovery of FX strategy candidates.

This module implements the contract in ``discover-forex-algo-strategies``.  It
is intentionally independent from broker order submission: discovery produces
evidence and an explicit decision, never an order or a promotion.

The important safety property is that the shortlist and the frozen experiment
plan are data structures created *before* a backtest evaluator is called.
"""

from __future__ import annotations

import hashlib
import json
import math
from dataclasses import asdict, dataclass, field
from datetime import datetime
from typing import Any, Callable, Iterable, Mapping, Sequence

MAX_PAIRS = 4
MAX_RULES = 3
MAX_HORIZONS = 2
MAX_CELLS = MAX_PAIRS * MAX_RULES * MAX_HORIZONS
DISCOVERY_OUTCOME = {"NO_WINNER", "INSUFFICIENT_EVIDENCE", "NOT_TESTABLE", "CANDIDATE"}


def _hash(value: Any) -> str:
    payload = json.dumps(value, sort_keys=True, default=str, separators=(",", ":"))
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


@dataclass(frozen=True)
class FxPairCandidate:
    symbol: str
    broker_available: bool
    history_bars: Mapping[str, int] = field(default_factory=dict)
    verified_costs: bool = False
    minimum_lots: float | None = None
    lot_step: float | None = None
    quote_currency: str | None = None
    conversion_ready: bool = False
    rationale: str = ""
    not_testable_reason: str | None = None

    @property
    def testable(self) -> bool:
        return bool(
            self.broker_available
            and self.verified_costs
            and self.history_bars
            and self.minimum_lots is not None
            and self.lot_step is not None
            and self.conversion_ready
            and not self.not_testable_reason
        )


@dataclass(frozen=True)
class StrategyRule:
    rule_id: str
    family: str
    indicators: tuple[str, ...]
    signal_formula: str
    entry: str
    stop: str
    exit: str
    invalidation: str
    horizons: tuple[str, ...]
    hypothesis: str
    version: str = "1"

    def __post_init__(self) -> None:
        if not self.rule_id or not self.signal_formula or not self.entry or not self.stop or not self.exit:
            raise ValueError("a strategy rule needs causal signal, entry, stop and exit definitions")
        if len(self.horizons) == 0 or len(self.horizons) > MAX_HORIZONS:
            raise ValueError(f"a rule must define between 1 and {MAX_HORIZONS} horizons")

    @property
    def hypothesis_id(self) -> str:
        return f"{self.rule_id}@{self.version}"


@dataclass(frozen=True)
class Shortlist:
    universe: tuple[FxPairCandidate, ...]
    selected: tuple[FxPairCandidate, ...]
    excluded: tuple[FxPairCandidate, ...]
    criteria: tuple[str, ...]
    frozen_before_pnl: bool = True

    def __post_init__(self) -> None:
        if len(self.selected) > MAX_PAIRS:
            raise ValueError(f"shortlist cannot contain more than {MAX_PAIRS} pairs")
        if not self.frozen_before_pnl:
            raise ValueError("shortlist must be frozen before PnL evaluation")


@dataclass(frozen=True)
class DiscoveryPlan:
    shortlist: Shortlist
    rules: tuple[StrategyRule, ...]
    common_period: tuple[datetime, datetime] | None
    design_period: tuple[datetime, datetime] | None
    validation_period: tuple[datetime, datetime] | None
    holdout_period: tuple[datetime, datetime] | None
    risk_policy: Mapping[str, Any]
    plan_hash: str
    research_only: bool = True

    @property
    def cells(self) -> tuple[tuple[str, str, str], ...]:
        return tuple(
            (pair.symbol, rule.rule_id, horizon)
            for pair in self.shortlist.selected
            for rule in self.rules
            for horizon in rule.horizons
        )


@dataclass(frozen=True)
class DataSnapshot:
    symbol: str
    timeframe: str
    source: str
    start: datetime | None
    end: datetime | None
    bars: int
    gaps: int
    timezone: str
    bid_ask_available: bool
    approximation: str | None
    content_hash: str
    read_only: bool = True


@dataclass(frozen=True)
class CostManifest:
    spread: float
    commission: float
    slippage: float
    swap: float
    stress_multiplier: float = 1.5

    def __post_init__(self) -> None:
        if min(self.spread, self.commission, self.slippage, self.swap) < 0 or self.stress_multiplier < 1:
            raise ValueError("costs must be non-negative and stress_multiplier must be >= 1")

    @property
    def base_total(self) -> float:
        return self.spread + self.commission + self.slippage + self.swap

    @property
    def stress_total(self) -> float:
        return self.base_total * self.stress_multiplier


@dataclass(frozen=True)
class CellResult:
    symbol: str
    rule_id: str
    horizon: str
    status: str
    gross_pnl: float = 0.0
    net_pnl: float = 0.0
    stress_net_pnl: float = 0.0
    net_r: float = 0.0
    drawdown_pct: float | None = None
    trades: int = 0
    open_pnl: float = 0.0
    rejected: int = 0
    rejection_reasons: Mapping[str, int] = field(default_factory=dict)
    no_trade_baseline: float = 0.0
    random_baseline: float | None = None
    error: str | None = None
    executability: str | None = None


@dataclass(frozen=True)
class Executability:
    status: str
    reason: str
    minimum_lots: float | None
    estimated_margin: float | None
    risk_amount: float | None
    account_balance: float = 10.0


@dataclass(frozen=True)
class DiscoveryReport:
    plan_hash: str
    cells: tuple[CellResult, ...]
    conclusion: str
    selected_candidate: tuple[str, str, str] | None = None
    holdout_opened: bool = False
    research_only: bool = True


class HoldoutGate:
    """In-memory guard for the single opening of a frozen holdout.

    Persisting the event belongs to the existing :mod:`trial_ledger`; this
    small guard is useful to orchestrators before they dispatch an evaluator
    and makes accidental second reads fail closed in the same process.
    """

    def __init__(self) -> None:
        self._opened: dict[str, tuple[str, str, str]] = {}

    def open(self, plan: DiscoveryPlan, candidate: tuple[str, str, str]) -> None:
        if candidate not in plan.cells:
            raise ValueError("holdout candidate is not one of the frozen plan cells")
        previous = self._opened.get(plan.plan_hash)
        if previous is not None:
            raise RuntimeError(
                f"holdout for plan {plan.plan_hash} has already been opened for {previous}; "
                "create a new plan version for another candidate"
            )
        self._opened[plan.plan_hash] = candidate

    def opened_for(self, plan: DiscoveryPlan) -> tuple[str, str, str] | None:
        return self._opened.get(plan.plan_hash)


def form_shortlist(
    universe: Sequence[FxPairCandidate],
    *,
    max_pairs: int = MAX_PAIRS,
    criteria: Sequence[str] = (
        "verifiable broker history and costs",
        "common-period coverage",
        "minimum volume and conversion metadata",
        "session/currency diversity",
    ),
) -> Shortlist:
    """Freeze a data/cost-based shortlist without inspecting local PnL.

    Ordering is the supplied inventory order, never a performance ranking.
    Non-testable pairs are retained in ``excluded`` with their reason.
    """
    if not 1 <= max_pairs <= MAX_PAIRS:
        raise ValueError(f"max_pairs must be between 1 and {MAX_PAIRS}")
    items = tuple(universe)
    selected = tuple(pair for pair in items if pair.testable)[:max_pairs]
    selected_names = {pair.symbol for pair in selected}
    excluded = tuple(pair for pair in items if pair.symbol not in selected_names)
    return Shortlist(items, selected, excluded, tuple(criteria))


def freeze_plan(
    shortlist: Shortlist,
    rules: Sequence[StrategyRule],
    *,
    common_period: tuple[datetime, datetime] | None = None,
    design_period: tuple[datetime, datetime] | None = None,
    validation_period: tuple[datetime, datetime] | None = None,
    holdout_period: tuple[datetime, datetime] | None = None,
    risk_policy: Mapping[str, Any] | None = None,
) -> DiscoveryPlan:
    """Freeze the first small comparable experiment before evaluation."""
    frozen_rules = tuple(rules)
    if not frozen_rules or len(frozen_rules) > MAX_RULES:
        raise ValueError(f"plan must contain between 1 and {MAX_RULES} rules")
    if len(shortlist.selected) * sum(len(rule.horizons) for rule in frozen_rules) > MAX_CELLS:
        raise ValueError(f"plan cannot exceed {MAX_CELLS} pair/rule/horizon cells")
    if not shortlist.selected:
        raise ValueError("cannot freeze a plan without a testable pair")
    identity = {
        "pairs": [pair.symbol for pair in shortlist.selected],
        "rules": [asdict(rule) for rule in frozen_rules],
        "periods": [common_period, design_period, validation_period, holdout_period],
        "risk_policy": dict(risk_policy or {}),
    }
    return DiscoveryPlan(
        shortlist, frozen_rules, common_period, design_period, validation_period, holdout_period,
        dict(risk_policy or {}), _hash(identity)[:24],
    )


def snapshot_bars(
    symbol: str,
    timeframe: str,
    rows: Iterable[Mapping[str, Any]],
    *,
    source: str,
    timezone: str = "UTC",
    bid_ask_available: bool = False,
    approximation: str | None = "OHLC approximation; bid/ask unavailable",
    gaps: int | None = None,
) -> DataSnapshot:
    """Create a deterministic read-only manifest for a bar snapshot."""
    material = [dict(row) for row in rows]
    timestamps = [row.get("timestamp") for row in material if row.get("timestamp") is not None]
    parsed = sorted(str(item) for item in timestamps)
    return DataSnapshot(
        symbol, timeframe, source,
        datetime.fromisoformat(parsed[0].replace("Z", "+00:00")) if parsed else None,
        datetime.fromisoformat(parsed[-1].replace("Z", "+00:00")) if parsed else None,
        len(material), max(0, int(gaps if gaps is not None else len(material) - len(set(parsed)))), timezone,
        bid_ask_available, None if bid_ask_available else approximation,
        _hash(material),
    )


def assess_executability(
    *,
    minimum_lots: float | None,
    lot_step: float | None,
    estimated_margin: float | None,
    stop_risk: float | None,
    account_balance: float = 10.0,
) -> Executability:
    """Assess the small account separately from signal performance."""
    if account_balance <= 0:
        raise ValueError("account_balance must be positive")
    if minimum_lots is None or lot_step is None:
        return Executability(
            "NOT_EXECUTABLE", "missing verified minimum volume/step", minimum_lots,
            estimated_margin, stop_risk, account_balance,
        )
    if minimum_lots <= 0 or lot_step <= 0:
        return Executability(
            "NOT_EXECUTABLE", "invalid broker volume contract", minimum_lots,
            estimated_margin, stop_risk, account_balance,
        )
    if estimated_margin is None or stop_risk is None:
        return Executability(
            "NOT_EXECUTABLE", "margin or stop risk is not valued in account currency", minimum_lots,
            estimated_margin, stop_risk, account_balance,
        )
    if estimated_margin > account_balance:
        return Executability(
            "NOT_EXECUTABLE", "minimum lot margin exceeds account balance", minimum_lots,
            estimated_margin, stop_risk, account_balance,
        )
    if stop_risk > account_balance:
        return Executability(
            "NOT_EXECUTABLE", "minimum lot stop risk exceeds account balance", minimum_lots,
            estimated_margin, stop_risk, account_balance,
        )
    return Executability(
        "EXECUTABLE", "minimum volume, margin and risk fit the account", minimum_lots,
        estimated_margin, stop_risk, account_balance,
    )


def run_comparison_matrix(
    plan: DiscoveryPlan,
    evaluator: Callable[[str, str, str], Mapping[str, Any]],
    *,
    cost_manifests: Mapping[str, CostManifest] | None = None,
    executability: Mapping[tuple[str, str, str], Executability] | None = None,
) -> tuple[CellResult, ...]:
    """Evaluate every frozen cell, recording errors instead of dropping them.

    The evaluator is expected to return ``gross_pnl``, ``net_pnl``, optional
    ``stress_net_pnl``, ``net_r``, ``drawdown_pct`` and ``trades``.  It may
    also return the explicitly paired ``random_baseline`` and rejection data.
    """
    results: list[CellResult] = []
    for symbol, rule_id, horizon in plan.cells:
        key = (symbol, rule_id, horizon)
        try:
            raw = dict(evaluator(*key))
            cost = (cost_manifests or {}).get(symbol)
            if cost and "stress_net_pnl" not in raw and "gross_pnl" in raw:
                raw["stress_net_pnl"] = float(raw["gross_pnl"]) - cost.stress_total * float(raw.get("trades", 0))
            result = CellResult(symbol=symbol, rule_id=rule_id, horizon=horizon, status="ok", **{
                name: raw[name] for name in CellResult.__dataclass_fields__
                if name not in {"symbol", "rule_id", "horizon", "status", "executability"} and name in raw
            })
        except Exception as exc:  # every attempted cell remains visible
            result = CellResult(symbol, rule_id, horizon, "error", error=f"{type(exc).__name__}: {exc}")
        if executability and key in executability:
            result = CellResult(**{**asdict(result), "executability": executability[key].status})
        results.append(result)
    return tuple(results)


def select_validation_candidate(cells: Sequence[CellResult], *, min_trades: int = 30) -> tuple[str, str, str] | None:
    """Select only a net, sufficiently sampled validation result."""
    eligible = [
        cell for cell in cells
        if cell.status == "ok" and cell.trades >= min_trades and cell.net_pnl > cell.no_trade_baseline
        and cell.net_pnl > (cell.random_baseline if cell.random_baseline is not None else -math.inf)
    ]
    if not eligible:
        return None
    winner = max(eligible, key=lambda cell: (cell.net_r, -(cell.drawdown_pct or math.inf), cell.trades))
    return winner.symbol, winner.rule_id, winner.horizon


def conclude(cells: Sequence[CellResult], candidate: tuple[str, str, str] | None) -> str:
    if not cells or all(cell.status == "error" for cell in cells):
        return "NOT_TESTABLE"
    if candidate is None:
        return "INSUFFICIENT_EVIDENCE" if any(cell.trades == 0 for cell in cells) else "NO_WINNER"
    return "CANDIDATE"


__all__ = [
    "MAX_CELLS", "MAX_HORIZONS", "MAX_PAIRS", "MAX_RULES", "CellResult", "CostManifest",
    "DataSnapshot", "DiscoveryPlan", "DiscoveryReport", "Executability", "FxPairCandidate",
    "HoldoutGate", "Shortlist", "StrategyRule", "assess_executability", "conclude", "form_shortlist",
    "freeze_plan", "run_comparison_matrix", "select_validation_candidate", "snapshot_bars",
]
