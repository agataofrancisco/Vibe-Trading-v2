from __future__ import annotations

from datetime import datetime

from backend.agents.base import build_proposal
from backend.agents.global_replay import GlobalReplayEngine
from backend.agents.replay_pipeline import ReplayPipelineDriver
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

    def propose(self, context):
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


def test_runtime_replay_decision_parity_for_frozen_proposal(monkeypatch) -> None:
    import backend.agents.runtime as runtime_module

    proposal = _proposal().model_copy(update={"proposal_id": "parity-frozen-1"})
    config = EngineConfig(
        multi_agent_enabled=True,
        kill_switch=False,
        agent_enabled={"scalper": True},
        agent_min_quality={"scalper": 50.0},
        agent_min_confidence={"scalper": 0.5},
        agent_risk_budget_pct={"scalper": 1.0},
        agent_daily_risk_budget_pct={"scalper": 10.0},
        agent_max_trades_per_day={"scalper": 10},
        agent_max_concurrent={"scalper": 1},
        agent_max_consecutive_losses={"scalper": 5},
        max_drawdown_from_hwm_pct=100.0,
        daily_loss_limit_pct=50.0,
        jev_mode="deterministic",
    )
    snapshot = MarketSnapshot(symbol="XAUUSD")
    now = datetime(2026, 1, 5, 8, 1)

    monkeypatch.setattr(runtime_module, "create_agent_proposal", lambda *args, **kwargs: None)
    monkeypatch.setattr(runtime_module, "create_agent_decision", lambda *args, **kwargs: None)
    monkeypatch.setattr(runtime_module, "update_agent_proposal_status", lambda *args, **kwargs: None)
    monkeypatch.setattr(runtime_module, "get_agent_proposal", lambda *args, **kwargs: None)

    class Reservation:
        reservation_id = "parity-reservation"

    monkeypatch.setattr(runtime_module.default_store, "reserve", lambda **kwargs: Reservation())
    runtime_result = run_multi_agent_cycle(
        "XAUUSD",
        config,
        snapshot=snapshot,
        agents=[_FakeScalper(proposal)],
        spread_bps=1.0,
        equity=100_000.0,
        positions=[],
        now=now,
    )

    class CostModel:
        spread_bps = 1.0

        @staticmethod
        def cost_r(entry, risk_distance):
            return 0.0

    engine = GlobalReplayEngine(
        symbols=("XAUUSD",),
        timeframes=("M1",),
        config=config,
        cost_model=CostModel(),
        starting_equity=100_000.0,
    )
    driver = ReplayPipelineDriver(
        engine=engine,
        agents=[_FakeScalper(proposal)],
        config=config,
        cost_model=CostModel(),
        starting_equity=100_000.0,
        primary_timeframe="M1",
        jev_mode="deterministic",
    )
    driver._run_pipeline_cycle("XAUUSD", snapshot, now)
    replay_intent = driver._pending["XAUUSD"][0]

    assert runtime_result.decision is not None
    assert runtime_result.decision.selected is not None
    assert runtime_result.risk is not None
    assert runtime_result.decision.selected.proposal_id == replay_intent.proposal.proposal_id
    assert runtime_result.verdicts[0].model_dump() == replay_intent.verdict.model_dump()
    assert runtime_result.risk.approved == replay_intent.risk.approved
    assert runtime_result.risk.size_multiplier == replay_intent.risk.size_multiplier
