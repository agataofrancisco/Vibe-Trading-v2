"""refine-pattern-decision-pipeline: setup scoring, single gate, veto policy,
decision trace, counterfactual outcomes and paired model arms."""

from __future__ import annotations

from datetime import datetime

import numpy as np
import pandas as pd
import pytest

from backend.agents.base import build_proposal
from backend.agents.decision_trace import mark, record_cycle, stage_counts
from backend.agents.orchestrator import AgentUsage, OrchestratorContext, select_proposal
from backend.agents.pattern_setups import detect_confirmed_hammer, detect_confirmed_triangle
from backend.agents.setup_scoring import below_model_prefilter, score_hammer, score_triangle
from backend.agents.veto_policy import apply_veto_policy, reject_probability
from backend.domain.agent_models import AgentFeatures, AnalystVerdict, JevVerdict
from backend.domain.models import EngineConfig
from backend.research.model_arms import attach_counterfactuals, compare_arms, simulate_counterfactual


def _frame(closes: list[float] | np.ndarray, *, pad: float = 0.0001) -> pd.DataFrame:
    close = np.asarray(closes, dtype=float)
    open_ = np.r_[close[0], close[:-1]]
    index = pd.date_range("2026-01-05 08:00", periods=len(close), freq="15min")
    return pd.DataFrame(
        {
            "open": open_,
            "high": np.maximum(open_, close) + pad,
            "low": np.minimum(open_, close) - pad,
            "close": close,
            "volume": 1.0,
        },
        index=index,
    )


