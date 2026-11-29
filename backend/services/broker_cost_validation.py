"""Broker-observed execution-cost evidence used by Q11/T017.

The replay cost model is an assumption until it is compared with immutable
cTrader deal observations.  This module deliberately cannot turn a fixture,
an operator-entered number, or incomplete deal data into a confirmation.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from statistics import mean
from typing import Any, Iterable, Literal


CostEvidenceState = Literal["PASS", "FAIL", "INSUFFICIENT_EVIDENCE"]


@dataclass(frozen=True)
class BrokerCostObservation:
    """One closed, broker-reported execution with every modeled cost present.

    Amounts are positive account-currency costs.  `source` must identify the
    read-only cTrader history path; callers normalize cTrader's signed
    commission/swap values before constructing this object.
    """

    deal_id: int
    account_id: int
    environment: Literal["demo", "live"]
    symbol: str
    closed_at: datetime
    commission_cost: float | None
    swap_cost: float | None
    spread_cost: float | None
    slippage_cost: float | None
    modeled_total_cost: float | None
    source: str = "ctrader_deal_history"
    fixture: bool = False

    @property
    def observed_total_cost(self) -> float | None:
        values = (self.commission_cost, self.swap_cost, self.spread_cost, self.slippage_cost)
        if any(value is None for value in values):
            return None
        return sum(abs(float(value)) for value in values if value is not None)


def evaluate_broker_cost_confirmation(
    observations: Iterable[BrokerCostObservation],
    *,
    expected_account_id: int | None,
    expected_environment: str | None,
    min_observations: int = 20,
    relative_error_tolerance: float = 0.25,
) -> dict[str, Any]:
    """Evaluate Q11 without fabricating a broker-cost confirmation.

    A pass requires a bounded, homogeneous set of at least
    ``min_observations`` real history records, all four modeled cost components
    and model-vs-observed aggregate error within tolerance.  Missing evidence
    is *insufficient*, not a passing zero-cost default.
    """

    rows = list(observations)
    invalid: list[str] = []
    if expected_account_id is None or int(expected_account_id) <= 0:
        invalid.append("expected_account_missing")
    expected_env = str(expected_environment or "").strip().lower()
    if expected_env not in {"demo", "live"}:
        invalid.append("expected_environment_missing")
    if int(min_observations) <= 0:
        raise ValueError("min_observations must be positive")
    if not 0.0 <= float(relative_error_tolerance) <= 1.0:
        raise ValueError("relative_error_tolerance must be between 0 and 1")

    usable: list[BrokerCostObservation] = []
    for row in rows:
        if row.fixture:
            invalid.append(f"fixture:{row.deal_id}")
            continue
        if row.source != "ctrader_deal_history":
            invalid.append(f"untrusted_source:{row.deal_id}")
            continue
        if expected_account_id is not None and row.account_id != int(expected_account_id):
            invalid.append(f"account_mismatch:{row.deal_id}")
            continue
        if expected_env and row.environment != expected_env:
            invalid.append(f"environment_mismatch:{row.deal_id}")
            continue
        if row.deal_id <= 0 or row.observed_total_cost is None or row.modeled_total_cost is None:
            invalid.append(f"incomplete_cost_components:{row.deal_id}")
            continue
        if float(row.modeled_total_cost) < 0:
            invalid.append(f"negative_modeled_cost:{row.deal_id}")
            continue
        usable.append(row)

    detail: dict[str, Any] = {
        "required_observations": int(min_observations),
        "submitted_observations": len(rows),
        "usable_observations": len(usable),
        "invalid": invalid,
        "account_id": expected_account_id,
        "environment": expected_env or None,
        "relative_error_tolerance": float(relative_error_tolerance),
    }
    if invalid or len(usable) < int(min_observations):
        return {
            "criterion": "Q11",
            "state": "INSUFFICIENT_EVIDENCE",
            "passed": False,
            "detail": detail,
        }

    observed = [float(row.observed_total_cost or 0.0) for row in usable]
    modeled = [float(row.modeled_total_cost or 0.0) for row in usable]
    total_observed = sum(observed)
    total_modeled = sum(modeled)
    denominator = max(total_observed, 1e-12)
    relative_error = abs(total_modeled - total_observed) / denominator
    detail.update(
        {
            "observed_total_cost": total_observed,
            "modeled_total_cost": total_modeled,
            "mean_observed_cost": mean(observed),
            "mean_modeled_cost": mean(modeled),
            "relative_error": relative_error,
            "deal_ids": [row.deal_id for row in usable],
        }
    )
    state: CostEvidenceState = "PASS" if relative_error <= relative_error_tolerance else "FAIL"
    return {"criterion": "Q11", "state": state, "passed": state == "PASS", "detail": detail}
