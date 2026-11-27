"""Tests for promotion governance (secure-research-and-promotion)."""

from datetime import UTC, datetime
from pathlib import Path
import tempfile

import pytest

from backend.services.promotion_governance import (
    PromotionError,
    PromotionRecord,
    PromotionStore,
    promote_strategy,
    is_strategy_eligible,
    revoke_strategy_promotion,
)


def _make_store(tmp_path) -> PromotionStore:
    return PromotionStore(db_path=str(Path(tmp_path) / "test_promotion.db"))


def test_record_promotion():
    store = _make_store(tempfile.mkdtemp())
    record = store.record_promotion(
        version="v1",
        strategy_id="strategy-a",
        source_hash="abc123",
        operator="operateur",
        reason="Good backtest performance",
        window="2026-01-01 to 2026-01-31",
        metrics={"expectancy_r": 0.5, "win_rate": 0.6},
        policy_version="policy-v1",
    )
    assert record.version == "v1"
    assert record.strategy_id == "strategy-a"
    assert record.source_hash == "abc123"
    assert record.operator == "operateur"
    assert record.reason == "Good backtest performance"
    assert record.window == "2026-01-01 to 2026-01-31"
    assert record.metrics["expectancy_r"] == 0.5
    assert record.policy_version == "policy-v1"
    assert record.is_eligible is True


def test_is_eligible_after_promotion():
    store = _make_store(tempfile.mkdtemp())
    store.record_promotion(
        version="v1",
        strategy_id="strategy-a",
        source_hash="abc123",
        operator="operateur",
        reason="test",
        window="2026-01-01 to 2026-01-31",
        metrics={},
        policy_version="policy-v1",
    )
    assert store.is_eligible(
        strategy_id="strategy-a", version="v1", source_hash="abc123"
    ) is True


def test_is_not_eligible_without_promotion():
    store = _make_store(tempfile.mkdtemp())
    assert store.is_eligible(
        strategy_id="strategy-a", version="v1", source_hash="abc123"
    ) is False


def test_is_not_eligible_with_wrong_hash():
    store = _make_store(tempfile.mkdtemp())
    store.record_promotion(
        version="v1",
        strategy_id="strategy-a",
        source_hash="abc123",
        operator="operateur",
        reason="test",
        window="2026-01-01 to 2026-01-31",
        metrics={},
        policy_version="policy-v1",
    )
    assert store.is_eligible(
        strategy_id="strategy-a", version="v1", source_hash="wrong456"
    ) is False


def test_revoke_promotion():
    store = _make_store(tempfile.mkdtemp())
    store.record_promotion(
        version="v1",
        strategy_id="strategy-a",
        source_hash="abc123",
        operator="operateur",
        reason="test",
        window="2026-01-01 to 2026-01-31",
        metrics={},
        policy_version="policy-v1",
    )
    assert store.is_eligible(strategy_id="strategy-a", version="v1") is True

    store.revoke(
        strategy_id="strategy-a",
        version="v1",
        operator="operateur",
        reason="Policy violation",
    )
    assert store.is_eligible(strategy_id="strategy-a", version="v1") is False


def test_get_latest():
    store = _make_store(tempfile.mkdtemp())
    store.record_promotion(
        version="v1",
        strategy_id="strategy-a",
        source_hash="hash1",
        operator="op1",
        reason="first",
        window="2026-01-01 to 2026-01-15",
        metrics={"r": 0.5},
        policy_version="p1",
    )
    store.record_promotion(
        version="v2",
        strategy_id="strategy-a",
        source_hash="hash2",
        operator="op2",
        reason="second",
        window="2026-02-01 to 2026-02-15",
        metrics={"r": 0.6},
        policy_version="p2",
    )
    latest = store.get_latest(strategy_id="strategy-a")
    assert latest is not None
    assert latest.version == "v2"
    assert latest.source_hash == "hash2"


def test_list_promotions():
    store = _make_store(tempfile.mkdtemp())
    store.record_promotion(
        version="v1",
        strategy_id="strategy-a",
        source_hash="hash1",
        operator="op1",
        reason="first",
        window="2026-01-01 to 2026-01-15",
        metrics={},
        policy_version="p1",
    )
    store.record_promotion(
        version="v2",
        strategy_id="strategy-b",
        source_hash="hash2",
        operator="op2",
        reason="second",
        window="2026-02-01 to 2026-02-15",
        metrics={},
        policy_version="p2",
    )
    all_promos = store.list_promotions()
    assert len(all_promos) == 2
    strategy_a_promos = store.list_promotions(strategy_id="strategy-a")
    assert len(strategy_a_promos) == 1


def test_promote_strategy_convenience():
    record = promote_strategy(
        strategy_id="strategy-x",
        version="v1",
        source_hash="hash-xyz",
        operator="operateur",
        reason="Meets all criteria",
        window="2026-01-01 to 2026-01-31",
        metrics={"expectancy_r": 0.3},
        policy_version="policy-v2",
    )
    assert record.version == "v1"
    assert record.strategy_id == "strategy-x"
    assert is_strategy_eligible(
        strategy_id="strategy-x", version="v1", source_hash="hash-xyz"
    ) is True


def test_promotion_record_is_frozen():
    record = PromotionRecord(
        version="v1",
        strategy_id="strategy-a",
        source_hash="hash",
        operator="op",
        reason="test",
        window="2026-01-01 to 2026-01-15",
        metrics={},
        policy_version="p1",
        promoted_at=datetime(2026, 1, 15, 10, 0, tzinfo=UTC),
    )
    with pytest.raises(Exception):
        record.version = "v2"
