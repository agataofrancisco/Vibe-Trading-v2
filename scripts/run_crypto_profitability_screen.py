"""Pre-registered daily Spot long/cash screening; holdout is future-only."""
from __future__ import annotations

import argparse
import hashlib
import json
import os
from dataclasses import asdict
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any

import pandas as pd

from backend.crypto.breakout_backtest import (
    run_long_cash_segment,
    sma200_decision,
    time_series_momentum_decision,
)
from backend.crypto.providers import binance_historical_candles, binance_symbol_rules
from backend.crypto.risk import SymbolRules
from backend.research.trial_ledger import (
    Candidate,
    FamilyStateError,
    TrialLedger,
    TrialOutcome,
    TrialWindow,
    evaluate_candidate,
)

ROOT = Path(__file__).resolve().parents[1]
FAMILY_ID = "crypto_spot_long_cash_screen_v1"
SYMBOLS = ("BTCUSDT", "ETHUSDT", "SOLUSDT")
FAMILY_HYPOTHESIS = (
    "Compare two frozen, daily, unlevered Binance Spot long/cash rules on equal-starting-equity "
    "BTC/ETH/SOL portfolios: close above its 200-observation SMA; and 365-observation time-series "
    "momentum. Signals use completed UTC daily bars and fill at the next observed daily open. No "
    "parameter search or holdout access. Risk caps exposure at 95% and locks a window after a 20% "
    "drawdown. Screen only 2021-01-01 through 2024-12-31. Preserve 2025-01 onward as previously "
    "exposed research data; reserve the new holdout 2026-12-01 through 2028-12-01 for one future test."
)
START = datetime(2017, 1, 1, tzinfo=UTC)
SCREEN_END = datetime(2025, 1, 1, tzinfo=UTC)
FUTURE_HOLDOUT = (datetime(2026, 12, 1, tzinfo=UTC), datetime(2028, 12, 1, tzinfo=UTC))
WINDOWS = {
    "design": (datetime(2021, 1, 1, tzinfo=UTC), datetime(2023, 1, 1, tzinfo=UTC)),
    "validation": (datetime(2023, 1, 1, tzinfo=UTC), datetime(2025, 1, 1, tzinfo=UTC)),
}
COSTS = {
    "base_30bps_round_trip": (Decimal("10"), Decimal("5")),
    "stress_80bps_round_trip": (Decimal("25"), Decimal("15")),
}
CANDIDATES = (
    Candidate("daily_sma200_long_cash_v1", {
        "timeframe": "1d", "signal": "close > SMA(close, 200)",
        "exit": "close <= SMA(close, 200)", "exposure_pct": "95",
        "max_drawdown_pct": "20", "universe": list(SYMBOLS),
    }),
    Candidate("daily_tsmom365_long_cash_v1", {
        "timeframe": "1d", "signal": "close > close_365_observations_ago",
        "exit": "close <= close_365_observations_ago", "exposure_pct": "95",
        "max_drawdown_pct": "20", "universe": list(SYMBOLS),
    }),
)
DECISION_FUNCTIONS = {
    CANDIDATES[0].name: (sma200_decision, 200),
    CANDIDATES[1].name: (time_series_momentum_decision, 365),
}


def _ledger_dir() -> Path:
    return Path(os.getenv("CRYPTO_SCREEN_LEDGER_DIR", ROOT / "docs/research/ledger/crypto-profitability-v1"))


def _output_path(phase: str) -> Path:
    default = ROOT / "docs/research" / f"crypto_profitability_{phase}_v1.json"
    return Path(os.getenv("CRYPTO_SCREEN_OUTPUT", default))


def _ensure_preregistered(ledger: TrialLedger) -> None:
    hashes = sorted(candidate.candidate_hash for candidate in CANDIDATES)
    state = ledger.family_state(FAMILY_ID)
    if not state["preregistered"]:
        ledger.register_family(FAMILY_ID, FAMILY_HYPOTHESIS)
        state = ledger.family_state(FAMILY_ID)
    if not state["frozen"]:
        ledger.freeze_family(FAMILY_ID, hashes)
        state = ledger.family_state(FAMILY_ID)
    if state["arms"] != hashes:
        raise FamilyStateError("Frozen family arms differ from this runner; create a new family version.")


def _bars_from_frame(frame: pd.DataFrame) -> list[dict[str, Any]]:
    return [{
        "open_ms": int(row.open_ms), "available_ms": int(row.available_ms),
        "open": Decimal(str(row.open)), "high": Decimal(str(row.high)),
        "low": Decimal(str(row.low)), "close": Decimal(str(row.close)),
        "volume": Decimal(str(row.volume)),
    } for row in frame.itertuples(index=False)]


