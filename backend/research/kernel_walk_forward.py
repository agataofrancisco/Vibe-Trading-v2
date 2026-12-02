"""Walk-forward over the replay kernel, recorded in the trial ledger.

Replaces the legacy ``pipeline_replay.replay_pipeline_walk_forward`` (which
filled at the signal close). Like the legacy runner it replays ONE continuous
event loop from the first fold's test start to the end, so positions near a fold
boundary are handled once; trades are attributed to folds by entry time. The
whole run is one trial.
"""

from __future__ import annotations

from typing import Any, Callable, Mapping

import pandas as pd

from backend.agents.agent_replay import closed_trade_dicts, run_agent_replay
from backend.agents.replay_state import CostModel
from backend.agents.walk_forward import _walk_forward_windows
from backend.domain.models import EngineConfig
from backend.research.backtest_diagnostics import summarize_replay
from backend.research.evaluator_bridge import outcome_from_trades
from backend.research.model_arms import attach_counterfactuals, compare_arms
from backend.research.trial_ledger import Candidate, TrialLedger, TrialRecord, TrialWindow, evaluate_candidate
from backend.services.broker_reality import InstrumentReality


def walk_forward_on_kernel(
    symbol: str,
    frames: Mapping[str, pd.DataFrame],
    config: EngineConfig,
    *,
    agents_factory: Callable[[], list],
    primary_timeframe: str,
    folds: int,
    cost_model: CostModel,
    ledger: TrialLedger,
    family_id: str,
    starting_equity: float = 10.0,
    jev_mode: str = "deterministic",
    jev_client: Any = None,
    analyst_client: Any = None,
    lookback: int = 300,
    min_train_bars: int = 100,
    min_test_bars: int = 30,
    candidate_config: Mapping[str, Any] | None = None,
    proposal_counts: Mapping[str, int] | None = None,
    instrument_realities: Mapping[str, InstrumentReality] | None = None,
    require_broker_reality: bool = False,
) -> tuple[dict[str, Any], TrialRecord]:
    primary = frames[primary_timeframe]
    windows = _walk_forward_windows(
        len(primary), folds=folds, min_train_bars=min_train_bars, min_test_bars=min_test_bars
    )
    first_test = windows[0][1]
    warm_start = max(0, first_test - lookback)
    start_ts = primary.index[warm_start]
    data = {symbol: {tf: df[df.index >= start_ts] if tf == primary_timeframe else df for tf, df in frames.items()}}
    holder: dict[str, Any] = {}

    def _run(_data):
        holder["result"] = run_agent_replay(
            data,
            config=config,
            agents=agents_factory(),
            cost_model=cost_model,
            starting_equity=starting_equity,
            primary_timeframe=primary_timeframe,
            jev_mode=jev_mode,
            jev_client=jev_client,
            analyst_client=analyst_client,
            lookback=lookback,
            warmup_bars=first_test - warm_start,
            instrument_realities=instrument_realities,
            require_broker_reality=require_broker_reality,
        )
        return outcome_from_trades(holder["result"].metrics, closed_trade_dicts(holder["result"]))

    trial = evaluate_candidate(
        candidate=Candidate("kernel_walk_forward", {**dict(candidate_config or {}), "symbol": symbol,
                                                    "primary": primary_timeframe, "folds": folds}),
        family_id=family_id,
        window=TrialWindow("design", primary.index[first_test].to_pydatetime(), primary.index[-1].to_pydatetime()),
        data=data,
        run=_run,
        ledger=ledger,
        origin="script",
    )
    return _payload(symbol, holder["result"], primary, windows, primary_timeframe, cost_model,
                    proposal_counts or {}), trial


def _payload(symbol, result, primary, windows, primary_timeframe, cost_model,
             proposal_counts: Mapping[str, int]) -> dict[str, Any]:
    m = dict(result.metrics)
    trades = result.trades
    closed = [t for t in trades if t.closed_at is not None]
    n = len(closed)
    fold_rows = []
    for number, (train_end, test_start, test_end) in enumerate(windows, start=1):
        lo, hi = primary.index[test_start], primary.index[test_end - 1]
        if lo.tzinfo is not None:
            lo = lo.tz_convert("UTC").tz_localize(None)
            hi = hi.tz_convert("UTC").tz_localize(None)
        in_fold = [t for t in closed if lo <= pd.Timestamp(t.opened_at) <= hi]
        fold_rows.append({
            "fold": number, "train_bars": train_end, "test_bars": test_end - test_start,
            "test_start": lo.isoformat(), "test_end": hi.isoformat(),
            "trades": len(in_fold), "net_r": sum(t.net_r for t in in_fold),
        })
    rejected = [d for d in result.decisions if not d.get("approved")]
    # Same proposals, same costs: what each filter (code / Jev / Jev+DeepSeek)
    # would have earned, including proposals that were never executed.
    traces = attach_counterfactuals(result.decision_traces, primary, float(cost_model.total_bps))
    return {
        "symbol": symbol,
        "agents": list(result.agents),
        "primary_timeframe": primary_timeframe,
        "engine": "GlobalReplayEngine+ReplayPipelineDriver (next-bar entry)",
        "cost_model": cost_model.to_dict(),
        "starting_equity": result.starting_equity,
        "ending_equity": result.ending_equity,
        "realized_equity": result.realized_equity,
        "folds": fold_rows,
        "metrics": {**m, "avg_cost_r": (m.get("cost_r_total", 0.0) / n) if n else 0.0},
        "gross_metrics": {"expectancy_r": (m.get("gross_r_total", 0.0) / n) if n else 0.0},
        "stats": {
            "decisions": len(result.decisions),
            "orchestrator_rejected": int(m.get("orchestrator_rejected", 0)),
            "orchestrator_reasons": m.get("orchestrator_reasons", {}),
            "risk_rejected": len(rejected),
            "unresolved": len(result.unresolved),
        },
        "equity_metrics": {
            "starting_equity": result.starting_equity,
            "realized_equity": result.realized_equity,
            "unrealized_pnl": m.get("mtm_pnl_currency", 0.0),
            "ending_equity": result.ending_equity,
            "realized_return_pct": (result.realized_equity / result.starting_equity - 1.0) * 100.0
            if result.starting_equity > 0 else 0.0,
            "return_pct": (result.ending_equity / result.starting_equity - 1.0) * 100.0
            if result.starting_equity > 0 else 0.0,
        },
        "kill_switch_triggered": any("kill_switch" in str(d.get("reasons")) for d in result.decisions),
        "resolved_trades": n,
        "trades": closed_trade_dicts(result),
        "cancelled_intents": list(result.cancelled_intents),
        "decision_traces": traces,
        "model_arms": compare_arms(traces),
        "diagnostics": summarize_replay(result, proposal_counts),
    }
