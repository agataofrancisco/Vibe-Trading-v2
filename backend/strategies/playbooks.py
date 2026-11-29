from __future__ import annotations

"""Canonical playbook catalogue consumed by runtime and evidence replay."""

from backend.strategies.contract import (
    PlaybookContract,
    StrategyParameterSet,
    get_playbook,
    register_playbook,
    require_playbook,
)


def _contract(
    strategy_id: str,
    *,
    timeframes: list[str],
    trigger: str,
    stop: str,
    target: str,
    expiry: int | None,
    params: dict,
) -> PlaybookContract:
    return PlaybookContract(
        strategy_id=strategy_id,
        version="1.0.0",
        markets=["XAUUSD", "EURUSD", "GBPUSD"],
        timeframes=timeframes,
        sessions=["london", "ny"],
        warmup_bars=100,
        parameters=StrategyParameterSet(
            strategy_id=strategy_id,
            version="1.0.0",
            params=params,
        ),
        state_machine={
            "states": ["PATTERN", "SETUP", "SIGNAL", "INTENT", "POSITION", "CLOSED"],
            "terminal": ["EXPIRED", "INVALIDATED", "CLOSED"],
        },
        trigger=trigger,
        entry_formula="last closed trigger-bar close; execute only at next Bid/Ask quote",
        stop_formula=stop,
        target_formula=target,
        expiry_bars=expiry,
        invalidation=["causal inputs unavailable", "protective levels invalid", "setup expired"],
        cost_model={"source": "broker_reality", "spread": "bid_ask", "ohlc": "approximation"},
        reason_codes=["NO_MATCH", "INVALID_LEVELS", "EXPIRED", "DUPLICATE_SETUP"],
        fixtures={"positive": [], "negative": [], "edge": []},
    )


_DEFAULTS = (
    _contract(
        "scalper_price_action",
        timeframes=["M1", "M5", "M15"],
        trigger="closed-bar liquidity sweep/rejection vote during London or New York",
        stop="sweep/rejection extreme minus/plus 0.25 ATR",
        target="prior opposing level when valid, otherwise 2R",
        expiry=3,
        params={"target_r": 2.0},
    ),
    _contract(
        "day_trader",
        timeframes=["M15", "H1", "H4"],
        trigger="H1/H4 aligned direction plus PO3, BOS, FVG or one coherent chart pattern",
        stop="selected setup anchor and trigger extreme minus/plus 0.25 ATR",
        target="selected pattern/opposing level when 2R-4R, otherwise 2.5R",
        expiry=8,
        params={"target_r": 2.5},
    ),
    _contract(
        "swing",
        timeframes=["H4", "D1", "W1"],
        trigger="D1 EMA trend with H4 causal pullback and optional PO3 confirmation",
        stop="H4 pullback/structure anchor plus ATR buffer",
        target="weekly opposing level when 3R-5R, otherwise configured R target",
        expiry=12,
        params={"target_r": 3.0},
    ),
    _contract(
        "ict_po3",
        timeframes=["M15"],
        trigger="versioned accumulation, sweep, reclaim, displacement, structure shift and retest state machine",
        stop="sweep extreme plus max(0.1 ATR, spread)",
        target="2.5R capped by an opposing level only when net RR remains valid",
        expiry=8,
        params={"state_machine": "Po3StateMachine", "variant": "retest"},
    ),
    _contract(
        "trend_pullback",
        timeframes=["H4", "D1", "W1"],
        trigger="existing SwingAgent D1 trend and H4 pullback detector; research candidate only",
        stop="existing H4 pullback/structure anchor plus ATR buffer",
        target="existing weekly opposing level or 3R target",
        expiry=12,
        params={"implementation": "SwingAgent", "promotion": "research_only"},
    ),
    _contract(
        "breakout",
        timeframes=["M15", "H1", "H4"],
        trigger="existing BreakoutStrategy close beyond prior rolling range",
        stop="existing one ATR from entry",
        target="existing 2.2 ATR reward",
        expiry=3,
        params={"implementation": "BreakoutStrategy", "promotion": "research_only"},
    ),
    _contract(
        "mean_reversion",
        timeframes=["M5", "M15", "H1"],
        trigger="existing RsiReversalStrategy threshold condition",
        stop="existing one ATR from entry",
        target="existing 1.8 ATR reward",
        expiry=3,
        params={"implementation": "RsiReversalStrategy", "promotion": "research_only"},
    ),
)

for _playbook in _DEFAULTS:
    if get_playbook(_playbook.strategy_id) is None:
        register_playbook(_playbook)


def require_registered_playbook(strategy_id: str, version: str | None) -> PlaybookContract:
    contract = require_playbook(strategy_id)
    if version is None or contract.version != version:
        raise KeyError(
            f"PLAYBOOK_VERSION_MISMATCH: {strategy_id}@{version or 'missing'}; "
            f"expected {contract.version}"
        )
    return contract


__all__ = ["require_registered_playbook"]
