"""Counterfactual outcomes and paired model arms over identical proposals.

Every traced proposal (executed or not) is simulated on the primary series
with one fixed protocol, so filters can be compared on the *same* proposals:

* entry at the open of the first bar after the signal bar;
* stop wins when a bar touches both stop and target (adverse);
* a gap through the stop exits at the open (adverse); targets are capped;
* positions still open after ``max_bars`` exit at that bar's close;
* round-trip cost ``total_bps`` of the replay cost model, in R.

Arms: ``A_deterministic`` = every proposal that passed the setup gate;
``B_jev`` = Jev recommendation (before DeepSeek) is not ``reject``;
``C_jev_deepseek`` = the final verdict is executable after the veto policy.
The counterfactual ignores sizing and portfolio caps: it ranks filters, it is
not a PnL claim.  ``*_no_overlap`` keeps one open position per symbol.
"""

from __future__ import annotations

from typing import Any, Callable, Iterable

import pandas as pd

DEFAULT_MAX_BARS = 96 * 5  # five trading days of M15 bars
NON_EXECUTABLE = {"reject", "abstain", "manual_review"}
# Orchestrator/Risk-Gate reasons that come from the model verdict (not from caps).
MODEL_REASONS = {
    "jev_rejected",
    "jev_abstained",
    "manual_review_divergence",
    "below_jev_probability",
    "reject:jev_reject",
    "reject:jev_zero_size",
}


def _naive_index(frame: pd.DataFrame) -> pd.DatetimeIndex:
    index = pd.DatetimeIndex(frame.index)
    return index.tz_convert("UTC").tz_localize(None) if index.tz is not None else index


def simulate_counterfactual(
    trace: dict[str, Any],
    frame: pd.DataFrame,
    total_bps: float,
    *,
    max_bars: int = DEFAULT_MAX_BARS,
) -> dict[str, Any]:
    signal = trace.get("bar_timestamp") or trace.get("time")
    if signal is None:
        return {"status": "no_timestamp"}
    index = _naive_index(frame)
    start = int(index.searchsorted(pd.Timestamp(signal).tz_localize(None), side="right"))
    if start >= len(frame):
        return {"status": "no_future_bars"}

    long = trace["direction"] == "long"
    stop, target = float(trace["stop_loss"]), float(trace["take_profit"])
    risk = abs(float(trace["entry"]) - stop)
    if risk <= 0:
        return {"status": "invalid_risk"}
    bars = frame.iloc[start : start + max_bars]
    fill = float(bars["open"].iloc[0])
    exit_price, reason, closed_at = float(bars["close"].iloc[-1]), "timeout", index[start + len(bars) - 1]
    for offset, (_, bar) in enumerate(bars.iterrows()):
        opened, high, low = float(bar["open"]), float(bar["high"]), float(bar["low"])
        if long:
            if opened <= stop or low <= stop:
                exit_price, reason = min(opened, stop), "stop"
            elif high >= target:
                exit_price, reason = target, "target"
        else:
            if opened >= stop or high >= stop:
                exit_price, reason = max(opened, stop), "stop"
            elif low <= target:
                exit_price, reason = target, "target"
        if reason != "timeout" or offset == len(bars) - 1:
            closed_at = index[start + offset]
            break
    gross_r = ((exit_price - fill) if long else (fill - exit_price)) / risk
    cost_r = fill * float(total_bps) / 10_000.0 / risk
    return {
        "status": "resolved" if reason != "timeout" or len(bars) == max_bars else "open_at_end",
        "exit_reason": reason,
        "fill": fill,
        "exit": exit_price,
        "opened_at": index[start].isoformat(),
        "closed_at": pd.Timestamp(closed_at).isoformat(),
        "gross_r": gross_r,
        "cost_r": cost_r,
        "net_r": gross_r - cost_r,
    }


def attach_counterfactuals(
    traces: Iterable[dict[str, Any]],
    frame: pd.DataFrame,
    total_bps: float,
    *,
    max_bars: int = DEFAULT_MAX_BARS,
) -> list[dict[str, Any]]:
    return [
        {**trace, "counterfactual": simulate_counterfactual(trace, frame, total_bps, max_bars=max_bars)}
        for trace in traces
    ]


def _jev(trace: dict[str, Any]) -> dict[str, Any]:
    return trace.get("jev") or {}


def _arm_deterministic(trace: dict[str, Any]) -> bool:
    return True


def _model_reasons(trace: dict[str, Any]) -> set[str]:
    return MODEL_REASONS.intersection(trace.get("reasons") or ())


def _arm_jev(trace: dict[str, Any]) -> bool:
    # The probability threshold is applied to the (pre-analyst) Jev score too.
    return (
        _jev(trace).get("jev_recommendation", "reject") != "reject"
        and "below_jev_probability" not in _model_reasons(trace)
    )


def _arm_jev_deepseek(trace: dict[str, Any]) -> bool:
    jev = _jev(trace)
    veto_class = (jev.get("signals") or {}).get("veto_class")
    return (
        jev.get("recommendation", "reject") != "reject"
        and veto_class not in NON_EXECUTABLE
        and not _model_reasons(trace)
    )


ARMS: dict[str, Callable[[dict[str, Any]], bool]] = {
    "A_deterministic": _arm_deterministic,
    "B_jev": _arm_jev,
    "C_jev_deepseek": _arm_jev_deepseek,
}


def _no_overlap(trades: list[dict[str, Any]]) -> list[dict[str, Any]]:
    busy_until: dict[str, str] = {}
    kept = []
    for trade in sorted(trades, key=lambda item: item["counterfactual"]["opened_at"]):
        outcome = trade["counterfactual"]
        if outcome["opened_at"] < busy_until.get(trade["symbol"], ""):
            continue
        busy_until[trade["symbol"]] = outcome["closed_at"]
        kept.append(trade)
    return kept


def arm_metrics(trades: list[dict[str, Any]]) -> dict[str, Any]:
    results = [float(t["counterfactual"]["net_r"]) for t in trades]
    wins = [r for r in results if r > 0]
    losses = [r for r in results if r <= 0]
    cumulative = peak = drawdown = 0.0
    for value in results:
        cumulative += value
        peak = max(peak, cumulative)
        drawdown = max(drawdown, peak - cumulative)
    return {
        "trades": len(results),
        "net_r": sum(results),
        "expectancy_r": sum(results) / len(results) if results else 0.0,
        "win_rate": len(wins) / len(results) if results else None,
        "profit_factor": (sum(wins) / abs(sum(losses))) if losses and sum(losses) < 0 else None,
        "max_drawdown_r": drawdown,
        "cost_r": sum(float(t["counterfactual"]["cost_r"]) for t in trades),
    }


def compare_arms(traces: Iterable[dict[str, Any]]) -> dict[str, Any]:
    resolved = [
        trace
        for trace in traces
        if (trace.get("counterfactual") or {}).get("status") in {"resolved", "open_at_end"}
    ]
    report: dict[str, Any] = {"proposals": len(resolved)}
    for name, accepts in ARMS.items():
        selected = [trace for trace in resolved if accepts(trace)]
        report[name] = arm_metrics(selected)
        report[f"{name}_no_overlap"] = arm_metrics(_no_overlap(selected))
    filtered_out = [trace for trace in resolved if not _arm_jev(trace)]
    report["jev_filtered_out"] = arm_metrics(filtered_out)
    return report


__all__ = [
    "ARMS",
    "arm_metrics",
    "attach_counterfactuals",
    "compare_arms",
    "simulate_counterfactual",
]
