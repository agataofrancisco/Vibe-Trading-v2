"""Kernel walk-forward and run_agent_replay (single-replay-kernel).

Ported from the legacy ``test_agent_pipeline_replay.py`` when ``pipeline_replay``
was removed: the same guarantees, now asserted on the one replay kernel.
"""

from __future__ import annotations

import pandas as pd
import pytest

from backend.agents.agent_replay import run_agent_replay
from backend.agents.base import AgentContext, BaseAgent, build_proposal, last_bar_time
from backend.agents.replay_state import CostModel
from backend.domain.agent_models import AgentFeatures
from backend.domain.models import EngineConfig
from backend.research.family_report import family_report
from backend.research.kernel_walk_forward import walk_forward_on_kernel
from backend.research.trial_ledger import TrialLedger
from backend.services.broker_reality import InstrumentReality
from backend.strategies.contract import PlaybookContract, StrategyParameterSet, register_playbook

_SCALEP_PLAYBOOK = PlaybookContract(
    strategy_id="scalper",
    version="1.0.0",
    markets=["XAUUSD"],
    timeframes=["M15"],
    sessions=["london"],
    warmup_bars=20,
    parameters=StrategyParameterSet(
        strategy_id="scalper",
        version="1.0.0",
        params={"min_rr": 1.0, "atr_pct": 0.5},
        rationale="test fixture",
    ),
    state_machine={},
    trigger="test_trigger",
    entry_formula="close",
    stop_formula="close - 1.0",
    target_formula="close + 2.0",
    expiry_bars=None,
    invalidation=[],
    cost_model={"spread_bps": 1.0, "commission_bps": 0.5, "slippage_bps": 0.5},
    reason_codes=[],
    fixtures={},
)
register_playbook(_SCALEP_PLAYBOOK)


class _FakeAgent(BaseAgent):
    timeframes = ("M15",)
    min_rr = 1.0
    key = "scalper"

    def analyze(self, context: AgentContext):
        frame = context.frame("M15")
        if frame is None or frame.empty:
            return None
        entry = float(frame.iloc[-1]["close"])
        return build_proposal(
            agent=self.key, symbol=context.symbol, timeframe="M15", direction="long", entry=entry,
            stop_loss=entry - 1.0, take_profit=entry + 2.0, confidence=1.0, quality_score=100.0,
            features=AgentFeatures(structure="bullish", atr_pct=0.5, session="london"),
            bar_timestamp=last_bar_time(frame),
            strategy_id="scalper",
            strategy_version="1.0.0",
        )


def _rising_frame(periods: int = 240) -> pd.DataFrame:
    prices = [100.0 + 0.1 * i for i in range(periods)]
    return pd.DataFrame(
        {"open": prices, "high": [p + 0.05 for p in prices], "low": [p - 0.05 for p in prices],
         "close": prices, "volume": [1.0] * periods},
        index=pd.date_range("2026-01-01", periods=periods, freq="15min"),
    )


def _replay(config: EngineConfig, cost: CostModel):
    return run_agent_replay(
        {"XAUUSD": {"M15": _rising_frame()}}, config=config, agents=[_FakeAgent()], cost_model=cost,
        primary_timeframe="M15", lookback=100,
    )


def test_cost_model_total_bps_cost_r_and_scaling():
    model = CostModel(spread_bps=1.0, commission_bps=0.5, slippage_bps=0.5)
    assert model.total_bps == pytest.approx(3.0)
    assert model.cost_r(entry=100.0, risk_distance=1.0) == pytest.approx(0.03)
    assert model.scaled(2.0).total_bps == pytest.approx(6.0)


