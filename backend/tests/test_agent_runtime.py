from __future__ import annotations

from datetime import datetime

from backend.agents.base import build_proposal
from backend.agents.runtime import _jev_context_for_proposal, run_multi_agent_cycle
from backend.agents.snapshot import MarketSnapshot
from backend.domain.agent_models import AgentFeatures
from backend.domain.models import EngineConfig
from backend.storage.agent_repositories import update_agent_proposal_status


class _FakeScalper:
    key = "scalper"
    timeframes = ("M1", "M5", "M15")

    def __init__(self, proposal):
        self.proposal = proposal

    def analyze(self, context):
        return self.proposal


def _proposal():
    return build_proposal(
        agent="scalper",
        symbol="XAUUSD",
        timeframe="M1",
        direction="long",
        entry=2400.0,
        stop_loss=2395.0,
        take_profit=2410.0,
        confidence=0.8,
        quality_score=80.0,
        features=AgentFeatures(atr=1.2, ema_trend=1.0),
        bar_timestamp=datetime(2026, 1, 5, 8, 0),
    )


def test_runtime_deduplicates_an_already_executed_proposal() -> None:
    proposal = _proposal()
    agent = _FakeScalper(proposal)
    config = EngineConfig(multi_agent_enabled=True, kill_switch=False)
    snapshot = MarketSnapshot(symbol="XAUUSD")

    first = run_multi_agent_cycle(
        "XAUUSD",
        config,
        snapshot=snapshot,
        agents=[agent],
        spread_bps=1.0,
        equity=100_000.0,
        positions=[],
        now=datetime(2026, 1, 5, 8, 1),
    )

    assert first.analysis is not None
    assert first.risk is not None
    assert first.risk.approved is True
    assert first.summary.startswith("selected:")
    assert first.analysis.timeframe == "M1"
    assert first.analysis.strategy == "multi_agent"

    update_agent_proposal_status(proposal.proposal_id, "executed")

    second = run_multi_agent_cycle(
        "XAUUSD",
        config,
        snapshot=snapshot,
        agents=[agent],
        spread_bps=1.0,
        equity=100_000.0,
        positions=[],
        now=datetime(2026, 1, 5, 8, 1),
    )

    assert second.summary == "duplicate_proposal"
    assert second.analysis is None
    assert second.action_taken is False


def test_runtime_builds_price_free_jev_context_from_available_features() -> None:
    proposal = _proposal().model_copy(
        update={
            "features": AgentFeatures(
                atr=1.2,
                atr_pct=0.5,
                structure="bullish",
                session="london",
            )
        }
    )
    context = _jev_context_for_proposal(
        proposal,
        config=EngineConfig(max_spread_bps=8.0),
        spread_bps=2.0,
    )

    assert context.regime == "bullish"
    assert context.regime_alignment == 1.0
    assert context.session_alignment == 1.0
    assert context.volatility_fit == 1.0
    assert context.spread_quality == 0.75
