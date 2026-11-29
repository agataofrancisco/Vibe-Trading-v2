"""Import the backtests already run (``docs/research/*.json``) as historical trials.

Those runs were part of the search: every variant tried (v2 ... v7, no_pause,
5000-bar, ...) raises the bar the next result has to clear. They only kept
aggregate metrics, so each trial carries a two-point Sharpe estimate (all wins
at the average win, all losses at the average loss) instead of trade returns.
That is enough to count N and the dispersion of Sharpes; it is flagged as an
estimate.

Families group one search: same agents and primary timeframe.
"""

from __future__ import annotations

import json
import math
from datetime import datetime
from pathlib import Path
from typing import Any, Iterable

from backend.core.clock import FrozenClock
from backend.research.trial_ledger import Candidate, TrialLedger, TrialOutcome, TrialWindow, evaluate_candidate

ROOT = Path(__file__).resolve().parents[2]
DEFAULT_SOURCES = ROOT / "docs" / "research"


def two_point_sharpe(metrics: dict[str, Any]) -> float | None:
    """Per-trade Sharpe estimate from wins/losses and gross profit/loss in R."""
    try:
        wins, losses = int(metrics.get("wins") or 0), int(metrics.get("losses") or 0)
        gross_profit, gross_loss = float(metrics.get("gross_profit_r") or 0), float(metrics.get("gross_loss_r") or 0)
    except (TypeError, ValueError):
        return None
    n = wins + losses
    if n < 2 or wins == 0 or losses == 0:
        return None
    avg_win, avg_loss = gross_profit / wins, -gross_loss / losses
    mean = (gross_profit - gross_loss) / n
    variance = (wins * (avg_win - mean) ** 2 + losses * (avg_loss - mean) ** 2) / (n - 1)
    return mean / math.sqrt(variance) if variance > 0 else None


def _family(payload: dict[str, Any], entry: dict[str, Any], walk_forward: bool) -> str:
    agents = entry.get("agents") or ([entry["agent"]] if entry.get("agent") else payload.get("agents") or ["unknown"])
    timeframe = str(entry.get("primary_timeframe") or payload.get("primary_timeframe") or "na").lower()
    kind = "walk_forward" if walk_forward else "pipeline"
    return f"exploratory:history:{kind}:{'+'.join(sorted(agents))}:{timeframe}"


def _entries(path: Path) -> Iterable[tuple[str, dict[str, Any], dict[str, Any], bool]]:
    payload = json.loads(path.read_text(encoding="utf-8"))
    results = payload.get("results") or {}
    walk_forward = "walk_forward" in path.stem
    for key, entry in results.items():
        if isinstance(entry, dict):
            yield key, payload, entry, walk_forward


def _clock_for(payload: dict[str, Any]) -> FrozenClock:
    fetched = payload.get("fetched_at")
    try:
        return FrozenClock(datetime.fromisoformat(str(fetched)))
    except (TypeError, ValueError):
        return FrozenClock(datetime(1970, 1, 1))


def import_history(ledger: TrialLedger, sources: Path = DEFAULT_SOURCES) -> dict[str, int]:
    """Record each historical (file, symbol/agent) backtest once. Idempotent."""
    already = {
        (t.candidate_config.get("source_file"), t.candidate_config.get("source_key"))
        for t in ledger.trials()
        if t.origin == "manual"
    }
    counts: dict[str, int] = {}
    for path in sorted(sources.glob("multi_agent*.json")):
        for key, payload, entry, walk_forward in _entries(path):
            if (path.name, key) in already:
                continue
            family = _family(payload, entry, walk_forward)
            config = {
                "variant": path.stem,
                "source_file": path.name,
                "source_key": key,
                "agents": entry.get("agents") or entry.get("agent"),
                "jev_mode": payload.get("jev_mode"),
                "loss_streak_limit": payload.get("loss_streak_limit"),
                "enforce_kill_switch": payload.get("enforce_kill_switch"),
                "cost_model": payload.get("cost_model"),
            }
            metrics = dict(entry.get("metrics") or {})

            def _run(_data, entry=entry, metrics=metrics, key=key, path=path) -> TrialOutcome:
                if "error" in entry and not metrics:
                    raise RuntimeError(f"historical run failed: {entry['error']}")
                return TrialOutcome(
                    metrics={
                        **metrics,
                        "sharpe_estimate": two_point_sharpe(metrics),
                        "sharpe_basis": "two_point_estimate_from_aggregates",
                        "source_file": path.name,
                        "source_key": key,
                        "symbol": entry.get("symbol") or key,
                    }
                )

            try:
                evaluate_candidate(
                    candidate=Candidate(f"history:{path.stem}", config),
                    family_id=family,
                    window=TrialWindow("design"),
                    data={},
                    run=_run,
                    ledger=ledger,
                    origin="manual",
                    clock=_clock_for(payload),
                )
            except RuntimeError:
                pass  # recorded as status="error"; does not count toward N
            counts[family] = counts.get(family, 0) + 1
    return counts
