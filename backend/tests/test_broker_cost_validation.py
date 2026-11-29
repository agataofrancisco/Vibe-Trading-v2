from datetime import UTC, datetime, timedelta

from backend.services.broker_cost_validation import (
    BrokerCostObservation,
    evaluate_broker_cost_confirmation,
)


def _row(deal_id: int, *, modeled: float = 1.0, fixture: bool = False) -> BrokerCostObservation:
    return BrokerCostObservation(
        deal_id=deal_id,
        account_id=7,
        environment="demo",
        symbol="EURUSD",
        closed_at=datetime(2026, 1, 1, tzinfo=UTC) + timedelta(minutes=deal_id),
        commission_cost=0.20,
        swap_cost=0.10,
        spread_cost=0.50,
        slippage_cost=0.20,
        modeled_total_cost=modeled,
        fixture=fixture,
    )


def test_cost_confirmation_passes_only_for_sufficient_real_homogeneous_history() -> None:
    result = evaluate_broker_cost_confirmation(
        [_row(i) for i in range(1, 21)],
        expected_account_id=7,
        expected_environment="demo",
    )
    assert result["state"] == "PASS"
    assert result["detail"]["relative_error"] == 0.0


def test_cost_confirmation_fails_for_material_model_mismatch() -> None:
    result = evaluate_broker_cost_confirmation(
        [_row(i, modeled=2.0) for i in range(1, 21)],
        expected_account_id=7,
        expected_environment="demo",
    )
    assert result["state"] == "FAIL"
    assert result["detail"]["relative_error"] == 1.0


def test_cost_confirmation_rejects_fixture_and_cross_account_rows() -> None:
    foreign = _row(2)
    foreign = BrokerCostObservation(**{**foreign.__dict__, "account_id": 8})
    result = evaluate_broker_cost_confirmation(
        [_row(1, fixture=True), foreign],
        expected_account_id=7,
        expected_environment="demo",
        min_observations=1,
    )
    assert result["state"] == "INSUFFICIENT_EVIDENCE"
    assert "fixture:1" in result["detail"]["invalid"]
    assert "account_mismatch:2" in result["detail"]["invalid"]
