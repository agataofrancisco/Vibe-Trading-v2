from __future__ import annotations

from datetime import datetime

import pandas as pd
import pytest

from backend.agents.base import AgentContext, BaseAgent, build_proposal, last_bar_time
from backend.agents.pipeline_replay import (
    CostModel,
    _resolve_pipeline_trade,
    _run_cycle,
    _PortfolioState,
    replay_pipeline_walk_forward,
)
from backend.agents.snapshot import MarketSnapshot
from backend.domain.agent_models import AgentFeatures
from backend.domain.models import EngineConfig


class _FakeAgent(BaseAgent):
    """Deterministic agent used to drive the pipeline without fixture coupling."""

    timeframes = ("M15",)
    min_rr = 1.0

    def __init__(self, key: str = "scalper") -> None:
        super().__init__()
        self.key = key

    def analyze(self, context: AgentContext):
        frame = context.frame("M15")
        if frame is None or frame.empty:
            return None
        entry = float(frame.iloc[-1]["close"])
        return build_proposal(
            agent=self.key,
            symbol=context.symbol,
            timeframe="M15",
            direction="long",
            entry=entry,
            stop_loss=entry - 1.0,
            take_profit=entry + 2.0,
            confidence=1.0,
            quality_score=100.0,
            features=AgentFeatures(
                structure="bullish",
                atr_pct=0.5,
                session="london",
            ),
            bar_timestamp=last_bar_time(frame),
        )


def _rising_frame(periods: int = 240) -> pd.DataFrame:
    prices = [100.0 + 0.1 * index for index in range(periods)]
    return pd.DataFrame(
        {
            "open": prices,
            "high": [price + 0.05 for price in prices],
            "low": [price - 0.05 for price in prices],
            "close": prices,
            "volume": [1.0] * periods,
        },
        index=pd.date_range("2026-01-01", periods=periods, freq="15min", tz="UTC"),
    )


def _proposal(frame: pd.DataFrame):
    entry = float(frame.iloc[0]["close"])
    return build_proposal(
        agent="scalper",
        symbol="XAUUSD",
        timeframe="M15",
        direction="long",
        entry=entry,
        stop_loss=entry - 5.0,
        take_profit=entry + 5.0,
        confidence=1.0,
        quality_score=100.0,
        features=AgentFeatures(structure="bullish", atr_pct=0.5, session="london"),
        bar_timestamp=frame.index[0].to_pydatetime(),
    )


def test_cost_model_total_bps_and_cost_r() -> None:
    model = CostModel(spread_bps=1.0, commission_bps=0.5, slippage_bps=0.5)

    assert model.total_bps == pytest.approx(3.0)
    assert model.cost_r(entry=100.0, risk_distance=1.0) == pytest.approx(0.03)
    assert model.cost_r(entry=100.0, risk_distance=5.0) == pytest.approx(0.006)


def test_resolve_pipeline_trade_uses_adverse_stop_gap() -> None:
    frame = pd.DataFrame(
        {
            "open": [100.0, 94.0],
            "high": [100.0, 101.0],
            "low": [100.0, 93.0],
            "close": [100.0, 95.0],
            "volume": [1.0, 1.0],
        },
        index=pd.date_range("2026-01-01", periods=2, freq="15min", tz="UTC"),
    )

    exit_info = _resolve_pipeline_trade(
        _proposal(frame),
        frame,
        CostModel(),
    )

    assert exit_info is not None
    assert exit_info.exit_reason == "stop_loss"
    assert exit_info.exit_price == pytest.approx(94.0)
    assert exit_info.gross_r == pytest.approx(-1.2)
    assert exit_info.cost_r == pytest.approx(0.0)


def test_resolve_pipeline_trade_caps_target_and_charges_cost() -> None:
    frame = pd.DataFrame(
        {
            "open": [100.0, 110.0],
            "high": [100.0, 110.0],
            "low": [100.0, 100.0],
            "close": [100.0, 108.0],
            "volume": [1.0, 1.0],
        },
        index=pd.date_range("2026-01-01", periods=2, freq="15min", tz="UTC"),
    )

    exit_info = _resolve_pipeline_trade(
        _proposal(frame),
        frame,
        CostModel(spread_bps=10.0),
    )

    assert exit_info is not None
    assert exit_info.exit_reason == "take_profit"
    # Favourable gap is not credited: the fill is capped at the target.
    assert exit_info.exit_price == pytest.approx(105.0)
    assert exit_info.gross_r == pytest.approx(1.0)
    assert exit_info.cost_r == pytest.approx(100.0 * 10.0 / 10_000.0 / 5.0)
    assert exit_info.gross_r - exit_info.cost_r == pytest.approx(0.98)


