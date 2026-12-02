"""Produce the auditable final verdict for the FX discovery change."""

from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from backend.research.forex_strategy_discovery import assess_executability  # noqa: E402
from backend.run_backtest_real import load_frame  # noqa: E402
from scripts.forex_observation_helpers import atr_from_frame  # noqa: E402

STOP_ATR_MULTIPLIER = 1.5
STANDARD_LOT_UNITS = 100_000.0


def _estimate_stop_risk(symbol: str, contract: dict[str, object]) -> dict[str, object]:
    """Estimate a causal H1 ATR stop at the broker minimum lot in USD."""
    path = ROOT / "data" / "ctrader_history" / f"{symbol}_H1.csv"
    quote = contract.get("current_quote") or {}
    limits = contract.get("limits") or {}
    if not path.exists() or not quote.get("bid") or not limits.get("min_lots"):
        return {"status": "UNAVAILABLE"}
    frame = load_frame(path)
    atr = atr_from_frame(frame)
    price = float(quote["bid"])
    units = float(limits["min_lots"]) * STANDARD_LOT_UNITS
    quote_currency = str(contract.get("quote_currency") or "").upper()
    quote_to_usd = 1.0 if quote_currency == "USD" else (1.0 / price if symbol.endswith("CAD") else None)
    if quote_to_usd is None:
        return {"status": "UNAVAILABLE", "reason": f"no {quote_currency}/USD conversion"}
    stop_distance = atr * STOP_ATR_MULTIPLIER
    risk_usd = stop_distance * units * quote_to_usd
    return {
        "status": "ESTIMATED",
        "timeframe": "H1",
        "atr": round(atr, 8),
        "stop_atr_multiplier": STOP_ATR_MULTIPLIER,
        "stop_distance": round(stop_distance, 8),
        "minimum_lots": float(limits["min_lots"]),
        "underlying_units": units,
        "quote_to_usd": round(quote_to_usd, 8),
        "risk_usd": round(risk_usd, 4),
        "source": str(path),
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--inventory", type=Path,
        default=ROOT / "docs" / "research" / "forex_discovery_inventory.json",
    )
    parser.add_argument(
        "--contracts", type=Path,
        default=ROOT / "docs" / "research" / "ctrader_forex_contract_snapshot_ticks.json",
    )
    parser.add_argument(
        "--output", type=Path,
        default=ROOT / "docs" / "research" / "forex_discovery_verdict.json",
    )
    parser.add_argument(
        "--matrix", type=Path, action="append",
        default=[
            ROOT / "docs" / "research" / "forex_candidate_matrix_v2_20261130.json",
            ROOT / "docs" / "research" / "forex_extended_candidates_20261130.json",
            ROOT / "docs" / "research" / "forex_extended_stress_2x_20261130.json",
            ROOT / "docs" / "research" / "forex_extended_stress_3x_20261130.json",
            ROOT / "docs" / "research" / "forex_365d_usdcad_h1_base_20261130.json",
            ROOT / "docs" / "research" / "forex_365d_usdcad_h1_2x_20261130.json",
            ROOT / "docs" / "research" / "forex_365d_usdcad_h1_3x_20261130.json",
            ROOT / "docs" / "research" / "forex_usdcad_h1_observed_spread_base_20261130.json",
            ROOT / "docs" / "research" / "forex_usdcad_h1_observed_spread_3x_20261130.json",
            ROOT / "docs" / "research" / "forex_holdout_usdcad_h1_20261130.json",
        ],
        help="Frozen research matrix JSON files to include in the verdict.",
    )
    parser.add_argument(
        "--paper-observation", type=Path,
        default=ROOT / "docs" / "research" / "forex_paper_observation_20261130.json",
    )
    args = parser.parse_args(argv)

    inventory = json.loads(args.inventory.read_text(encoding="utf-8"))
    contracts = json.loads(args.contracts.read_text(encoding="utf-8"))
    paper_observation = (
        json.loads(args.paper_observation.read_text(encoding="utf-8"))
        if args.paper_observation.exists()
        else None
    )
    matrix_reports: list[dict[str, object]] = []
    matrix_cells: dict[str, list[dict[str, object]]] = {}
    for matrix_path in args.matrix:
        if not matrix_path.exists():
            continue
        matrix = json.loads(matrix_path.read_text(encoding="utf-8"))
        report = {
            "path": str(matrix_path),
            "costs": matrix.get("costs", {}),
            "cells": len(matrix.get("cells", {})),
            "holdout": matrix.get("holdout"),
            "orders_submitted": matrix.get("orders_submitted"),
        }
        matrix_reports.append(report)
        for cell_id, cell in matrix.get("cells", {}).items():
            if not isinstance(cell, dict) or "Total Return [%]" not in cell:
                continue
            matrix_cells.setdefault(cell_id, []).append({
                "matrix": str(matrix_path),
                "costs": matrix.get("costs", {}),
                "return_pct": cell.get("Total Return [%]"),
                "trades": cell.get("Number of Trades"),
                "positive_folds": cell.get("Walk Forward Positive Folds"),
                "max_drawdown_pct": cell.get("Max Drawdown [%]"),
                "sharpe": cell.get("Sharpe"),
                "baselines": cell.get("Baselines"),
            })
    contract_rows = contracts.get("symbols", {})
    rows: dict[str, object] = {}
    for pair in inventory.get("pairs", []):
        symbol = pair["symbol"]
        contract = contract_rows.get(symbol, {})
        limits = contract.get("limits", {})
        margin = contract.get("margin_at_minimum_lot") or {}
        stop_estimate = _estimate_stop_risk(symbol, contract)
        execution = assess_executability(
            minimum_lots=limits.get("min_lots"),
            lot_step=limits.get("step_lots"),
            estimated_margin=margin.get("buy_margin"),
            stop_risk=stop_estimate.get("risk_usd"),
            account_balance=10.0,
        )
        rows[symbol] = {
            "data_status": "HISTORY_PRESENT" if pair.get("history_bars") else "NOT_TESTABLE",
            "contract_status": contract.get("status", "NOT_TESTABLE"),
            "cost_status": contracts.get("cost_manifest_status", "INCOMPLETE"),
            "execution_status": execution.status,
            "execution_reason": execution.reason,
            "minimum_lots": execution.minimum_lots,
            "margin_at_minimum_lot": execution.estimated_margin,
            "stop_risk_estimate": stop_estimate,
            "cells_run": sum(1 for cell_id in matrix_cells if f":{symbol}:" in cell_id),
            "holdout_status": (
                "OPENED_ONCE_RESEARCH_ONLY"
                if symbol == "USDCAD" and any("holdout_usdcad_h1" in report["path"] for report in matrix_reports)
                else "NOT_OPENED"
            ),
        }

    report = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "change": "discover-forex-algo-strategies",
        "research_only": True,
        "orders_submitted": False,
        "conclusion": "INSUFFICIENT_EVIDENCE",
        "formal_executability_conclusion": "NOT_TESTABLE",
        "selected_candidate": None,
        "decision": (
            "Do not select or activate a Forex strategy yet. USDCAD H1 trend-ma-v1 is "
            "a research lead because it remains positive through 3x assumed costs, "
            "with 31 validation trades. "
            "The single holdout was positive (+2.29% over 17 trades), but the kernel "
            "failed its deflated-Sharpe promotion gate; historical slippage remains "
            "unobserved, while the 1.5 ATR stop-risk estimate fits the $10 account "
            "but is not a broker fill guarantee."
        ),
        "reason": "No candidate meets the minimum sample and verified executability gates.",
        "observed_trade_costs_last_180_days": contracts.get("observed_trade_costs_last_180_days", {}),
        "account_snapshot": contracts.get("account_snapshot", {}),
        "current_quotes": contracts.get("current_quotes", {}),
        "expected_margin_at_minimum_lot": contracts.get("expected_margin_at_minimum_lot", {}),
        "paper_observation": paper_observation,
        "matrix_reports": matrix_reports,
        "matrix_cells": matrix_cells,
        "pairs": rows,
        "matrix": {
            "max_cells": 24,
            "cells_attempted": max((report["cells"] for report in matrix_reports), default=0),
            "cells_not_run": (
                "No additional holdout was opened; the selected candidate used the "
                "single permitted holdout."
            ),
            "baselines": "COMPLETED_PAIRED_RANDOM_AND_NO_TRADE",
            "validation": "COMPLETED_RESEARCH_ONLY",
            "holdout": "OPENED_ONCE; NOT_PROMOTION_ELIGIBLE",
        },
        "task_status": {
            "inventory_and_history": "COMPLETE",
            "broker_contract_metadata": "COMPLETE",
            "minimum_lot_margin": "COMPLETE",
            "cost_manifest": contracts.get("cost_manifest_status", "INCOMPLETE"),
            "candidate_rules": "FROZEN",
            "comparable_matrix": "COMPLETE_RESEARCH_ONLY",
            "selection": "INSUFFICIENT_EVIDENCE",
            "ten_dollar_executability": "USDCAD_MINIMUM_LOT_ESTIMATE_FITS; NO_PROMOTION",
            "demo_live_orders": "NOT_AUTHORIZED",
        },
        "evidence": [
            str(args.inventory),
            str(args.contracts),
            "backend/research/forex_strategy_discovery.py",
        ],
    }
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(f"verdict: {args.output}")
    print("conclusion: INSUFFICIENT_EVIDENCE; selected_candidate: none; orders_submitted: false")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
