"""Per-family selection-bias report computed only from the trial ledger.

``N`` (search size) and the dispersion of trial Sharpes come from the recorded
trials, never from the caller. Holdout trials are reported separately and do not
count toward the search: they measure what survived it.
"""

from __future__ import annotations

from typing import Any

import numpy as np

from backend.research.statistics import (
    deflated_sharpe_from_estimate,
    deflated_sharpe_ratio,
    evaporation_curve,
    moments,
    probability_of_backtest_overfitting,
)
from backend.research.trial_ledger import EXPLORATORY_PREFIX, TrialLedger, TrialRecord

DSR_THRESHOLD = 0.95  # statistical-edge-protocol Q7
PBO_THRESHOLD = 0.20  # statistical-edge-protocol Q8
PBO_PARTITIONS = 16


def trial_sharpe(trial: TrialRecord) -> float | None:
    """Per-trade Sharpe of a trial; historical imports carry an estimate instead."""
    if trial.trade_returns:
        return moments(trial.trade_returns).sharpe
    estimate = trial.metrics.get("sharpe_estimate")
    return float(estimate) if estimate is not None else None


def _search_trials(trials: list[TrialRecord]) -> list[TrialRecord]:
    return [t for t in trials if t.counts and t.window.get("role") != "holdout" and t.scenario == "base"]


def _candidate_returns(trials: list[TrialRecord], candidate_hash: str) -> list[float]:
    out: list[float] = []
    for trial in trials:
        if trial.candidate_hash == candidate_hash:
            out.extend(trial.trade_returns)
    return out


def _dsr_from_estimates(
    trials: list[TrialRecord], candidate_hash: str, n_trials: int, sharpes: list[float | None]
) -> dict[str, Any] | None:
    """Historical trials kept only aggregates: use the best estimate of the candidate."""
    own = [(trial_sharpe(t), int(t.metrics.get("trades") or 0)) for t in trials if t.candidate_hash == candidate_hash]
    own = [(s, n) for s, n in own if s is not None and n >= 2]
    if not own:
        return None
    sharpe, n_obs = max(own, key=lambda pair: pair[0])
    return {**deflated_sharpe_from_estimate(sharpe, n_obs, n_trials, sharpes).to_dict(), "basis": "estimate"}


def _pbo_matrix(trials: list[TrialRecord]) -> tuple[np.ndarray, list[str]]:
    """Days x candidates matrix of daily net R (0 on days without closed trades)."""
    per_candidate: dict[str, dict[str, float]] = {}
    for trial in trials:
        series = per_candidate.setdefault(trial.candidate_hash, {})
        for day, value in trial.daily_returns.items():
            series[day] = series.get(day, 0.0) + float(value)
    candidates = sorted(c for c, s in per_candidate.items() if s)
    days = sorted({d for c in candidates for d in per_candidate[c]})
    matrix = np.array([[per_candidate[c].get(d, 0.0) for c in candidates] for d in days], dtype=float)
    return matrix.reshape(len(days), len(candidates)), candidates


def family_report(ledger: TrialLedger, family_id: str, selected_candidate: str | None = None) -> dict[str, Any]:
    trials = ledger.trials(family_id)
    state = ledger.family_state(family_id)
    search = _search_trials(trials)
    sharpes = [trial_sharpe(t) for t in search]
    n_trials = len(search)

    selected = selected_candidate
    if selected is None and search:
        scored = [(s, t) for s, t in zip(sharpes, search) if s is not None]
        if scored:
            selected = max(scored, key=lambda pair: pair[0])[1].candidate_hash

    dsr = None
    if selected is not None:
        returns = _candidate_returns(search, selected)
        if returns:
            dsr = {**deflated_sharpe_ratio(returns, n_trials, sharpes).to_dict(), "basis": "trade_returns"}
        else:
            dsr = _dsr_from_estimates(search, selected, n_trials, sharpes)

    matrix, pbo_candidates = _pbo_matrix(search)
    pbo = probability_of_backtest_overfitting(matrix, PBO_PARTITIONS).to_dict()

    curve = evaporation_curve(sharpes)
    search_exhausted = bool(curve) and curve[-1]["threshold"] >= curve[-1]["best_sharpe"]

    holdout = [
        {
            "candidate_hash": t.candidate_hash,
            "scenario": t.scenario,
            "sharpe": trial_sharpe(t),
            "trades": len(t.trade_returns),
            "metrics": t.metrics,
        }
        for t in trials
        if t.counts and t.window.get("role") == "holdout"
    ]

    exploratory = family_id.startswith(EXPLORATORY_PREFIX)
    dsr_value = dsr.get("dsr") if dsr else None
    pbo_value = pbo.get("pbo")
    return {
        "family_id": family_id,
        "exploratory": exploratory,
        "state": state,
        "n_trials": n_trials,
        "n_recorded": len(trials),
        "n_invalid_leakage": sum(1 for t in trials if t.status == "invalid_leakage"),
        "selected_candidate": selected,
        "dsr": dsr,
        "dsr_passed": dsr_value is not None and dsr_value >= DSR_THRESHOLD,
        "pbo": pbo,
        "pbo_candidates": pbo_candidates,
        "pbo_passed": pbo_value is not None and pbo_value <= PBO_THRESHOLD,
        "evaporation": curve,
        "search_exhausted": search_exhausted,
        "holdout": holdout,
        "promotion_eligible": not exploratory and not state.get("invalidated"),
        "recommendation": (
            "stop searching: the deflation threshold has caught up with the best result"
            if search_exhausted
            else None
        ),
    }


__all__ = ["DSR_THRESHOLD", "PBO_THRESHOLD", "family_report", "trial_sharpe"]
