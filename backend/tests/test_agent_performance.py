from __future__ import annotations

from datetime import datetime, timedelta

import pytest

from backend.agents.performance import (
    AgentTradeResult,
    apply_quality_feedback,
    compute_agent_metrics,
    evaluate_edge_degradation,
)


def _trade(
    pnl_r: float,
    *,
    minutes: int = 60,
    slippage_bps: float | None = 1.0,
    jev_probability: float | None = None,
    agent: str = "scalper",
) -> AgentTradeResult:
    opened = datetime(2026, 1, 5, 8, 0)
    return AgentTradeResult(
        agent=agent,
        pnl_r=pnl_r,
        opened_at=opened,
        closed_at=opened + timedelta(minutes=minutes),
        slippage_bps=slippage_bps,
        jev_probability=jev_probability,
    )


def test_compute_agent_metrics_known_trade_set() -> None:
    trades = [
        _trade(1.0, minutes=60, slippage_bps=1.0, jev_probability=0.8),
        _trade(-0.5, minutes=120, slippage_bps=2.0, jev_probability=0.2),
        _trade(2.0, minutes=180, slippage_bps=3.0, jev_probability=0.9),
        _trade(-1.0, minutes=240, slippage_bps=4.0, jev_probability=0.4),
        _trade(0.5, minutes=300, slippage_bps=5.0, jev_probability=0.6),
    ]

    metrics = compute_agent_metrics(trades)

    assert metrics.agent == "scalper"
    assert metrics.trades == 5
    assert metrics.wins == 3
    assert metrics.losses == 2
    assert metrics.win_rate == pytest.approx(0.6)
    assert metrics.gross_profit_r == pytest.approx(3.5)
    assert metrics.gross_loss_r == pytest.approx(1.5)
    assert metrics.expectancy_r == pytest.approx(0.4)
    assert metrics.profit_factor == pytest.approx(3.5 / 1.5)
    assert metrics.max_drawdown_r == pytest.approx(1.0)
    assert metrics.avg_hold_minutes == pytest.approx(180.0)
    assert metrics.slippage_bps == pytest.approx(3.0)
    assert metrics.brier_score == pytest.approx(0.082)


def test_compute_agent_metrics_handles_empty_and_undefined_values() -> None:
    empty = compute_agent_metrics([], agent="swing")
    assert empty.trades == 0
    assert empty.expectancy_r == 0.0
    assert empty.profit_factor is None
    assert empty.brier_score is None

    only_wins = compute_agent_metrics([_trade(1.0), _trade(2.0)])
    assert only_wins.profit_factor is None
    assert only_wins.brier_score is None


def _trades(count: int, pnl_r: float, *, probability: float | None = None):
    return [
        _trade(pnl_r, minutes=30, jev_probability=probability)
        for _ in range(count)
    ]


def test_edge_degradation_insufficient_sample_stays_ok() -> None:
    feedback = evaluate_edge_degradation("scalper", _trades(19, -0.5))

    assert feedback.action == "ok"
    assert feedback.size_multiplier == 1.0
    assert feedback.quality_multiplier == 1.0
    assert "insufficient_sample" in feedback.reasons
    assert feedback.jev_advisory_only is True


def test_edge_degradation_reduces_then_disables() -> None:
    reduced = evaluate_edge_degradation("scalper", _trades(20, -0.1))
    assert reduced.action == "reduce"
    assert reduced.size_multiplier == 0.5
    assert reduced.quality_multiplier == 0.5
    assert reduced.disable_agent is False
    assert "expectancy_below_0" in reduced.reasons

    disabled = evaluate_edge_degradation("scalper", _trades(20, -0.3))
    assert disabled.action == "disable"
    assert disabled.size_multiplier == 0.0
    assert disabled.quality_multiplier == 0.0
    assert disabled.disable_agent is True
    assert "expectancy_below_-0.2" in disabled.reasons


def test_edge_degradation_recovers_after_positive_streak_or_override() -> None:
    recovered = evaluate_edge_degradation(
        "scalper",
        _trades(10, 0.4),
        currently_disabled=True,
    )
    assert recovered.action == "recover"
    assert recovered.size_multiplier == 1.0
    assert "recovered_after_positive_streak" in recovered.reasons

    overridden = evaluate_edge_degradation(
        "swing",
        _trades(20, -0.5),
        operator_override=True,
    )
    assert overridden.action == "recover"
    assert overridden.disable_agent is False
    assert "operator_override" in overridden.reasons


def test_quality_feedback_and_jev_advisory_threshold() -> None:
    reduced = evaluate_edge_degradation("scalper", _trades(20, -0.1))
    assert apply_quality_feedback(80.0, reduced) == pytest.approx(40.0)

    healthy = _trades(50, 0.2, probability=0.7)
    feedback = evaluate_edge_degradation("scalper", healthy)
    assert feedback.action == "ok"
    assert feedback.jev_advisory_only is False
    assert feedback.metrics is not None
    assert feedback.metrics.brier_score == pytest.approx(0.09)

    payload = feedback.to_dict()
    assert payload["action"] == "ok"
    assert payload["metrics"]["trades"] == 20
