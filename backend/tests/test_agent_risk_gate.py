from __future__ import annotations

from datetime import datetime

import pytest

from backend.agents.base import build_proposal
from backend.agents.risk_gate import (
    EquitySnapshot,
    EquityTracker,
    KillSwitchEvent,
    PositionRisk,
    RiskGateContext,
    evaluate_global_risk,
)
from backend.domain.agent_models import AgentFeatures, JevVerdict
from backend.domain.models import EngineConfig


def _proposal(
    *,
    agent: str = "scalper",
    symbol: str = "XAUUSD",
    timeframe: str = "M5",
    direction: str = "long",
):
    if direction == "long":
        stop_loss, take_profit = 95.0, 115.0
    else:
        stop_loss, take_profit = 105.0, 85.0
    return build_proposal(
        agent=agent,
        symbol=symbol,
        timeframe=timeframe,
        direction=direction,
        entry=100.0,
        stop_loss=stop_loss,
        take_profit=take_profit,
        confidence=0.8,
        quality_score=80.0,
        features=AgentFeatures(),
        bar_timestamp=datetime(2026, 1, 5, 8, 0),
    )


def _verdict(
    proposal,
    *,
    probability: float = 0.8,
    recommendation: str = "approve",
    size_multiplier: float = 1.0,
) -> JevVerdict:
    return JevVerdict(
        proposal_id=proposal.proposal_id,
        source="deterministic",
        probability=probability,
        confidence=0.8,
        recommendation=recommendation,
        size_multiplier=size_multiplier,
    )


def _config(**overrides) -> EngineConfig:
    payload = {
        "multi_agent_enabled": True,
        "kill_switch": False,
    }
    payload.update(overrides)
    return EngineConfig(**payload)


_UNSET = object()


def _context(
    *,
    config: EngineConfig | None = None,
    equity: float | None = 100_000.0,
    positions=_UNSET,
    spread_bps: float | None = 1.0,
    **overrides,
) -> RiskGateContext:
    payload = {
        "symbol": "XAUUSD",
        "config": config or _config(),
        "equity": equity,
        "positions": [] if positions is _UNSET else positions,
        "spread_bps": spread_bps,
    }
    payload.update(overrides)
    return RiskGateContext(**payload)


def test_equity_tracker_series_high_water_mark_and_drawdown() -> None:
    tracker = EquityTracker()
    tracker.record(100_000.0, balance=100_000.0)
    tracker.record(110_000.0, balance=110_000.0)
    tracker.record(90_000.0, balance=90_000.0)

    assert tracker.high_water_mark == 110_000.0
    assert tracker.current_equity == 90_000.0
    assert tracker.drawdown_pct() == pytest.approx(18.181818, rel=1e-5)
    assert tracker.drawdown_pct(current_equity=99_000.0) == pytest.approx(10.0)

    details = tracker.to_details(current_equity=99_000.0)
    assert details["high_water_mark"] == 110_000.0
    assert details["drawdown_pct"] == pytest.approx(10.0)
    assert details["snapshots"] == 3


def test_equity_tracker_rejects_non_positive_equity() -> None:
    tracker = EquityTracker()
    with pytest.raises(ValueError):
        tracker.record(0.0)
    with pytest.raises(ValueError):
        tracker.record(-1.0)


def test_drawdown_above_limit_triggers_kill_switch_and_persists_event() -> None:
    events: list[KillSwitchEvent] = []
    config = _config()
    context = _context(
        config=config,
        equity=90_000.0,
        equity_history=[EquitySnapshot(equity=100_000.0)],
        kill_switch_sink=events.append,
    )

    decision = evaluate_global_risk(_proposal(), _verdict(_proposal()), context)

    assert decision.approved is False
    assert decision.size_multiplier == 0.0
    assert decision.kill_switch_triggered is True
    assert "reject:kill_switch:drawdown_limit" in decision.reasons
    assert decision.details["drawdown_pct"] == pytest.approx(10.0)
    assert config.kill_switch is True
    assert len(events) == 1
    assert events[0].reason == "drawdown_limit"
    assert events[0].actor == "system"
    assert events[0].symbol == "XAUUSD"


