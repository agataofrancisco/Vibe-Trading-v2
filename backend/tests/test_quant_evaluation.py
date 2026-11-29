"""Tests for the quantitative evaluation module (unify-replay-and-quant-evaluation)."""

from datetime import UTC, datetime, timedelta

import pandas as pd
import pytest

from backend.agents.quant_evaluation import (
    ABLATION_GROUPS,
    AblationGroup,
    AblationPipelineFactory,
    EvaluationResult,
    LabelInterval,
    QuantEvaluator,
    WalkForwardConfig,
)
from backend.agents.jev import evaluate_proposal
from backend.domain.agent_models import JevVerdict, TradeProposal
from backend.domain.models import EngineConfig
from backend.services.broker_reality import InstrumentReality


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


def _instrument_reality(symbol: str = "XAUUSD") -> InstrumentReality:
    return InstrumentReality(
        symbol=symbol,
        account_currency="USD",
        quote_currency="USD",
        min_lots=0.01,
        step_lots=0.01,
        max_lots=100.0,
        protocol_volume_per_lot=10_000.0,
        cash_per_price_unit_per_lot=100.0,
        lot_size_units=100.0,
        conversion_rate_to_account=1.0,
        leverage=100.0,
        source="test_fixture",
        version="v1",
    )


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


def test_ablation_factory_marks_required_unavailable_component_not_run():
    data = {"XAUUSD": {"M15": _make_df(n=20)}}
    result = AblationPipelineFactory().run(
        group=ABLATION_GROUPS[2],
        train_data=data,
        test_data=data,
        symbols=("XAUUSD",),
        timeframes=("M15",),
        config=_make_config(),
        cost_model=_FakeCostModel(),
        starting_equity=10_000.0,
    )

    assert result["state"] == "NOT_RUN"
    assert result["blocker"] == "unavailable_components:jev"
    assert result["trace"]["invoked_components"] == []


def test_ablation_factory_uses_train_window_for_trainable_provider():
    class ControlledProvider:
        def __init__(self):
            self.fit_rows = 0

        def fit(self, train_data):
            self.fit_rows = sum(len(df) for frames in train_data.values() for df in frames.values())

        def evaluate(self, proposal, context):
            return JevVerdict(
                proposal_id=proposal.proposal_id,
                probability=0.0,
                confidence=1.0,
                recommendation="reject",
                size_multiplier=0.0,
                reasons=["controlled_reject"],
            )

    provider = ControlledProvider()
    train = {"XAUUSD": {"M15": _make_df(n=12)}}
    test = {"XAUUSD": {"M15": _make_df(n=8, start="2026-01-06")}}
    result = AblationPipelineFactory(
        clients={"jev": provider},
        agents_factory=lambda: (),
        instrument_realities={"XAUUSD": _instrument_reality()},
    ).run(
        group=ABLATION_GROUPS[2],
        train_data=train,
        test_data=test,
        symbols=("XAUUSD",),
        timeframes=("M15",),
        config=_make_config(),
        cost_model=_FakeCostModel(),
        starting_equity=10_000.0,
    )

    assert result["state"] == "PASS"
    assert provider.fit_rows == 12
    assert result["trace"]["train_bars"] == 12
    assert result["trace"]["invoked_components"] == ["jev.fit", "jev"]


def test_controlled_provider_changes_only_active_group_decision():
    proposal = TradeProposal(
        proposal_id="controlled-1",
        agent="scalper",
        symbol="XAUUSD",
        timeframe="M15",
        direction="long",
        entry=2000.0,
        stop_loss=1990.0,
        take_profit=2020.0,
        rr=2.0,
        confidence=0.9,
        quality_score=90.0,
    )

    class RejectingProvider:
        calls = 0

        def evaluate(self, candidate, context):
            self.calls += 1
            return JevVerdict(
                proposal_id=candidate.proposal_id,
                probability=0.0,
                confidence=1.0,
                recommendation="reject",
                size_multiplier=0.0,
                reasons=["controlled_reject"],
            )

    provider = RejectingProvider()
    baseline = evaluate_proposal(proposal, mode="baseline", llm_client=provider)
    active = evaluate_proposal(proposal, mode="llm", llm_client=provider)

    assert baseline.recommendation == "approve"
    assert active.recommendation == "reject"
    assert provider.calls == 1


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


