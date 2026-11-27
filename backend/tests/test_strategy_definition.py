from __future__ import annotations

import pytest

from backend.domain.strategy_definition import (
    StrategyCompositeManifest,
    StrategyDefinition,
    compute_params_hash,
    compute_source_hash,
)


def test_strategy_definition_valid():
    definition = StrategyDefinition(
        strategy_id="sma_cross",
        version="1.0.0",
        markets=["XAUUSD", "EURUSD"],
        timeframes=["M15", "H1"],
        sessions=["london", "ny"],
        parameters={"fast": 20, "slow": 50, "rr": 2.0},
        warmup_bars=100,
        required_conditions=["fast_ma > slow_ma"],
        trigger="fast_ma crosses above slow_ma on bar close",
        invalidation="fast_ma crosses below slow_ma",
        entry_construction="next bar open",
        stop_construction="entry - 1.5 * ATR(14)",
        target_construction="entry + 2.0 * ATR(14)",
        expiry_bars=10,
        cost_model={"spread_bps": 5, "commission_bps": 1, "slippage_bps": 2},
        conflict_policy="reject",
        reason_codes=["insufficient_warmup", "conflict_open_position"],
        tests=["test_sma_cross_m15", "test_sma_cross_h1"],
    )
    assert definition.strategy_id == "sma_cross"
    assert definition.version == "1.0.0"
    assert definition.warmup_bars == 100


def test_strategy_definition_rejects_unsupported_timeframe():
    with pytest.raises(Exception):
        StrategyDefinition(
            strategy_id="bad",
            version="1.0.0",
            markets=["XAUUSD"],
            timeframes=["M99"],
            trigger="trigger",
            invalidation="invalidation",
            entry_construction="entry",
            stop_construction="stop",
            target_construction="target",
        )


def test_compute_source_hash_deterministic():
    h1 = compute_source_hash("def analyze(df): pass")
    h2 = compute_source_hash("def analyze(df): pass")
    assert h1 == h2
    assert len(h1) == 64


def test_compute_source_hash_different_for_different_code():
    assert compute_source_hash("a") != compute_source_hash("b")


def test_compute_params_hash_deterministic():
    h1 = compute_params_hash({"fast": 20, "slow": 50})
    h2 = compute_params_hash({"slow": 50, "fast": 20})
    assert h1 == h2


def test_strategy_composite_manifest_generates_id():
    manifest = StrategyCompositeManifest(
        strategy_id="sma_cross",
        strategy_version="1.0.0",
        strategy_source_hash=compute_source_hash("def x(): pass"),
        parameters_hash=compute_params_hash({"fast": 20}),
        universe_hash=compute_params_hash(["XAUUSD"]),
        execution_policy_hash=compute_params_hash({"risk": 0.01}),
        created_at="2026-11-26T10:00:00Z",
    )
    assert manifest.manifest_id is not None
    assert len(manifest.manifest_id) == 24


def test_strategy_composite_manifest_hash_changes_on_material_change():
    base = dict(
        strategy_id="sma_cross",
        strategy_version="1.0.0",
        strategy_source_hash=compute_source_hash("v1"),
        parameters_hash=compute_params_hash({"fast": 20}),
        universe_hash=compute_params_hash(["XAUUSD"]),
        execution_policy_hash=compute_params_hash({"risk": 0.01}),
        created_at="2026-11-26T10:00:00Z",
    )
    m1 = StrategyCompositeManifest(**base)
    m2 = StrategyCompositeManifest(**{**base, "strategy_version": "1.0.1"})
    assert m1.manifest_id != m2.manifest_id
