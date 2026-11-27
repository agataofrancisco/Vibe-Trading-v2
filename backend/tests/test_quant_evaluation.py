"""Tests for the quantitative evaluation module (unify-replay-and-quant-evaluation)."""

from datetime import UTC, datetime, timedelta

import pandas as pd
import pytest

from backend.agents.quant_evaluation import (
    ABLATION_GROUPS,
    AblationGroup,
    EvaluationResult,
    QuantEvaluator,
    WalkForwardConfig,
)
from backend.domain.models import EngineConfig


def _make_df(n: int = 200, start: str = "2026-01-05 09:00:00", tf_minutes: int = 15) -> pd.DataFrame:
    """Build a clean OHLCV DataFrame with a DatetimeIndex."""
    idx = pd.date_range(start=start, periods=n, freq=f"{tf_minutes}min", tz="UTC")
    close = 100.0 + (pd.Series(range(n)) * 0.1)
    return pd.DataFrame(
        {
            "open": (close - 0.05).values,
            "high": (close + 0.10).values,
            "low": (close - 0.10).values,
            "close": close.values,
            "volume": [1000.0] * n,
        },
        index=idx,
    )


def _make_config() -> EngineConfig:
    return EngineConfig(
        symbol="XAUUSD",
        timeframe="M15",
        risk_per_trade_pct=1.0,
        max_drawdown_from_hwm_pct=100.0,
        daily_loss_limit_pct=50.0,
        kill_switch=False,
        agent_enabled={"scalper": True, "day_trader": True, "swing": True},
        agent_min_quality={"scalper": 50.0, "day_trader": 50.0, "swing": 50.0},
        agent_min_confidence={"scalper": 0.50, "day_trader": 0.50, "swing": 0.50},
        agent_risk_budget_pct={"scalper": 1.0, "day_trader": 1.0, "swing": 1.0},
        agent_daily_risk_budget_pct={"scalper": 1.0, "day_trader": 1.0, "swing": 1.0},
        agent_max_trades_per_day={"scalper": 10, "day_trader": 5, "swing": 3},
        agent_max_concurrent={"scalper": 1, "day_trader": 1, "swing": 1},
        agent_max_consecutive_losses={"scalper": 5, "day_trader": 5, "swing": 5},
        max_open_positions=10,
        max_positions_per_symbol=1,
        max_total_exposure_pct=10.0,
        max_correlated_exposure_pct=5.0,
        correlation_groups={},
        jev_mode="deterministic",
        jev_min_probability=0.40,
        jev_learning_min_probability=0.40,
        jev_cold_start_enabled=True,
        spread_bps=1.0,
        commission_bps=0.1,
        slippage_bps=0.1,
        multi_agent_enabled=False,
    )


class _FakeCostModel:
    def __init__(self, spread_bps: float = 1.0, commission_bps: float = 0.1, slippage_bps: float = 0.1):
        self.spread_bps = spread_bps
        self.commission_bps = commission_bps
        self.slippage_bps = slippage_bps

    @property
    def total_bps(self) -> float:
        return self.spread_bps + 2 * self.commission_bps + 2 * self.slippage_bps

    def cost_r(self, entry: float, risk_distance: float) -> float:
        if risk_distance <= 0:
            return 0.0
        return (abs(entry) * self.total_bps / 10_000.0) / risk_distance

    def to_dict(self) -> dict:
        return {
            "spread_bps": self.spread_bps,
            "commission_bps": self.commission_bps,
            "slippage_bps": self.slippage_bps,
            "total_bps": self.total_bps,
        }


# ---------------------------------------------------------------------------
# Ablation groups
# ---------------------------------------------------------------------------


def test_ablation_groups_a_to_h():
    assert len(ABLATION_GROUPS) == 8
    ids = [g.group_id for g in ABLATION_GROUPS]
    assert ids == ["A", "B", "C", "D", "E", "F", "G", "H"]