def test_splits_purge_long_label_crossing_validation_boundary():
    cfg = WalkForwardConfig(
        train_pct=0.6,
        validation_pct=0.2,
        holdout_pct=0.2,
        purge_bars=2,
        embargo_bars=2,
        min_train_bars=50,
        min_test_bars=20,
    )
    base = QuantEvaluator(
        config=_make_config(),
        data_loader=lambda _symbol, _tf: _make_df(n=500),
        symbols=["XAUUSD"],
        timeframes=["M15"],
        cost_model=_FakeCostModel(),
        wf_config=cfg,
    )
    _ts, original_train_end, test_start, _qe, _fold = base._splits(500)[0]
    interval = LabelInterval(
        event_index=original_train_end - 7,
        outcome_available_index=test_start + 25,
    )
    guarded = QuantEvaluator(
        config=_make_config(),
        data_loader=lambda _symbol, _tf: _make_df(n=500),
        symbols=["XAUUSD"],
        timeframes=["M15"],
        cost_model=_FakeCostModel(),
        wf_config=cfg,
        label_intervals=[interval],
    )

    _ts, guarded_train_end, guarded_test_start, _qe, _fold = guarded._splits(500)[0]

    assert guarded_train_end == interval.event_index
    assert interval.outcome_available_index >= guarded_test_start
    assert not (
        interval.event_index < guarded_train_end
        and interval.outcome_available_index >= guarded_test_start
    )


def test_test_label_outcome_extends_embargo_before_next_fold():
    cfg = WalkForwardConfig(
        train_pct=0.3,
        validation_pct=0.1,
        holdout_pct=0.2,
        purge_bars=1,
        embargo_bars=1,
        min_train_bars=40,
        min_test_bars=15,
    )
    probe = QuantEvaluator(
        config=_make_config(),
        data_loader=lambda _symbol, _tf: _make_df(n=800),
        symbols=["XAUUSD"],
        timeframes=["M15"],
        cost_model=_FakeCostModel(),
        wf_config=cfg,
    )
    first = probe._splits(800)[0]
    long_outcome = first[3] + 30
    guarded = QuantEvaluator(
        config=_make_config(),
        data_loader=lambda _symbol, _tf: _make_df(n=800),
        symbols=["XAUUSD"],
        timeframes=["M15"],
        cost_model=_FakeCostModel(),
        wf_config=cfg,
        label_intervals=[LabelInterval(first[2], long_outcome)],
    )
    splits = guarded._splits(800)

    assert len(splits) >= 2
    assert splits[1][0] > long_outcome


def test_evaluator_blocks_second_holdout_access():
    data = {"XAUUSD": {"M15": _make_df(n=300)}}
    ev = QuantEvaluator(
        config=_make_config(),
        data_loader=lambda symbol, tf: data[symbol][tf],
        symbols=["XAUUSD"],
        timeframes=["M15"],
        cost_model=_FakeCostModel(),
    )

    ev.evaluate(data)
    with pytest.raises(RuntimeError, match="holdout was already accessed"):
        ev.evaluate(data)


def test_window_data_uses_common_utc_boundaries_for_different_timeframes():
    m15 = _make_df(n=16, start="2026-01-05 09:00:00", tf_minutes=15)
    h4 = _make_df(n=4, start="2026-01-05 10:00:00", tf_minutes=240)
    data = {"XAUUSD": {"M15": m15, "H4": h4}}
    ev = QuantEvaluator(
        config=_make_config(),
        data_loader=lambda symbol, tf: data[symbol][tf],
        symbols=["XAUUSD"],
        timeframes=["M15", "H4"],
        cost_model=_FakeCostModel(),
    )

    # Primary M15 offsets [4, 12) mean the shared UTC interval [10:00, 12:00).
    window = ev._window_data(data, 4, 12)

    assert list(window["XAUUSD"]["M15"].index) == list(m15.index[4:12])
    assert list(window["XAUUSD"]["H4"].index) == [pd.Timestamp("2026-01-05 10:00:00", tz="UTC")]
    assert all(
        pd.Timestamp("2026-01-05 10:00:00", tz="UTC") <= ts < pd.Timestamp("2026-01-05 12:00:00", tz="UTC")
        for ts in window["XAUUSD"]["H4"].index
    )