def _ascending_triangle(breakout: bool = True) -> pd.DataFrame:
    closes = []
    for i in range(72):
        low = 1.0940 + 0.0012 * (i // 12)
        phase = i % 12
        frac = phase / 6 if phase <= 6 else (12 - phase) / 6
        closes.append(low + (1.0999 - low) * frac)
    closes[-1] = closes[-2]
    closes.append(1.1008 if breakout else 1.09995)  # inside the lines
    return _frame(closes)


def _hammer_frame(*, sweep: bool = True, confirm: bool = True) -> pd.DataFrame:
    rows, price = [], 1.1100
    for i in range(60):
        open_ = price
        close = price - 0.0002 if i > 45 else price + (0.0003 if i % 2 else -0.0003)
        rows.append((open_, max(open_, close) + 0.0002, min(open_, close) - 0.0002, close))
        price = close
    prior_low = min(row[2] for row in rows[-20:])
    low = prior_low - 0.0004 if sweep else prior_low + 0.0001
    hammer_close = price + 0.0001
    hammer_high = hammer_close + 0.00002
    rows.append((price, hammer_high, low, hammer_close))
    confirm_close = hammer_high + 0.0004 if confirm else hammer_high - 0.00005
    rows.append(
        (hammer_close, max(hammer_close, confirm_close) + 0.0001,
         min(hammer_close, confirm_close) - 0.0001, confirm_close)
    )
    index = pd.date_range("2026-01-05 08:00", periods=len(rows), freq="15min")
    return pd.DataFrame(rows, columns=["open", "high", "low", "close"], index=index).assign(volume=1.0)


def _proposal(*, quality: float = 40.0, confidence: float = 0.3, context: dict | None = None, minute: int = 0):
    return build_proposal(
        agent="day_trader", symbol="EURUSD", timeframe="M15", direction="long",
        entry=1.1000, stop_loss=1.0990, take_profit=1.1025, confidence=confidence,
        quality_score=quality, features=AgentFeatures(), bar_timestamp=datetime(2026, 1, 5, 8, minute),
        context=context or {},
    )


def _verdict(proposal, *, recommendation="reject", probability=0.3, signals=None, analyst=None):
    return JevVerdict(
        proposal_id=proposal.proposal_id, source="llm", probability=probability, confidence=0.6,
        recommendation=recommendation, size_multiplier=0.0 if recommendation == "reject" else 1.0,
        signals=signals or {}, analyst=analyst,
    )


def _context(**overrides) -> OrchestratorContext:
    config = EngineConfig(multi_agent_enabled=True, **overrides)
    return OrchestratorContext(symbol="EURUSD", config=config, usage=AgentUsage())


# ── Setup detection and scoring ──────────────────────────────────────────────


def test_confirmed_triangle_is_scored_by_structure_without_confluence() -> None:
    frame = _ascending_triangle()
    triangle = detect_confirmed_triangle(frame, lookback=60)
    assert triangle is not None and triangle["direction"] == "bullish"
    # The legacy strength (price position) would have discarded this breakout.
    assert triangle["strength"] < 0.5
    assert triangle["compression"] > 0.5
    entry = float(frame["close"].iloc[-1])
    score = score_triangle(
        triangle, entry=entry, stop=triangle["invalidation_level"] - 0.0002, rr=2.5,
        spread_bps=0.4, trend_aligned=True, confluence=0,
    )
    assert score.bonus == 0.0
    assert score.passed, score.to_dict()
    assert score.gate()["source"] == "setup"


def test_triangle_requires_close_outside_the_pattern() -> None:
    assert detect_confirmed_triangle(_ascending_triangle(breakout=False), lookback=60) is None


def test_confluence_is_a_capped_bonus() -> None:
    triangle = detect_confirmed_triangle(_ascending_triangle(), lookback=60)
    kwargs = dict(entry=1.1008, stop=1.0996, rr=2.5, spread_bps=0.4, trend_aligned=True)
    plain = score_triangle(triangle, confluence=0, **kwargs)
    boosted = score_triangle(triangle, confluence=5, **kwargs)
    assert boosted.quality - plain.quality == pytest.approx(9.0)
    assert boosted.confidence == plain.confidence


def test_structural_hammer_needs_sweep_and_confirmation() -> None:
    hammer = detect_confirmed_hammer(_hammer_frame())
    assert hammer is not None
    assert hammer["sweep_depth_atr"] > 0 and hammer["confirm_atr"] > 0
    assert detect_confirmed_hammer(_hammer_frame(sweep=False)) is None
    assert detect_confirmed_hammer(_hammer_frame(confirm=False)) is None


def test_hammer_score_rewards_room_to_resistance() -> None:
    hammer = detect_confirmed_hammer(_hammer_frame())
    entry = float(_hammer_frame()["close"].iloc[-1])
    stop = hammer["invalidation_level"] - 0.0001
    roomy = score_hammer(hammer, entry=entry, stop=stop, spread_bps=0.4)
    cramped = score_hammer({**hammer, "level": entry + 0.0001}, entry=entry, stop=stop, spread_bps=0.4)
    assert roomy.components["room"] > cramped.components["room"] == 0.0
    assert roomy.quality > cramped.quality


# ── Single quality gate ──────────────────────────────────────────────────────


def test_model_prefilter_respects_setup_gate() -> None:
    gated = _proposal(quality=40.0, context={"setup_gate_passed": True})
    legacy = _proposal(quality=40.0, minute=15)
    assert below_model_prefilter(gated, 55.0) is False
    assert below_model_prefilter(legacy, 55.0) is True


def test_orchestrator_does_not_reapply_generic_quality_to_setup_gate() -> None:
    gated = _proposal(quality=40.0, confidence=0.3, context={"setup_gate_passed": True})
    approve = _verdict(gated, recommendation="approve", probability=0.9)
    decision = select_proposal([gated], [approve], _context())
    assert decision.selected is not None

    legacy = _proposal(quality=40.0, confidence=0.3, minute=15)
    decision = select_proposal([legacy], [_verdict(legacy, recommendation="approve", probability=0.9)], _context())
    assert "below_agent_quality" in decision.rejected[0]["reasons"]


# ── Veto policy ──────────────────────────────────────────────────────────────


@pytest.mark.parametrize(
    ("p_reject", "expected_class", "expected_recommendation"),
    [(0.80, "reject", "reject"), (0.60, "abstain", "reject"), (0.35, "override_low_confidence", "reduce")],
)
def test_confidence_gated_veto(p_reject, expected_class, expected_recommendation) -> None:
    proposal = _proposal()
    verdict = apply_veto_policy(
        _verdict(proposal, signals={"reject_probability": p_reject}), "confidence_gated"
    )
    assert verdict.signals["veto_class"] == expected_class
    assert verdict.recommendation == expected_recommendation


def test_absolute_policy_keeps_every_reject() -> None:
    proposal = _proposal()
    verdict = apply_veto_policy(_verdict(proposal, signals={"reject_probability": 0.2}), "absolute")
    assert verdict.recommendation == "reject" and verdict.signals["veto_class"] == "reject"
    approved = _verdict(proposal, recommendation="approve", probability=0.9)
    assert apply_veto_policy(approved, "absolute") is approved


def test_reject_probability_falls_back_to_decision_score() -> None:
    proposal = _proposal()
    assert reject_probability(_verdict(proposal, probability=0.3)) == pytest.approx(0.7)


def test_strong_deepseek_divergence_is_manual_review() -> None:
    proposal = _proposal()
    analyst = AnalystVerdict(proposal_id=proposal.proposal_id, recommendation="approve", confidence=0.8)
    verdict = apply_veto_policy(
        _verdict(proposal, signals={"reject_probability": 0.9}, analyst=analyst), "absolute"
    )
    assert verdict.signals["veto_class"] == "manual_review"
    decision = select_proposal([proposal], [verdict], _context())
    assert decision.selected is None
    assert "manual_review_divergence" in decision.rejected[0]["reasons"]


def test_refused_veto_is_not_reblocked_by_probability_threshold() -> None:
    proposal = _proposal(quality=80.0, confidence=0.8)
    verdict = apply_veto_policy(
        _verdict(proposal, probability=0.30, signals={"reject_probability": 0.30}), "confidence_gated"
    )
    decision = select_proposal([proposal], [verdict], _context(jev_veto_policy="confidence_gated"))
    assert decision.selected is not None
    assert verdict.size_multiplier == 0.5


def test_abstain_is_reported_separately_from_reject() -> None:
    proposal = _proposal(quality=80.0, confidence=0.8)
    verdict = apply_veto_policy(_verdict(proposal, signals={"reject_probability": 0.6}), "confidence_gated")
    decision = select_proposal([proposal], [verdict], _context())
    assert "jev_abstained" in decision.rejected[0]["reasons"]
    assert "jev_rejected" not in decision.rejected[0]["reasons"]


# ── Decision trace, counterfactual and arms ──────────────────────────────────


def test_decision_trace_records_stage_and_model_signals() -> None:
    proposal = _proposal(quality=80.0, confidence=0.8, context={"pattern_origin": "triangle"})
    verdict = _verdict(
        proposal, signals={"reject_probability": 0.9, "regime_fit": 0.2, "veto_class": "reject"}
    )
    decision = select_proposal([proposal], [verdict], _context())
    traces: list = []
    cycle = record_cycle(traces, [proposal], [verdict], decision, datetime(2026, 1, 5, 8, 15))
    trace = traces[0]
    assert trace["stage"] == "orchestrator_rejected" and trace["setup"] == "triangle"
    assert trace["jev"]["signals"]["regime_fit"] == 0.2
    mark(cycle, "unknown", "risk_rejected")
    assert stage_counts(traces) == {"orchestrator_rejected": 1}


def _trace(minute: int, *, jev: str, final: str, veto_class: str | None = None) -> dict:
    return {
        "proposal_id": f"p{minute}", "symbol": "EURUSD", "direction": "long",
        "bar_timestamp": datetime(2026, 1, 5, 8, minute).isoformat(),
        "entry": 1.1000, "stop_loss": 1.0990, "take_profit": 1.1020,
        "jev": {"jev_recommendation": jev, "recommendation": final,
                "signals": {"veto_class": veto_class} if veto_class else {}},
    }


def test_counterfactual_target_stop_and_same_bar_policy() -> None:
    frame = _frame([1.1000, 1.1000, 1.1010, 1.1022, 1.1022], pad=0.0)
    win = simulate_counterfactual(_trace(0, jev="approve", final="approve"), frame, 0.0)
    assert win["exit_reason"] == "target" and win["net_r"] == pytest.approx(2.0)

    both = _frame([1.1000, 1.1000], pad=0.0)
    both.iloc[1, both.columns.get_loc("high")] = 1.1030
    both.iloc[1, both.columns.get_loc("low")] = 1.0980
    loss = simulate_counterfactual(_trace(0, jev="approve", final="approve"), both, 3.0)
    assert loss["exit_reason"] == "stop"
    assert loss["net_r"] < -1.0  # adverse fill plus costs


def test_arms_compare_the_same_proposals() -> None:
    closes = [1.1000] + [1.1000 + 0.0005 * i for i in range(1, 10)]
    frame = _frame(closes, pad=0.0)
    traces = attach_counterfactuals(
        [
            _trace(0, jev="approve", final="approve"),
            _trace(15, jev="reject", final="reject", veto_class="reject"),
            _trace(30, jev="approve", final="reject", veto_class="manual_review"),
            # A "reduce" blocked by the orchestrator's probability threshold.
            {**_trace(45, jev="reduce", final="reduce"), "reasons": ["below_jev_probability"]},
        ],
        frame,
        0.0,
    )
    arms = compare_arms(traces)
    assert arms["proposals"] == 4
    assert arms["A_deterministic"]["trades"] == 4
    assert arms["B_jev"]["trades"] == 2
    assert arms["C_jev_deepseek"]["trades"] == 1
    assert arms["jev_filtered_out"]["trades"] == 2
    assert arms["A_deterministic_no_overlap"]["trades"] < 4


# ── triangle-costgate-v1 ─────────────────────────────────────────────────────


def test_cost_r_matches_cost_model_formula() -> None:
    from backend.agents.setup_scoring import cost_r

    # 1.1000 * (1.0 spread + 2.0 extra) bps / 1e4 / 0.0010 risk = 0.33R
    assert cost_r(1.1000, 1.0990, 1.0) == pytest.approx(0.33)
    assert cost_r(1.1000, 1.1000, 1.0) == float("inf")
    assert cost_r(1.1000, 1.0900, 1.0) < cost_r(1.1000, 1.0990, 1.0)


def test_cost_gate_is_off_by_default_and_validated() -> None:
    from backend.agents.day_trader import DayTraderAgent

    assert DayTraderAgent(setup_filter="triangle").max_cost_r is None
    assert DayTraderAgent(setup_filter="triangle", max_cost_r=0.10).max_cost_r == 0.10
    with pytest.raises(ValueError):
        DayTraderAgent(setup_filter="triangle", max_cost_r=0.0)