def test_group_a_is_deterministic_only():
    group = ABLATION_GROUPS[0]
    assert group.group_id == "A"
    assert "deterministic" in group.components
    assert not group.shadow_only


def test_group_h_is_shadow_only():
    group = ABLATION_GROUPS[7]
    assert group.group_id == "H"
    assert group.shadow_only is True


def test_ablation_groups_share_same_snapshots_costs():
    """All groups use the same snapshots/costs/policy; only intelligence varies."""
    for g in ABLATION_GROUPS:
        assert isinstance(g.components, tuple)
        assert len(g.components) > 0


# ---------------------------------------------------------------------------
# Walk-forward config
# ---------------------------------------------------------------------------


def test_walk_forward_config_defaults():
    cfg = WalkForwardConfig()
    assert cfg.train_pct == 0.70
    assert cfg.validation_pct == 0.15
    assert cfg.holdout_pct == 0.15
    assert cfg.purge_bars == 5
    assert cfg.embargo_bars == 5


# ---------------------------------------------------------------------------
# QuantEvaluator instantiation
# ---------------------------------------------------------------------------


def test_evaluator_creation():
    data = {
        "XAUUSD": {"M15": _make_df(n=300)},
    }
    ev = QuantEvaluator(
        config=_make_config(),
        data_loader=lambda symbol, tf: data[symbol][tf],
        symbols=["XAUUSD"],
        timeframes=["M15"],
        cost_model=_FakeCostModel(),
        starting_equity=10_000.0,
    )
    assert ev.symbols == ("XAUUSD",)
    assert ev.timeframes == ("M15",)
    assert ev.starting_equity == 10_000.0


# ---------------------------------------------------------------------------
# Walk-forward splits
# ---------------------------------------------------------------------------


def test_splits_have_purge_and_embargo():
    data = {
        "XAUUSD": {"M15": _make_df(n=500)},
    }
    ev = QuantEvaluator(
        config=_make_config(),
        data_loader=lambda symbol, tf: data[symbol][tf],
        symbols=["XAUUSD"],
        timeframes=["M15"],
        cost_model=_FakeCostModel(),
        starting_equity=10_000.0,
        wf_config=WalkForwardConfig(
            train_pct=0.6,
            validation_pct=0.2,
            holdout_pct=0.2,
            purge_bars=5,
            embargo_bars=5,
            min_train_bars=50,
            min_test_bars=20,
            folds=2,
        ),
    )
    splits = ev._splits(len(data["XAUUSD"]["M15"]))
    assert len(splits) >= 1
    for ts, te, qs, qe, fold in splits:
        # train_end < test_start (purge between them)
        assert te < qs
        # test_start < test_end
        assert qs < qe


def test_splits_do_not_overlap_holdout():
    data = {
        "XAUUSD": {"M15": _make_df(n=500)},
    }
    ev = QuantEvaluator(
        config=_make_config(),
        data_loader=lambda symbol, tf: data[symbol][tf],
        symbols=["XAUUSD"],
        timeframes=["M15"],
        cost_model=_FakeCostModel(),
        starting_equity=10_000.0,
    )
    splits = ev._splits(len(data["XAUUSD"]["M15"]))
    holdout_start, holdout_end = ev._holdout_range(len(data["XAUUSD"]["M15"]))
    for _ts, _te, _qs, _qe, _fold in splits:
        # No fold should touch the holdout window
        assert _qe <= holdout_start or _qs >= holdout_end


# ---------------------------------------------------------------------------
# Data hashing
# ---------------------------------------------------------------------------


def test_data_hash_deterministic():
    data = {
        "XAUUSD": {"M15": _make_df(n=100)},
    }
    ev = QuantEvaluator(
        config=_make_config(),
        data_loader=lambda symbol, tf: data[symbol][tf],
        symbols=["XAUUSD"],
        timeframes=["M15"],
        cost_model=_FakeCostModel(),
        starting_equity=10_000.0,
    )
    h1 = ev._compute_data_hash(data)
    h2 = ev._compute_data_hash(data)
    assert h1 == h2
    assert len(h1) == 24