def test_run_cycle_selects_at_most_one_proposal() -> None:
    frame = _rising_frame(20)
    snapshot = MarketSnapshot(symbol="XAUUSD", frames={"M15": frame})
    config = EngineConfig(multi_agent_enabled=True, kill_switch=False)
    state = _PortfolioState(equity=100_000.0, day_start_equity=100_000.0)

    outcome = _run_cycle(
        symbol="XAUUSD",
        snapshot=snapshot,
        config=config,
        now=last_bar_time(frame),
        spread_bps=1.0,
        state=state,
        agents=[_FakeAgent("scalper"), _FakeAgent("day_trader")],
        jev_mode="deterministic",
        jev_client=None,
        analyst_client=None,
    )

    assert len(outcome.proposals) == 2
    assert outcome.decision is not None
    assert outcome.decision.selected is not None
    assert outcome.decision.selected.agent == "day_trader"
    assert outcome.selected is not None
    assert outcome.selected.agent == "day_trader"


def test_pipeline_replay_is_deterministic_and_net_of_costs() -> None:
    frames = {"M15": _rising_frame()}
    config = EngineConfig(multi_agent_enabled=True, kill_switch=False)
    cost = CostModel(spread_bps=1.0, commission_bps=0.5, slippage_bps=0.5)

    first = replay_pipeline_walk_forward(
        "XAUUSD",
        frames,
        config,
        primary_timeframe="M15",
        folds=2,
        step=1,
        cost_model=cost,
        min_train_bars=100,
        min_test_bars=30,
        agents=[_FakeAgent("scalper")],
    )
    second = replay_pipeline_walk_forward(
        "XAUUSD",
        frames,
        config,
        primary_timeframe="M15",
        folds=2,
        step=1,
        cost_model=cost,
        min_train_bars=100,
        min_test_bars=30,
        agents=[_FakeAgent("scalper")],
    )

    assert first.metrics == second.metrics
    assert first.by_agent == second.by_agent
    assert [trade.to_dict() for trade in first.trades] == [
        trade.to_dict() for trade in second.trades
    ]
    assert first.trades
    for trade in first.trades:
        assert trade.net_r == pytest.approx(trade.gross_r - trade.cost_r)
        assert trade.cost_r > 0.0
        assert trade.size_multiplier > 0.0
    # One position at a time: entries never overlap.
    for previous, current in zip(first.trades, first.trades[1:]):
        assert previous.closed_at is not None and current.opened_at is not None
        assert previous.closed_at <= current.opened_at


def test_pipeline_risk_gate_rejects_wide_spread() -> None:
    frames = {"M15": _rising_frame()}
    config = EngineConfig(
        multi_agent_enabled=True,
        kill_switch=False,
        max_spread_bps=0.0,
    )

    result = replay_pipeline_walk_forward(
        "XAUUSD",
        frames,
        config,
        primary_timeframe="M15",
        folds=2,
        step=1,
        cost_model=CostModel(spread_bps=1.0),
        min_train_bars=100,
        min_test_bars=30,
        agents=[_FakeAgent("scalper")],
    )

    assert result.trades == []
    assert result.stats["risk_rejected"] > 0
    assert result.stats["risk_reasons"].get("reject:spread_too_wide", 0) > 0


def test_pipeline_orchestrator_rejects_low_jev_probability() -> None:
    frames = {"M15": _rising_frame()}
    config = EngineConfig(
        multi_agent_enabled=True,
        kill_switch=False,
        jev_min_probability=0.99,
        jev_cold_start_enabled=False,
    )

    result = replay_pipeline_walk_forward(
        "XAUUSD",
        frames,
        config,
        primary_timeframe="M15",
        folds=2,
        step=1,
        cost_model=CostModel(),
        min_train_bars=100,
        min_test_bars=30,
        agents=[_FakeAgent("scalper")],
    )

    assert result.trades == []
    assert result.stats["orchestrator_rejected"] > 0
    assert (
        result.stats["orchestrator_reasons"].get("below_jev_probability", 0) > 0
    )