def test_manual_and_automatic_kill_switches_block_entries_but_allow_exits() -> None:
    events: list[KillSwitchEvent] = []
    config = _config()
    context = _context(
        config=config,
        manual_kill_switch=True,
        kill_switch_sink=events.append,
    )

    entry = evaluate_global_risk(_proposal(), _verdict(_proposal()), context)
    assert entry.approved is False
    assert entry.kill_switch_triggered is True
    assert entry.details["kill_switch_reason"] == "manual"
    assert events and events[0].actor == "operator"

    exit_decision = evaluate_global_risk(
        _proposal(),
        _verdict(_proposal()),
        _context(
            config=config,
            manual_kill_switch=True,
            is_exit=True,
        ),
    )
    assert exit_decision.approved is True
    assert exit_decision.size_multiplier == 1.0
    assert exit_decision.kill_switch_triggered is True
    assert exit_decision.details["action"] == "exit"


def test_config_kill_switch_blocks_without_duplicate_event() -> None:
    events: list[KillSwitchEvent] = []
    config = _config(kill_switch=True)
    decision = evaluate_global_risk(
        _proposal(),
        _verdict(_proposal()),
        _context(config=config, kill_switch_sink=events.append),
    )

    assert decision.approved is False
    assert decision.details["kill_switch_reason"] == "config"
    assert events == []


def test_data_integrity_and_repeated_incidents_trigger_automatic_kill_switch() -> None:
    integrity_config = _config()
    integrity = evaluate_global_risk(
        _proposal(),
        _verdict(_proposal()),
        _context(config=integrity_config, data_integrity_ok=False),
    )
    assert integrity.approved is False
    assert integrity.details["kill_switch_reason"] == "data_integrity_failure"
    assert integrity_config.kill_switch is True

    incidents_config = _config()
    incidents = evaluate_global_risk(
        _proposal(),
        _verdict(_proposal()),
        _context(config=incidents_config, repeated_incidents=True),
    )
    assert incidents.approved is False
    assert incidents.details["kill_switch_reason"] == "repeated_incidents"
    assert incidents_config.kill_switch is True


def test_daily_loss_limit_triggers_kill_switch() -> None:
    config = _config()
    decision = evaluate_global_risk(
        _proposal(),
        _verdict(_proposal()),
        _context(config=config, daily_loss_pct=2.5),
    )

    assert decision.approved is False
    assert decision.details["kill_switch_reason"] == "daily_loss_limit"
    assert config.kill_switch is True


def test_total_exposure_reduces_or_rejects() -> None:
    reduced = evaluate_global_risk(
        _proposal(),
        _verdict(_proposal()),
        _context(
            positions=[PositionRisk(symbol="AUDJPY", direction="long", risk_amount=29_800.0)],
        ),
    )
    assert reduced.approved is True
    assert reduced.size_multiplier == pytest.approx(0.4)
    assert reduced.details["action"] == "reduce"
    assert "total_exposure_reduced" in reduced.reasons
    assert reduced.details["total_exposure_pct"] == pytest.approx(30.0)

    rejected = evaluate_global_risk(
        _proposal(),
        _verdict(_proposal()),
        _context(
            positions=[PositionRisk(symbol="AUDJPY", direction="long", risk_amount=30_000.0)],
        ),
    )
    assert rejected.approved is False
    assert "reject:total_exposure_limit" in rejected.reasons


def test_correlated_usd_exposure_reduces_or_rejects() -> None:
    config = _config(max_total_exposure_pct=100.0)
    reduced = evaluate_global_risk(
        _proposal(),
        _verdict(_proposal()),
        _context(
            config=config,
            positions=[PositionRisk(symbol="EURUSD", direction="long", risk_amount=14_900.0)],
        ),
    )
    assert reduced.approved is True
    assert reduced.size_multiplier == pytest.approx(0.2)
    assert "correlated_exposure_reduced:USD" in reduced.reasons

    rejected = evaluate_global_risk(
        _proposal(),
        _verdict(_proposal()),
        _context(
            config=config,
            positions=[PositionRisk(symbol="EURUSD", direction="long", risk_amount=15_000.0)],
        ),
    )
    assert rejected.approved is False
    assert "reject:correlated_exposure_limit" in rejected.reasons