def _collect_data(start: datetime, end: datetime) -> tuple[dict[str, dict[str, pd.DataFrame]], dict[str, str]]:
    frames: dict[str, dict[str, pd.DataFrame]] = {}
    hashes: dict[str, str] = {}
    start_ms, end_ms = int(start.timestamp() * 1000), int(end.timestamp() * 1000) - 1
    for symbol in SYMBOLS:
        bars, digest = binance_historical_candles(
            symbol, start_ms, end_ms, interval="1d", allow_gaps=True, skip_partial=True,
        )
        frame = pd.DataFrame(bars)
        for column in ("open", "high", "low", "close", "volume"):
            frame[column] = frame[column].map(str)
        frames[symbol] = {"1d": frame}
        hashes[symbol] = digest
    combined_hash = hashlib.sha256(json.dumps(hashes, sort_keys=True).encode("utf-8")).hexdigest()
    return frames, {"per_symbol": hashes, "combined": combined_hash}


def _cut_data(data: dict[str, dict[str, pd.DataFrame]], end: datetime):
    cutoff_ms = int(end.timestamp() * 1000)
    return {
        symbol: {"1d": frame.loc[frame["open_ms"] < cutoff_ms].copy().reset_index(drop=True)}
        for symbol, tables in data.items()
        for frame in (tables["1d"],)
    }


def _evaluate(
    *, ledger: TrialLedger, candidate: Candidate, data: dict[str, dict[str, pd.DataFrame]],
    role: str, start: datetime, end: datetime, scenario: str,
    fee_bps: Decimal, slippage_bps: Decimal, data_hashes: dict[str, str],
) -> dict[str, Any]:
    existing = [trial for trial in ledger.trials(FAMILY_ID)
                if trial.candidate_hash == candidate.candidate_hash
                and trial.window.get("role") == role and trial.scenario == scenario
                and trial.status == "ok"]
    if existing:
        return {"trial_id": existing[-1].trial_id, "status": "already_recorded",
                "metrics": existing[-1].metrics}

    decision_fn, lookback = DECISION_FUNCTIONS[candidate.name]
    rules = {symbol: SymbolRules(**binance_symbol_rules(symbol)) for symbol in SYMBOLS}
    start_ms = int(start.timestamp() * 1000)

    def run(cut_data):
        per_symbol = {}
        returns: list[float] = []
        closed_at = []
        for symbol in SYMBOLS:
            bars = _bars_from_frame(cut_data[symbol]["1d"])
            first = next((index for index, bar in enumerate(bars) if bar["open_ms"] >= start_ms), len(bars))
            if first >= len(bars):
                continue
            result = run_long_cash_segment(
                bars, symbol=symbol, start=first, end=len(bars), lookback=lookback,
                decision_fn=decision_fn, rules=rules[symbol], fee_bps_per_side=fee_bps,
                slippage_bps_per_side=slippage_bps,
            )
            strategy = result["strategy"]
            per_symbol[symbol] = {
                "net_return_pct": strategy["net_return_pct"],
                "max_drawdown_pct": strategy["max_drawdown_pct"],
                "max_intrabar_drawdown_pct": strategy["max_intrabar_drawdown_pct"],
                "annualized_sharpe": strategy["annualized_sharpe"],
                "closed_trades": strategy["closed_trades"],
                "buy_and_hold_return_pct": result["buy_and_hold"]["net_return_pct"],
                "buy_and_hold_max_drawdown_pct": result["buy_and_hold"]["max_drawdown_pct"],
                "source_gaps": result["source_gaps"],
            }
            returns.extend(strategy["trade_net_returns"])
            closed_at.extend(datetime.fromtimestamp(item["closed_at_ms"] / 1000, UTC)
                              for item in strategy["trade_times"])

        if len(per_symbol) != len(SYMBOLS):
            raise ValueError("One or more universe symbols have no bars in the requested window.")
        mean_return = sum(Decimal(row["net_return_pct"]) for row in per_symbol.values()) / Decimal(len(per_symbol))
        mean_sharpe = sum(float(row["annualized_sharpe"]) for row in per_symbol.values()) / len(per_symbol)
        metrics = {
            "equal_weight_mean_net_return_pct": str(mean_return),
            "mean_symbol_annualized_sharpe": mean_sharpe,
            "worst_symbol_max_drawdown_pct": str(max(
                Decimal(row["max_drawdown_pct"]) for row in per_symbol.values()
            )),
            "aggregate_closed_trades": sum(int(row["closed_trades"]) for row in per_symbol.values()),
            "cost_scenario": scenario,
            "data_hashes": data_hashes["per_symbol"],
            "per_symbol": per_symbol,
        }
        return TrialOutcome(metrics=metrics, trade_returns=returns, trade_closed_at=closed_at)

    record = evaluate_candidate(
        candidate=candidate, family_id=FAMILY_ID,
        window=TrialWindow(role=role, start=start, end=end),
        data=data, run=run, ledger=ledger, scenario=scenario,
    )
    return {"trial_id": record.trial_id, "status": record.status, "metrics": record.metrics}


