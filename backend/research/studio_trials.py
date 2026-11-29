"""Strategy Studio runs go through the trial ledger.

The Studio is where strategies are iterated by hand and parameter grids are
searched (up to 100 combinations per click): the textbook source of selection
bias. Each Studio backtest, walk-forward fold and optimizer combination is one
trial in ``exploratory:studio:<strategy>:<symbol>:<timeframe>``. The response
carries the family's search size and Deflated Sharpe, so a good-looking result
is shown next to how many attempts produced it.

Studio "out of sample" windows can be re-run at will, so they are recorded as
``validation`` (not ``holdout``): a window you can look at repeatedly is not a
holdout.
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass, field
from typing import Any, Callable

import pandas as pd

from backend.research.family_report import DSR_THRESHOLD, family_report
from backend.research.trial_ledger import Candidate, TrialLedger, TrialOutcome, TrialWindow, evaluate_candidate

_ROLE_BY_KIND = {"development_backtest": "design", "walk_forward_fold": "design"}


@dataclass(frozen=True)
class StudioTrialContext:
    strategy: str
    symbol: str
    timeframe: str
    source: str | None
    validation_kind: str
    origin: str = "studio"  # "studio" | "optimizer"
    params: dict[str, Any] = field(default_factory=dict)
    costs: dict[str, float] = field(default_factory=dict)

    @property
    def family_id(self) -> str:
        return f"exploratory:studio:{self.strategy}:{self.symbol}:{self.timeframe}".lower()

    def candidate(self) -> Candidate:
        source_hash = hashlib.sha256((self.source or "").encode("utf-8")).hexdigest()[:16]
        return Candidate(
            name=f"studio:{self.strategy}",
            config={"source_sha256": source_hash, "params": self.params, "costs": self.costs},
        )


def record_studio_backtest(
    context: StudioTrialContext,
    df: pd.DataFrame,
    compute: Callable[[list[tuple[float, Any]]], dict[str, Any]],
    *,
    ledger: TrialLedger | None = None,
) -> dict[str, Any]:
    """Run ``compute(trades_out)`` inside the ledger and return its metrics plus a bias summary.

    ``compute`` must append ``(trade_return, exit_time)`` to ``trades_out`` for every trade.
    """
    ledger = ledger or TrialLedger()
    holder: dict[str, Any] = {}

    def _run(_data: Any) -> TrialOutcome:
        trades: list[tuple[float, Any]] = []
        holder["metrics"] = compute(trades)
        return TrialOutcome(
            metrics={k: v for k, v in holder["metrics"].items() if isinstance(v, (int, float, str))},
            trade_returns=[float(r) for r, _ in trades],
            trade_closed_at=[pd.Timestamp(t).to_pydatetime() if t is not None else None for _, t in trades],
        )

    start = pd.Timestamp(df.index[0]).to_pydatetime() if len(df) else None
    end = pd.Timestamp(df.index[-1]).to_pydatetime() if len(df) else None
    candidate = context.candidate()
    trial = evaluate_candidate(
        candidate=candidate,
        family_id=context.family_id,
        window=TrialWindow(_ROLE_BY_KIND.get(context.validation_kind, "validation"), start, end),
        data={context.symbol: {context.timeframe: df}},
        run=_run,
        ledger=ledger,
        origin=context.origin,
    )
    summary = selection_summary(ledger, context.family_id, candidate, trial.trial_id)
    return {**holder["metrics"], "Selection Bias": summary}


def selection_summary(ledger: TrialLedger, family_id: str, candidate: Candidate, trial_id: str) -> dict[str, Any]:
    report = family_report(ledger, family_id, candidate.candidate_hash)
    dsr = (report.get("dsr") or {}).get("dsr")
    return {
        "Trial ID": trial_id,
        "Family": family_id,
        "Trials In Family": report["n_trials"],
        "Deflated Sharpe": None if dsr is None else round(float(dsr), 4),
        "Deflated Sharpe Passed": bool(report["dsr_passed"]),
        "Deflated Sharpe Threshold": DSR_THRESHOLD,
        "Search Exhausted": bool(report["search_exhausted"]),
        "Promotion Eligible": False,  # exploratory: a pre-registered family is required
    }