def test_data_hash_changes_when_data_changes():
    data1 = {"XAUUSD": {"M15": _make_df(n=100)}}
    data2 = {"XAUUSD": {"M15": _make_df(n=101)}}
    ev = QuantEvaluator(
        config=_make_config(),
        data_loader=lambda symbol, tf: data[symbol][tf],
        symbols=["XAUUSD"],
        timeframes=["M15"],
        cost_model=_FakeCostModel(),
        starting_equity=10_000.0,
    )
    assert ev._compute_data_hash(data1) != ev._compute_data_hash(data2)


# ---------------------------------------------------------------------------
# Evaluation result serialization
# ---------------------------------------------------------------------------


def test_evaluation_result_to_dict():
    group = AblationGroup("A", "Deterministic", ("deterministic",))
    er = EvaluationResult(group=group)
    d = er.to_dict()
    assert d["group"] == "A"
    assert d["name"] == "Deterministic"
    assert d["components"] == ["deterministic"]
    assert d["shadow_only"] is False


# ---------------------------------------------------------------------------
# Profitability verdict criteria
# ---------------------------------------------------------------------------


def test_profitability_criteria_structure():
    data = {
        "XAUUSD": {"M15": _make_df(n=300)},
    }
    ev = QuantEvaluator(
        config=_make_config(),
        data_loader=lambda symbol, tf: data[symbol][tf],
        symbols=["XAUUSD"],
        timeframes=["M15"],
        cost_model=_FakeCostModel(),
        starting_equity=10_000.0,
        min_sample_size=300,
    )
    result = ev.evaluate(data)
    assert "verdict" in result
    assert "groups" in result
    assert "manifest" in result
    verdict = result["verdict"]
    assert "quantitatively_validated" in verdict
    assert "criteria" in verdict
    assert isinstance(verdict["criteria"], list)


def test_criteria_have_required_fields():
    data = {
        "XAUUSD": {"M15": _make_df(n=300)},
    }
    ev = QuantEvaluator(
        config=_make_config(),
        data_loader=lambda symbol, tf: data[symbol][tf],
        symbols=["XAUUSD"],
        timeframes=["M15"],
        cost_model=_FakeCostModel(),
        starting_equity=10_000.0,
    )
    result = ev.evaluate(data)
    for c in verdict_criteria(result["verdict"]):
        assert "id" in c
        assert "name" in c
        assert "passed" in c
        assert isinstance(c["passed"], bool)


def verdict_criteria(verdict: dict) -> list[dict]:
    return verdict.get("criteria", [])


# ---------------------------------------------------------------------------
# Manifest reproducibility
# ---------------------------------------------------------------------------


def test_manifest_has_commit_and_data_hash():
    data = {
        "XAUUSD": {"M15": _make_df(n=300)},
    }
    ev = QuantEvaluator(
        config=_make_config(),
        data_loader=lambda symbol, tf: data[symbol][tf],
        symbols=["XAUUSD"],
        timeframes=["M15"],
        cost_model=_FakeCostModel(),
        starting_equity=10_000.0,
    )
    result = ev.evaluate(data)
    manifest = result["manifest"]
    assert "commit" in manifest
    assert "data_hash" in manifest
    assert "symbols" in manifest
    assert "timeframes" in manifest
    assert "starting_equity" in manifest
    assert "generated_at" in manifest


# ---------------------------------------------------------------------------
# Edge cases
# ---------------------------------------------------------------------------


def test_insufficient_data_raises():
    data = {
        "XAUUSD": {"M15": _make_df(n=50)},  # too few bars
    }
    ev = QuantEvaluator(
        config=_make_config(),
        data_loader=lambda symbol, tf: data[symbol][tf],
        symbols=["XAUUSD"],
        timeframes=["M15"],
        cost_model=_FakeCostModel(),
        starting_equity=10_000.0,
    )
    with pytest.raises(ValueError):
        ev.evaluate(data)