def _screen_status(results: dict[str, dict[str, dict[str, Any]]]) -> str:
    validation_base = results["validation"]["base_30bps_round_trip"]["metrics"]
    validation_stress = results["validation"]["stress_80bps_round_trip"]["metrics"]
    trades = int(validation_base["aggregate_closed_trades"])
    if (Decimal(validation_base["equal_weight_mean_net_return_pct"]) <= 0
            or Decimal(validation_stress["equal_weight_mean_net_return_pct"]) <= 0
            or Decimal(validation_base["worst_symbol_max_drawdown_pct"]) > Decimal("20")):
        return "FAIL_SCREEN"
    if trades < 20 or float(validation_base["mean_symbol_annualized_sharpe"]) < 0.5:
        return "INSUFFICIENT_EVIDENCE"
    return "ELIGIBLE_FOR_FUTURE_HOLDOUT"


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--phase", choices=("screen", "holdout"), default="screen")
    parser.add_argument("--preregister-only", action="store_true")
    args = parser.parse_args()
    ledger = TrialLedger(_ledger_dir())
    _ensure_preregistered(ledger)
    if args.preregister_only:
        state = ledger.family_state(FAMILY_ID)
        print(json.dumps({"event": "crypto_family_frozen", "family_id": FAMILY_ID,
                          "hypothesis": state["hypothesis"], "arms": state["arms"]},
                         separators=(",", ":")))
        return
    if args.phase == "screen":
        data_start, data_end = START, SCREEN_END
        evaluation_windows = WINDOWS
    else:
        if datetime.now(UTC) < FUTURE_HOLDOUT[1]:
            raise ValueError(f"Holdout is locked until {FUTURE_HOLDOUT[1].isoformat()}.")
        data_start = datetime(2025, 12, 1, tzinfo=UTC)
        data_end = FUTURE_HOLDOUT[1]
        evaluation_windows = {"holdout": FUTURE_HOLDOUT}
    data, hashes = _collect_data(data_start, data_end)
    results: dict[str, dict[str, dict[str, Any]]] = {candidate.name: {} for candidate in CANDIDATES}
    for role, (start, end) in evaluation_windows.items():
        cutoff_data = _cut_data(data, end)
        for candidate in CANDIDATES:
            results[candidate.name][role] = {}
            for scenario, (fee_bps, slippage_bps) in COSTS.items():
                results[candidate.name][role][scenario] = _evaluate(
                    ledger=ledger, candidate=candidate, data=cutoff_data,
                    role=role, start=start, end=end, scenario=scenario,
                    fee_bps=fee_bps, slippage_bps=slippage_bps,
                    data_hashes=hashes,
                )

    report = {
        "generated_at_utc": datetime.now(UTC).isoformat(),
        "phase": args.phase,
        "family_id": FAMILY_ID,
        "family_hypothesis": FAMILY_HYPOTHESIS,
        "frozen_candidates": [{"name": c.name, "hash": c.candidate_hash, "config": c.config}
                              for c in CANDIDATES],
        "data": {"timeframe": "1d", "data_start": data_start.isoformat(),
                 "data_end_exclusive": data_end.isoformat(),
                 "hashes": hashes, "source_gaps": {
                     symbol: sum(int(bar["open_ms"]) - int(previous["open_ms"]) > 86_400_000
                                 for previous, bar in zip(_bars_from_frame(data[symbol]["1d"]),
                                                           _bars_from_frame(data[symbol]["1d"])[1:]))
                     for symbol in SYMBOLS
                 }},
        "costs": {name: {"fee_bps_per_side": str(fee), "slippage_bps_per_side": str(slip)}
                  for name, (fee, slip) in COSTS.items()},
        "criteria": {
            "advance_to_future_holdout": "Validation equal-weight return >0 under base and stress costs; "
            "worst-symbol close-based max drawdown <=20%; at least 20 aggregate closed trades; "
            "mean per-symbol annualized Sharpe >=0.5.",
            "holdout_not_used": True,
            "holdout_window_utc": {"start_inclusive": FUTURE_HOLDOUT[0].isoformat(),
                                   "end_exclusive": FUTURE_HOLDOUT[1].isoformat()},
        },
        "results": results,
        "candidate_status": ({candidate.name: _screen_status(results[candidate.name])
                              for candidate in CANDIDATES}
                             if args.phase == "screen" else "FUTURE_HOLDOUT_EVALUATED"),
        "research_only": True,
        "research_decision": ("SCREENING_ONLY; no candidate is promoted on these historical screens."
                              if args.phase == "screen" else "HOLDOUT_RECORDED; review required."),
    }
    output = _output_path(args.phase)
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(report, indent=2, default=str), encoding="utf-8")
    for trial in ledger.trials(FAMILY_ID):
        if trial.window.get("role") in evaluation_windows:
            print(json.dumps({"event": "crypto_screen_trial_record", "record": asdict(trial)},
                             separators=(",", ":"), default=str))
    print(json.dumps({"event": "crypto_profitability_screen_complete", "output": str(output),
                      "data_hashes": hashes, "candidate_status": report["candidate_status"],
                      "results": results, "holdout": "LOCKED_NOT_EVALUATED"},
                     separators=(",", ":"), default=str))


if __name__ == "__main__":
    main()
