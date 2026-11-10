from __future__ import annotations

from datetime import datetime

import pytest

from backend.agents.base import build_proposal
from backend.agents.execution_bridge import (
    agent_budget_quantity_cap,
    apply_size_multiplier,
    derived_watchlist_item,
    multi_agent_quantity,
    proposal_to_analysis,
)
from backend.domain.agent_models import (
    AgentFeatures,
    GlobalRiskDecision,
    OrchestratorDecision,
)
from backend.domain.models import EngineConfig, WatchlistItem


def _proposal(*, timeframe: str = "M1"):
    return build_proposal(
        agent="scalper",
        symbol="XAUUSD",
        timeframe=timeframe,
        direction="long",
        entry=2400.0,
        stop_loss=2395.0,
        take_profit=2410.0,
        confidence=0.8,
        quality_score=80.0,
        features=AgentFeatures(atr=1.2, ema_trend=1.0),
        bar_timestamp=datetime(2026, 1, 5, 8, 0),
        reasons=["sweep_low"],
    )


def test_proposal_to_analysis_keeps_real_timeframe_and_uses_multi_strategy() -> None:
    proposal = _proposal(timeframe="M1")
    decision = OrchestratorDecision(
        decision_id="dec_test",
        symbol="XAUUSD",
        selected=proposal,
        priority="scalper:M1",
    )
    risk = GlobalRiskDecision(
        approved=True,
        size_multiplier=0.5,
        details={"action": "reduce"},
        reasons=["reduce"],
    )

    analysis = proposal_to_analysis(proposal, risk=risk, decision=decision)

    assert analysis.symbol == "XAUUSD"
    assert analysis.timeframe == "M1"
    assert analysis.strategy == "multi_agent"
    assert analysis.signal == "long"
    assert analysis.entry_price == 2400.0
    assert analysis.stop_loss == 2395.0
    assert analysis.take_profit == 2410.0
    assert analysis.context["proposal_id"] == proposal.proposal_id
    assert analysis.context["agent"] == "scalper"
    assert analysis.context["agent_timeframe"] == "M1"
    assert analysis.context["decision_id"] == "dec_test"
    assert analysis.context["size_multiplier"] == 0.5
    assert "agent:scalper" in analysis.reasons


def test_derived_watchlist_item_uses_multi_key_and_preserves_row_fields() -> None:
    item = WatchlistItem(
        symbol="XAUUSD",
        timeframe="M5",
        strategy="multi_agent",
        enabled=True,
        trading_enabled=False,
        venue="ctrader",
        lot_size=0.1,
        params={"spread_bps": 1.5},
    )

    derived = derived_watchlist_item(item)

    assert derived.timeframe == "MULTI"
    assert derived.strategy == "multi_agent"
    assert derived.symbol == "XAUUSD"
    assert derived.trading_enabled is False
    assert derived.lot_size == 0.1
    assert derived.params["spread_bps"] == 1.5
    assert derived.params["source_timeframe"] == "M5"


def test_size_multiplier_and_agent_budget_cap() -> None:
    config = EngineConfig(multi_agent_enabled=True, kill_switch=False)
    approved = GlobalRiskDecision(
        approved=True,
        size_multiplier=0.5,
        details={"action": "reduce"},
    )
    rejected = GlobalRiskDecision(
        approved=False,
        size_multiplier=0.0,
        details={"action": "reject"},
    )

    assert apply_size_multiplier(10.0, approved) == pytest.approx(5.0)
    assert apply_size_multiplier(10.0, rejected) == 0.0
    assert apply_size_multiplier(10.0, None) == 10.0

    # scalper budget is 0.5% of 100k = 500; at 5/unit the cap is 100 lots.
    assert (
        agent_budget_quantity_cap(
            150.0,
            config=config,
            agent="scalper",
            equity=100_000.0,
            risk_per_unit=5.0,
        )
        == pytest.approx(100.0)
    )
    assert (
        agent_budget_quantity_cap(
            50.0,
            config=config,
            agent="scalper",
            equity=100_000.0,
            risk_per_unit=5.0,
        )
        == pytest.approx(50.0)
    )

    assert (
        multi_agent_quantity(
            200.0,
            config=config,
            agent="scalper",
            equity=100_000.0,
            risk_per_unit=5.0,
            risk=approved,
        )
        == pytest.approx(100.0)
    )
    assert (
        multi_agent_quantity(
            10.0,
            config=config,
            agent="scalper",
            equity=100_000.0,
            risk_per_unit=5.0,
            risk=rejected,
        )
        == 0.0
    )