def test_correlated_indices_exposure_rejects() -> None:
    config = _config(max_total_exposure_pct=100.0)
    decision = evaluate_global_risk(
        _proposal(symbol="US30"),
        _verdict(_proposal(symbol="US30")),
        _context(
            symbol="US30",
            config=config,
            positions=[PositionRisk(symbol="NAS100", direction="long", risk_amount=15_000.0)],
        ),
    )

    assert decision.approved is False
    assert "reject:correlated_exposure_limit" in decision.reasons
    assert decision.details["group"] == "INDICES"


def test_agent_budget_reduces_or_rejects() -> None:
    reduced = evaluate_global_risk(
        _proposal(),
        _verdict(_proposal()),
        _context(agent_risk_used={"scalper": 400.0}),
    )
    assert reduced.approved is True
    assert reduced.size_multiplier == pytest.approx(0.2)
    assert "agent_budget_reduced" in reduced.reasons

    rejected = evaluate_global_risk(
        _proposal(),
        _verdict(_proposal()),
        _context(agent_risk_used={"scalper": 500.0}),
    )
    assert rejected.approved is False
    assert "reject:agent_budget_exhausted" in rejected.reasons


def test_agent_caps_disabled_agent_and_global_trade_cap() -> None:
    disabled = evaluate_global_risk(
        _proposal(),
        _verdict(_proposal()),
        _context(
            config=_config(
                agent_enabled={"scalper": False, "day_trader": True, "swing": True}
            )
        ),
    )
    assert disabled.approved is False
    assert "reject:agent_disabled" in disabled.reasons

    daily = evaluate_global_risk(
        _proposal(),
        _verdict(_proposal()),
        _context(trades_today={"scalper": 10}),
    )
    assert daily.approved is False
    assert "reject:agent_daily_trade_cap" in daily.reasons

    global_cap = evaluate_global_risk(
        _proposal(),
        _verdict(_proposal()),
        _context(trades_today={"scalper": 0, "day_trader": 12}),
    )
    assert global_cap.approved is False
    assert "reject:global_daily_trade_cap" in global_cap.reasons

    concurrent = evaluate_global_risk(
        _proposal(),
        _verdict(_proposal()),
        _context(
            positions=[
                PositionRisk(
                    symbol="EURUSD",
                    direction="long",
                    risk_amount=100.0,
                    agent="scalper",
                )
            ]
        ),
    )
    assert concurrent.approved is False
    assert "reject:agent_concurrent_cap" in concurrent.reasons


def test_position_limits_reject_symbol_and_open_positions() -> None:
    same_symbol = evaluate_global_risk(
        _proposal(),
        _verdict(_proposal()),
        _context(
            positions=[
                PositionRisk(
                    symbol="XAUUSD",
                    direction="short",
                    risk_amount=100.0,
                    agent="swing",
                )
            ]
        ),
    )
    assert same_symbol.approved is False
    assert "reject:symbol_position_exists" in same_symbol.reasons

    max_open = evaluate_global_risk(
        _proposal(),
        _verdict(_proposal()),
        _context(
            positions=[
                PositionRisk(symbol="EURUSD", direction="long", risk_amount=100.0, agent="swing"),
                PositionRisk(symbol="GBPUSD", direction="long", risk_amount=100.0, agent="swing"),
                PositionRisk(symbol="US30", direction="long", risk_amount=100.0, agent="swing"),
            ]
        ),
    )
    assert max_open.approved is False
    assert "reject:max_open_positions" in max_open.reasons


