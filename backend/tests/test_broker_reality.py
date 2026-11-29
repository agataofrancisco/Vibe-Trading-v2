from __future__ import annotations

import pytest
import pandas as pd

from backend.agents.base import build_proposal
from backend.agents.global_replay import GlobalReplayEngine
from backend.agents.pipeline_replay import CostModel
from backend.agents.replay_pipeline import ReplayPipelineDriver, _Intent, _OpenTrade
from backend.domain.agent_models import AgentFeatures, GlobalRiskDecision, JevVerdict
from backend.domain.models import EngineConfig
from backend.services.broker_reality import InstrumentReality, evaluate_entry_reality


def _fx(**overrides) -> InstrumentReality:
    values = {
        "symbol": "EURUSD",
        "account_currency": "USD",
        "quote_currency": "USD",
        "min_lots": 0.01,
        "step_lots": 0.01,
        "max_lots": 100.0,
        "protocol_volume_per_lot": 10_000_000.0,
        "cash_per_price_unit_per_lot": 100_000.0,
        "lot_size_units": 100_000.0,
        "conversion_rate_to_account": 1.0,
        "leverage": 100.0,
        "source": "fixture:ctrader",
        "version": "2026-11-29",
    }
    values.update(overrides)
    return InstrumentReality(**values)


def test_minimum_lot_exceeding_ten_cent_risk_is_rejected_without_rounding_up():
    decision = evaluate_entry_reality(
        reality=_fx(),
        direction="long",
        bid=1.0999,
        ask=1.1000,
        stop_loss=1.0980,
        take_profit=1.1040,
        risk_budget=0.10,
        free_margin=10.0,
    )

    assert decision.accepted is False
    assert decision.quantity_lots is None
    assert decision.details["minimum_loss_amount"] == pytest.approx(2.0)
    assert "VOLUME_BELOW_MINIMUM" in decision.reason_codes


def test_quantity_rounds_down_to_step_and_protocol_units_are_explicit():
    decision = evaluate_entry_reality(
        reality=_fx(min_lots=0.01, step_lots=0.01),
        direction="long",
        bid=1.0998,
        ask=1.1000,
        stop_loss=1.0990,
        take_profit=1.1030,
        risk_budget=2.60,
        free_margin=100.0,
    )

    assert decision.accepted is True
    assert decision.quantity_lots == pytest.approx(0.02)
    assert decision.protocol_volume == 200_000
    assert decision.risk_amount == pytest.approx(2.0)


def test_next_ask_recalculates_risk_and_can_make_order_impossible():
    at_plan = evaluate_entry_reality(
        reality=_fx(), direction="long", bid=1.0998, ask=1.1000,
        stop_loss=1.0990, take_profit=1.1030, risk_budget=1.2, free_margin=100.0,
    )
    after_gap = evaluate_entry_reality(
        reality=_fx(), direction="long", bid=1.1008, ask=1.1010,
        stop_loss=1.0990, take_profit=1.1030, risk_budget=1.2, free_margin=100.0,
    )

    assert at_plan.accepted is True
    assert after_gap.accepted is False
    assert "RISK_BUDGET_INSUFFICIENT" in after_gap.reason_codes


def test_account_conversion_and_margin_are_enforced():
    decision = evaluate_entry_reality(
        reality=_fx(
            account_currency="CHF",
            conversion_rate_to_account=0.8,
            leverage=20.0,
        ),
        direction="short",
        bid=1.1000,
        ask=1.1002,
        stop_loss=1.1010,
        take_profit=1.0970,
        risk_budget=10.0,
        free_margin=20.0,
    )

    assert decision.accepted is False
    assert decision.margin_required is not None
    assert decision.margin_required > 20.0
    assert decision.reason_codes == ("INSUFFICIENT_FREE_MARGIN",)


def test_round_trip_cost_reduces_net_rr_without_double_counting_spread():
    decision = evaluate_entry_reality(
        reality=_fx(), direction="long", bid=1.0998, ask=1.1000,
        stop_loss=1.0990, take_profit=1.1020, risk_budget=20.0,
        free_margin=1_000.0, round_trip_cost_per_lot=10.0, min_net_rr=1.9,
    )

    assert decision.net_rr is not None
    assert decision.net_rr < 1.9
    assert decision.reason_codes == ("NET_RR_BELOW_MINIMUM",)


