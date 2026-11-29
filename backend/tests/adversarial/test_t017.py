"""T017: unknown broker costs make Q11 insufficient, never free."""

from __future__ import annotations

from datetime import UTC, datetime

from backend.services.broker_cost_validation import (
    BrokerCostObservation,
    evaluate_broker_cost_confirmation,
)


def test_t017_unknown_costs_insufficient_evidence() -> None:
    incomplete = BrokerCostObservation(
        deal_id=123,
        account_id=42,
        environment="demo",
        symbol="EURUSD",
        closed_at=datetime(2026, 11, 29, tzinfo=UTC),
        commission_cost=0.10,
        swap_cost=None,
        spread_cost=None,
        slippage_cost=None,
        modeled_total_cost=None,
    )

    result = evaluate_broker_cost_confirmation(
        [incomplete],
        expected_account_id=42,
        expected_environment="demo",
    )

    assert result["state"] == "INSUFFICIENT_EVIDENCE"
    assert result["passed"] is False
    assert "incomplete_cost_components:123" in result["detail"]["invalid"]