def test_spread_and_missing_data_fail_closed() -> None:
    missing_equity = evaluate_global_risk(
        _proposal(),
        _verdict(_proposal()),
        _context(equity=None),
    )
    assert missing_equity.approved is False
    assert "reject:equity_unavailable" in missing_equity.reasons

    missing_positions = evaluate_global_risk(
        _proposal(),
        _verdict(_proposal()),
        _context(positions=None),
    )
    assert missing_positions.approved is False
    assert "reject:positions_unavailable" in missing_positions.reasons

    missing_spread = evaluate_global_risk(
        _proposal(),
        _verdict(_proposal()),
        _context(spread_bps=None),
    )
    assert missing_spread.approved is False
    assert "reject:spread_unavailable" in missing_spread.reasons

    wide_spread = evaluate_global_risk(
        _proposal(),
        _verdict(_proposal()),
        _context(spread_bps=8.1),
    )
    assert wide_spread.approved is False
    assert "reject:spread_too_wide" in wide_spread.reasons


def test_jev_reject_zero_size_and_reduce_size() -> None:
    rejected = evaluate_global_risk(
        _proposal(),
        _verdict(_proposal(), recommendation="reject"),
        _context(),
    )
    assert rejected.approved is False
    assert "reject:jev_reject" in rejected.reasons

    zero = evaluate_global_risk(
        _proposal(),
        _verdict(_proposal(), size_multiplier=0.0),
        _context(),
    )
    assert zero.approved is False
    assert "reject:jev_zero_size" in zero.reasons

    reduced = evaluate_global_risk(
        _proposal(),
        _verdict(_proposal(), size_multiplier=0.5),
        _context(),
    )
    assert reduced.approved is True
    assert reduced.size_multiplier == pytest.approx(0.5)
    assert reduced.details["action"] == "reduce"


def test_daily_risk_budget_reduces_then_rejects_without_using_trade_count() -> None:
    proposal = _proposal()
    # The scalper's per-entry risk is 0.5% ($500 on this fixture equity),
    # while the daily budget is explicitly capped at 0.75% ($750).
    config = EngineConfig(
        multi_agent_enabled=True,
        kill_switch=False,
        agent_daily_risk_budget_pct={"scalper": 0.75, "day_trader": 1.5, "swing": 1.5},
    )
    reduced = evaluate_global_risk(
        proposal,
        _verdict(proposal),
        RiskGateContext(
            symbol="XAUUSD",
            config=config,
            equity=100_000.0,
            positions=[],
            spread_bps=1.0,
            agent_daily_risk_used={"scalper": 500.0},
            trades_today={"scalper": 1},
        ),
    )
    assert reduced.approved is True
    assert reduced.size_multiplier == pytest.approx(0.5)
    assert "agent_daily_risk_budget_reduced" in reduced.reasons
    assert reduced.details["agent_daily_risk_budget"] == pytest.approx(750.0)

    exhausted = evaluate_global_risk(
        proposal,
        _verdict(proposal),
        RiskGateContext(
            symbol="XAUUSD",
            config=config,
            equity=100_000.0,
            positions=[],
            spread_bps=1.0,
            agent_daily_risk_used={"scalper": 750.0},
            trades_today={"scalper": 1},
        ),
    )
    assert exhausted.approved is False
    assert "reject:agent_daily_risk_budget_exhausted" in exhausted.reasons


def test_loss_streak_pauses_only_the_affected_agent() -> None:
    proposal = _proposal()
    decision = evaluate_global_risk(
        proposal,
        _verdict(proposal),
        _context(consecutive_losses={"scalper": 3}),
    )

    assert decision.approved is False
    assert "reject:agent_loss_streak_pause" in decision.reasons
    assert decision.details["loss_streak_limit"] == 3


def test_healthy_context_approves() -> None:
    decision = evaluate_global_risk(
        _proposal(),
        _verdict(_proposal()),
        _context(),
    )

    assert decision.approved is True
    assert decision.size_multiplier == 1.0
    assert decision.details["action"] == "approve"
    assert "approve" in decision.reasons
    assert decision.details["requested_risk"] == pytest.approx(500.0)
    assert decision.details["final_risk"] == pytest.approx(500.0)