def test_replay_uses_same_reality_contract_and_rejects_impossible_minimum():
    index = pd.date_range("2026-01-01", periods=8, freq="15min", tz="UTC")
    frame = pd.DataFrame(
        {
            "open": [1.1] * 8,
            "high": [1.101] * 8,
            "low": [1.099] * 8,
            "close": [1.1] * 8,
            "volume": [1.0] * 8,
        },
        index=index,
    )
    config = EngineConfig(
        risk_per_trade_pct=1.0,
        agent_enabled={"scalper": True},
        agent_min_quality={"scalper": 0.0},
        agent_min_confidence={"scalper": 0.0},
        agent_risk_budget_pct={"scalper": 1.0},
        agent_daily_risk_budget_pct={"scalper": 10.0},
        agent_max_trades_per_day={"scalper": 10},
        agent_max_concurrent={"scalper": 1},
        agent_max_consecutive_losses={"scalper": 5},
        max_drawdown_from_hwm_pct=100.0,
        daily_loss_limit_pct=50.0,
        jev_mode="deterministic",
        jev_min_probability=0.4,
        jev_learning_min_probability=0.4,
        jev_cold_start_enabled=True,
        kill_switch=False,
    )
    costs = CostModel(spread_bps=1.0)
    engine = GlobalReplayEngine(
        symbols=("EURUSD",), timeframes=("M15",), config=config,
        cost_model=costs, starting_equity=10.0, lookback_bars=0,
    )
    engine.load_data({"EURUSD": {"M15": frame}})
    driver = ReplayPipelineDriver(
        engine=engine,
        agents=[],
        config=config,
        cost_model=costs,
        starting_equity=10.0,
        instrument_realities={"EURUSD": _fx()},
        require_broker_reality=True,
        execution_latency_bars=1,
    )
    proposal = build_proposal(
        agent="scalper", symbol="EURUSD", timeframe="M15", direction="long",
        entry=1.1, stop_loss=1.08, take_profit=1.14, confidence=1.0,
        quality_score=100.0, features=AgentFeatures(structure="bullish"),
        bar_timestamp=index[0].to_pydatetime(),
    )
    driver._pending["EURUSD"] = [
        _Intent(
            key="fixture",
            proposal=proposal,
            verdict=JevVerdict(
                proposal_id=proposal.proposal_id,
                probability=1.0,
                confidence=1.0,
            ),
            risk=GlobalRiskDecision(approved=True, details={"final_risk": 0.1}),
            signal_at=index[0].to_pydatetime().replace(tzinfo=None),
            final_risk=0.1,
        )
    ]
    result = driver.run()

    assert result.trades == []
    assert result.cancelled_intents
    assert any(
        "broker_reality_rejected:VOLUME_BELOW_MINIMUM" in row["reason"]
        for row in result.cancelled_intents
    ), result.cancelled_intents
    rejected = next(
        row for row in result.cancelled_intents
        if "broker_reality_rejected:VOLUME_BELOW_MINIMUM" in row["reason"]
    )
    assert pd.Timestamp(rejected["time"]) >= index[1].tz_convert("UTC").tz_localize(None)
    assert result.metrics["execution_price_model"] == "synthetic_bid_ask_from_ohlc"
    assert result.metrics["ohlc_approximation"] is True
    assert result.metrics["execution_latency_bars"] == 1


def test_replay_rollover_cost_is_explicit_and_based_on_utc_date_boundaries():
    config = EngineConfig(kill_switch=False)
    costs = CostModel()
    engine = GlobalReplayEngine(
        symbols=("EURUSD",), timeframes=("M15",), config=config,
        cost_model=costs, starting_equity=1_000.0, lookback_bars=0,
    )
    driver = ReplayPipelineDriver(
        engine=engine, agents=[], config=config, cost_model=costs,
        starting_equity=1_000.0, swap_cost_per_lot_per_day=5.0,
    )
    proposal = build_proposal(
        agent="scalper", symbol="EURUSD", timeframe="M15", direction="long",
        entry=1.1, stop_loss=1.09, take_profit=1.12, confidence=1.0,
        quality_score=100.0, features=AgentFeatures(),
    )
    intent = _Intent(
        key="swap", proposal=proposal,
        verdict=JevVerdict(proposal_id=proposal.proposal_id, probability=1.0, confidence=1.0),
        risk=GlobalRiskDecision(approved=True, details={"final_risk": 10.0}),
        signal_at=pd.Timestamp("2026-01-01").to_pydatetime(), final_risk=10.0,
    )
    trade = _OpenTrade(
        intent=intent, entry=1.1, opened_at=pd.Timestamp("2026-01-01").to_pydatetime(),
        opened_index=0, size=10_000.0, quantity_lots=0.1,
        broker_reality_applied=True,
    )
    last = pd.DataFrame(
        {"open": [1.1], "high": [1.1], "low": [1.1], "close": [1.1]},
        index=pd.DatetimeIndex([pd.Timestamp("2026-01-03")]),
    )
    driver._last_bar["EURUSD"] = (0, last)

    assert driver._cost_currency(trade) == pytest.approx(1.0)