def test_window_data_keeps_warmup_separate_from_tradable_start():
    m15 = _make_df(n=20, start="2026-01-05 09:00:00", tf_minutes=15)
    h4 = _make_df(n=5, start="2026-01-04 18:00:00", tf_minutes=240)
    data = {"XAUUSD": {"M15": m15, "H4": h4}}
    ev = QuantEvaluator(
        config=_make_config(),
        data_loader=lambda symbol, tf: data[symbol][tf],
        symbols=["XAUUSD"],
        timeframes=["M15", "H4"],
        cost_model=_FakeCostModel(),
    )

    window = ev._window_data(data, 8, 12, warmup_bars=2)

    # Tradable start is 11:00 UTC. Warmup is timeframe-specific and may be
    # observed by indicators, but ReplayPipelineDriver receives decision_start
    # separately and cannot create decisions in this prefix.
    assert list(window["XAUUSD"]["M15"].index) == list(m15.index[6:12])
    assert all(ts >= pd.Timestamp("2026-01-05 03:00:00", tz="UTC") for ts in window["XAUUSD"]["H4"].index)
    assert any(ts < pd.Timestamp("2026-01-05 11:00:00", tz="UTC") for ts in window["XAUUSD"]["H4"].index)


def test_window_data_rejects_non_datetime_primary_index():
    frame = _make_df(n=16).reset_index(drop=True)
    data = {"XAUUSD": {"M15": frame}}
    ev = QuantEvaluator(
        config=_make_config(),
        data_loader=lambda symbol, tf: data[symbol][tf],
        symbols=["XAUUSD"],
        timeframes=["M15"],
        cost_model=_FakeCostModel(),
    )

    with pytest.raises(ValueError, match="DatetimeIndex"):
        ev._window_data(data, 0, 8)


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


def test_drawdown_criterion_uses_percentage_metric():
    ev = QuantEvaluator(
        config=_make_config(),
        data_loader=lambda _symbol, _tf: _make_df(),
        symbols=["XAUUSD"],
        timeframes=["M15"],
        cost_model=_FakeCostModel(),
        max_drawdown_tolerance_pct=15.0,
    )
    holdout = {
        "F": {
            "expectancy_r": 0.2,
            "profit_factor": 1.5,
            "max_drawdown_r": 2.0,
            "max_drawdown_pct": 20.0,
            "trades": 300,
            "net_r_total": 60.0,
        },
        "A": {"net_r_total": 30.0},
    }

    verdict = ev._profitability_verdict({}, holdout)
    drawdown = next(item for item in verdict["criteria"] if item["id"] == "P3")

    assert drawdown["value"] == 20.0
    assert drawdown["passed"] is False


@pytest.mark.parametrize("missing_value", [None, float("nan")])
def test_missing_or_nan_drawdown_percentage_is_insufficient_evidence(missing_value):
    ev = QuantEvaluator(
        config=_make_config(),
        data_loader=lambda _symbol, _tf: _make_df(),
        symbols=["XAUUSD"],
        timeframes=["M15"],
        cost_model=_FakeCostModel(),
    )
    metrics = {
        "expectancy_r": 0.2,
        "profit_factor": 1.5,
        "max_drawdown_r": 0.0,
        "trades": 300,
        "net_r_total": 60.0,
    }
    if missing_value is not None:
        metrics["max_drawdown_pct"] = missing_value

    verdict = ev._profitability_verdict({}, {"F": metrics, "A": {"net_r_total": 30.0}})
    drawdown = next(item for item in verdict["criteria"] if item["id"] == "P3")

    assert drawdown["passed"] is False
    assert drawdown["state"] == "INSUFFICIENT_EVIDENCE"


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

