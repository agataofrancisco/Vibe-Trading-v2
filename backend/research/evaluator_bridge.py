"""Glue between the replay-based evaluators and the trial ledger.

Keeps the ledger logic out of ``backend.agents.quant_evaluation``: a replay is
run *inside* :func:`evaluate_candidate`, so its metrics exist only once the
trial is recorded; P7/P8 are derived from the family report.
"""

from __future__ import annotations

from typing import Any, Callable, Mapping

import pandas as pd

from backend.research.family_report import DSR_THRESHOLD, PBO_THRESHOLD, family_report
from backend.research.trial_ledger import Candidate, TrialLedger, TrialOutcome, TrialWindow, evaluate_candidate

Frames = Mapping[str, Mapping[str, pd.DataFrame]]


def outcome_from_trades(metrics: Mapping[str, Any], trades: list[Mapping[str, Any]]) -> TrialOutcome:
    """Build a ledger outcome from replay trade dicts (``net_r`` + ``closed_at``)."""
    closed = [t for t in trades if not t.get("unresolved") and t.get("closed_at") is not None]
    return TrialOutcome(
        metrics=dict(metrics),
        trade_returns=[float(t["net_r"]) for t in closed],
        trade_closed_at=[pd.Timestamp(t["closed_at"]).to_pydatetime() for t in closed],
    )


def data_window(data: Frames) -> tuple[Any, Any]:
    frames = [df for tf_map in data.values() for df in tf_map.values() if len(df)]
    if not frames:
        return None, None
    return min(df.index[0] for df in frames).to_pydatetime(), max(df.index[-1] for df in frames).to_pydatetime()


def run_recorded(
    *,
    run_replay: Callable[[], dict[str, Any]],
    trades_of: Callable[[dict[str, Any]], list[Mapping[str, Any]]],
    candidate: Candidate,
    ledger: TrialLedger,
    family_id: str,
    data: Frames,
    window_role: str,
    scenario: str,
    origin: str = "evaluator",
) -> dict[str, Any]:
    """Run a replay through the ledger and return its raw result."""
    holder: dict[str, Any] = {}

    def _run(_data: Frames) -> TrialOutcome:
        holder["result"] = run_replay()
        return outcome_from_trades(holder["result"].get("metrics", {}), trades_of(holder["result"]))

    start, end = data_window(data)
    evaluate_candidate(
        candidate=candidate,
        family_id=family_id,
        window=TrialWindow(window_role, start, end),
        data=data,
        run=_run,
        ledger=ledger,
        origin=origin,
        scenario=scenario,
    )
    return holder["result"]


def freeze_arms(ledger: TrialLedger, family_id: str, arms: list[str]) -> None:
    """Freeze the arms before the holdout; if already frozen the ledger enforces them."""
    if not ledger.family_state(family_id)["frozen"]:
        ledger.freeze_family(family_id, sorted(arms))


def selection_criteria(
    ledger: TrialLedger | None, family_id: str | None, selected_candidate: str | None
) -> tuple[list[dict[str, Any]], dict[str, Any] | None]:
    """P7 (Deflated Sharpe) and P8 (PBO) from the ledger; NOT_RUN without one."""
    p7 = {"id": "P7", "name": "Deflated Sharpe", "threshold": f">= {DSR_THRESHOLD}"}
    p8 = {"id": "P8", "name": "Probability of backtest overfitting", "threshold": f"<= {PBO_THRESHOLD}"}
    if ledger is None or family_id is None:
        reason = "no trial ledger: the search size is unknown"
        return [
            {**p7, "passed": False, "value": None, "state": "NOT_RUN", "reason": reason},
            {**p8, "passed": False, "value": None, "state": "NOT_RUN", "reason": reason},
        ], None
    report = family_report(ledger, family_id, selected_candidate)
    dsr = (report.get("dsr") or {}).get("dsr")
    pbo = (report.get("pbo") or {}).get("pbo")

    def _state(value: Any, passed: bool) -> str:
        return "INSUFFICIENT_EVIDENCE" if value is None else ("PASS" if passed else "FAIL")

    criteria = [
        {**p7, "passed": bool(report["dsr_passed"]), "value": dsr, "n_trials": report["n_trials"],
         "state": _state(dsr, report["dsr_passed"])},
        {**p8, "passed": bool(report["pbo_passed"]), "value": pbo, "state": _state(pbo, report["pbo_passed"]),
         "reason": (report.get("pbo") or {}).get("reason")},
    ]
    return criteria, report