def test_kernel_replay_is_deterministic_and_net_of_costs():
    config = EngineConfig(multi_agent_enabled=True, kill_switch=False)
    cost = CostModel(spread_bps=1.0, commission_bps=0.5, slippage_bps=0.5)
    first, second = _replay(config, cost), _replay(config, cost)
    assert first.metrics == second.metrics
    assert [vars(t) for t in first.trades] == [vars(t) for t in second.trades]
    closed = [t for t in first.trades if t.closed_at is not None]
    assert closed
    for trade in closed:
        assert trade.net_r == pytest.approx(trade.gross_r - trade.cost_r)
        assert trade.cost_r > 0.0
        # signal at the bar close, entry at the NEXT bar's open price (never the signal close)
        assert trade.opened_at >= trade.signal_at
        assert trade.entry != pytest.approx(trade.planned_entry)
        assert trade.entry == pytest.approx(float(_rising_frame().loc[pd.Timestamp(trade.opened_at), "open"]))


def test_kernel_risk_gate_rejects_wide_spread():
    config = EngineConfig(multi_agent_enabled=True, kill_switch=False, max_spread_bps=0.0)
    result = _replay(config, CostModel(spread_bps=1.0))
    assert result.trades == []
    assert any("spread_too_wide" in " ".join(d["reasons"]) for d in result.decisions)


def test_kernel_orchestrator_rejects_low_jev_probability():
    config = EngineConfig(
        multi_agent_enabled=True, kill_switch=False, jev_min_probability=0.99, jev_cold_start_enabled=False
    )
    result = _replay(config, CostModel())
    assert result.trades == []
    assert result.metrics["orchestrator_reasons"].get("below_jev_probability", 0) > 0
    assert result.metrics["orchestrator_rejected"] == len(result.orchestrator_rejections) > 0


def test_ten_dollar_replay_rejects_minimum_lot_above_risk_budget():
    reality = InstrumentReality(
        symbol="XAUUSD", account_currency="USD", quote_currency="USD",
        min_lots=0.01, step_lots=0.01, max_lots=100.0,
        protocol_volume_per_lot=10_000_000.0,
        cash_per_price_unit_per_lot=100_000.0, lot_size_units=100_000.0,
        conversion_rate_to_account=1.0, leverage=100.0,
        source="fixture:ctrader", version="test",
    )
    result = run_agent_replay(
        {"XAUUSD": {"M15": _rising_frame()}},
        config=EngineConfig(multi_agent_enabled=True, kill_switch=False),
        agents=[_FakeAgent()], cost_model=CostModel(spread_bps=1.0),
        starting_equity=10.0, primary_timeframe="M15", lookback=100,
        instrument_realities={"XAUUSD": reality}, require_broker_reality=True,
    )
    assert result.metrics["trades"] == 0
    assert any("VOLUME_BELOW_MINIMUM" in row["reason"] for row in result.cancelled_intents)
    assert len(result.cancelled_intents) > 1  # rejected fills release the daily quota


@pytest.mark.parametrize("utc_aware", [False, True])
def test_walk_forward_on_kernel_is_one_recorded_trial(tmp_path, utc_aware):
    ledger = TrialLedger(tmp_path)
    frame = _rising_frame()
    if utc_aware:
        frame.index = frame.index.tz_localize("UTC")
    payload, trial = walk_forward_on_kernel(
        "XAUUSD", {"M15": frame}, EngineConfig(multi_agent_enabled=True, kill_switch=False),
        agents_factory=lambda: [_FakeAgent()], primary_timeframe="M15", folds=2,
        cost_model=CostModel(spread_bps=1.0), ledger=ledger, family_id="exploratory:pipeline:scalper:m15",
        lookback=100, min_train_bars=100, min_test_bars=30,
    )
    assert trial.status == "ok" and trial.origin == "script"
    assert len(payload["folds"]) == 2
    assert payload["resolved_trades"] == sum(f["trades"] for f in payload["folds"])
    assert payload["realized_equity"] + payload["equity_metrics"]["unrealized_pnl"] == pytest.approx(
        payload["ending_equity"]
    )
    assert family_report(ledger, "exploratory:pipeline:scalper:m15")["n_trials"] == 1
    first_test = pd.Timestamp(payload["folds"][0]["test_start"])
    if first_test.tzinfo is not None:
        first_test = first_test.tz_convert("UTC").tz_localize(None)
    assert all(pd.Timestamp(t["closed_at"]) > first_test for t in payload["trades"])
