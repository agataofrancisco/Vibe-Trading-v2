from __future__ import annotations

from typing import Dict, List, Optional

from backend.domain.strategy_definition import (
    StrategyDefinition,
    compute_params_hash,
    compute_source_hash,
)
from backend.strategies.base import StrategyV2
from backend.strategies.deterministic import BreakoutStrategy, RsiReversalStrategy, SmaCrossStrategy


class RegisteredStrategy:
    """A strategy paired with its versioned definition and source hash.

    The source hash is computed from the strategy class source so that any
    material code change invalidates prior evidence and starts a new draft
    version.
    """

    def __init__(
        self,
        strategy: StrategyV2,
        definition: StrategyDefinition,
        source_hash: str,
    ) -> None:
        self.strategy = strategy
        self.definition = definition
        self.source_hash = source_hash
        self.parameters_hash = compute_params_hash(strategy.parameters)

    def __getattr__(self, name: str):
        # Callers written for StrategyV2 (runtime auditor, status API) access
        # .parameters / .info / .analyze directly: delegate to the strategy.
        if name == "strategy":  # avoid recursion before __init__ completes
            raise AttributeError(name)
        return getattr(self.strategy, name)

    @property
    def key(self) -> str:
        return self.strategy.key

    @property
    def version(self) -> str:
        return self.definition.version

    def matches_definition(self, definition: StrategyDefinition) -> bool:
        """Return True if this registration still matches the given definition."""
        return (
            self.definition.strategy_id == definition.strategy_id
            and self.definition.version == definition.version
            and self.source_hash == compute_source_hash(
                self._strategy_source()
            )
            and self.parameters_hash == compute_params_hash(definition.parameters)
        )

    def _strategy_source(self) -> str:
        import inspect

        return inspect.getsource(self.strategy.__class__)


_STRATEGIES: Dict[str, RegisteredStrategy] = {}

_DEFAULT_DEFINITIONS: Dict[str, StrategyDefinition] = {
    "sma_cross": StrategyDefinition(
        strategy_id="sma_cross",
        version="1.0.0",
        markets=["XAUUSD", "EURUSD", "GBPUSD"],
        timeframes=["M1", "M5", "M15", "H1", "H4", "D1", "W1"],
        sessions=["london", "ny"],
        parameters={"fast": 20, "slow": 50, "rr": 2.0},
        warmup_bars=100,
        required_conditions=["fast_ma > slow_ma"],
        trigger="fast SMA crosses above slow SMA on bar close",
        invalidation="fast SMA crosses below slow SMA",
        entry_construction="next bar open",
        stop_construction="entry - 1.5 * ATR(14)",
        target_construction="entry + 2.0 * ATR(14)",
        expiry_bars=None,
        cost_model={"spread_bps": 5, "commission_bps": 1, "slippage_bps": 2},
        conflict_policy="reject",
        reason_codes=["insufficient_warmup", "conflict_open_position"],
        tests=["test_sma_cross_m15", "test_sma_cross_h1"],
    ),
    "rsi_reversal": StrategyDefinition(
        strategy_id="rsi_reversal",
        version="1.0.0",
        markets=["XAUUSD", "EURUSD", "GBPUSD"],
        timeframes=["M5", "M15", "H1"],
        sessions=["london", "ny"],
        parameters={"length": 14, "lower": 30.0, "upper": 70.0, "rr": 1.8},
        warmup_bars=50,
        required_conditions=["rsi <= lower or rsi >= upper"],
        trigger="RSI crosses below lower (long) or above upper (short)",
        invalidation="RSI returns to neutral zone",
        entry_construction="next bar open",
        stop_construction="entry - 1.5 * ATR(14)",
        target_construction="entry + 1.8 * ATR(14)",
        expiry_bars=None,
        cost_model={"spread_bps": 5, "commission_bps": 1, "slippage_bps": 2},
        conflict_policy="reject",
        reason_codes=["insufficient_warmup", "conflict_open_position"],
        tests=["test_rsi_reversal_m5", "test_rsi_reversal_h1"],
    ),
    "breakout": StrategyDefinition(
        strategy_id="breakout",
        version="1.0.0",
        markets=["XAUUSD", "EURUSD", "GBPUSD"],
        timeframes=["M15", "H1", "H4"],
        sessions=["london", "ny"],
        parameters={"lookback": 20, "rr": 2.2},
        warmup_bars=30,
        required_conditions=["price breaks rolling range"],
        trigger="close above rolling high (long) or below rolling low (short)",
        invalidation="price re-enters rolling range",
        entry_construction="next bar open",
        stop_construction="entry - 1.5 * ATR(14)",
        target_construction="entry + 2.2 * ATR(14)",
        expiry_bars=None,
        cost_model={"spread_bps": 5, "commission_bps": 1, "slippage_bps": 2},
        conflict_policy="reject",
        reason_codes=["insufficient_warmup", "conflict_open_position"],
        tests=["test_breakout_m15", "test_breakout_h4"],
    ),
}

for strategy in (SmaCrossStrategy(), RsiReversalStrategy(), BreakoutStrategy()):
    definition = _DEFAULT_DEFINITIONS[strategy.key]
    # Hash the class SOURCE (not its name) so a material code change is
    # detected by RegisteredStrategy.matches_definition (adversarial T015).
    import inspect as _inspect

    source_hash = compute_source_hash(_inspect.getsource(strategy.__class__))
    _STRATEGIES[strategy.key] = RegisteredStrategy(strategy, definition, source_hash)


def list_strategies() -> List[RegisteredStrategy]:
    return list(_STRATEGIES.values())


def get_strategy(key: str) -> RegisteredStrategy:
    normalized = (key or "").strip().lower()
    if normalized not in _STRATEGIES:
        raise KeyError(f"Unknown V2 strategy '{key}'")
    return _STRATEGIES[normalized]


def get_strategy_definition(key: str) -> StrategyDefinition:
    """Return the versioned definition for a strategy."""
    return get_strategy(key).definition


def validate_strategy_definition(definition: StrategyDefinition) -> None:
    """Validate that a definition is complete and causal.

    Raises ValueError if any required field is missing or semantically invalid.
    """
    if not definition.strategy_id:
        raise ValueError("strategy_id is required.")
    if not definition.version:
        raise ValueError("version is required.")
    if not definition.timeframes:
        raise ValueError("at least one timeframe is required.")
    if not definition.trigger:
        raise ValueError("trigger is required.")
    if not definition.invalidation:
        raise ValueError("invalidation is required.")
    if not definition.entry_construction:
        raise ValueError("entry_construction is required.")
    if not definition.stop_construction:
        raise ValueError("stop_construction is required.")
    if not definition.target_construction:
        raise ValueError("target_construction is required.")
    if definition.warmup_bars < 0:
        raise ValueError("warmup_bars must be non-negative.")


__all__ = [
    "RegisteredStrategy",
    "list_strategies",
    "get_strategy",
    "get_strategy_definition",
    "validate_strategy_definition",
]
