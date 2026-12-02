"""Record read-only evidence for the completed Forex discovery artifacts."""

from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from backend.evidence.registry import load_registry  # noqa: E402


def _check_inventory() -> None:
    report = json.loads((ROOT / "docs/research/forex_discovery_inventory.json").read_text(encoding="utf-8"))
    assert len(report["pairs"]) == 6
    assert report["coverage"]["USDCAD"]["H1"]["bars"] >= 6200


def _check_matrix() -> None:
    report = json.loads((ROOT / "docs/research/forex_discovery_verdict.json").read_text(encoding="utf-8"))
    assert report["conclusion"] == "INSUFFICIENT_EVIDENCE"
    assert report["orders_submitted"] is False
    assert report["matrix"]["holdout"] == "OPENED_ONCE; NOT_PROMOTION_ELIGIBLE"
    assert report["pairs"]["USDCAD"]["cost_status"] == "PARTIAL_HISTORICAL_SPREAD"
    assert report["pairs"]["USDCAD"]["execution_status"] == "EXECUTABLE"
    assert report["pairs"]["USDCAD"]["stop_risk_estimate"]["risk_usd"] < 10.0
    assert report["paper_observation"]["paper_only"] is True
    assert report["paper_observation"]["orders_submitted"] is False
    baseline = report["matrix_cells"]["trend-ma-v1:USDCAD:H1"]
    assert any((item.get("baselines") or {}).get("paired_random") for item in baseline)


def _check_baseline() -> None:
    report = json.loads((ROOT / "docs/research/forex_365d_usdcad_h1_base_20261130.json").read_text(encoding="utf-8"))
    cell = report["cells"]["trend-ma-v1:USDCAD:H1"]
    assert cell["Baselines"]["no_trade"]["total_return_pct"] == 0.0
    assert cell["Baselines"]["paired_random"]["paired_state_changes"] is True
    assert cell["Baselines"]["paired_random"]["trades"] == cell["Number of Trades"]


def main() -> int:
    registry = load_registry()
    checks = [
        ("inventory-final", ["1.1", "1.2", "1.3", "1.4"], _check_inventory,
         ["docs/research/forex_discovery_inventory.json", "docs/research/ctrader_forex_contract_snapshot.json"]),
        ("matrix-final", ["2.1", "2.2", "2.3", "3.1", "3.3", "3.4"], _check_matrix,
         ["docs/research/forex_discovery_verdict.json", "docs/research/ctrader_forex_contract_snapshot_ticks.json",
          "docs/research/forex_usdcad_h1_observed_spread_base_20261130.json",
          "docs/research/forex_usdcad_h1_observed_spread_3x_20261130.json",
          "docs/research/forex_paper_observation_20261130.json"]),
        ("baseline-final", ["3.2"], _check_baseline,
         ["docs/research/forex_365d_usdcad_h1_base_20261130.json"]),
    ]
    for name, test_ids, check, artifacts in checks:
        command = [
            sys.executable,
            "-c",
            f"from scripts.record_forex_discovery_evidence import {check.__name__}; {check.__name__}()",
        ]
        record = registry.run_and_record(
            requirement_ref=f"discover-forex-algo-strategies/tasks#{name}",
            test_ids=test_ids,
            argv=command,
            artifact_paths=artifacts,
        )
        print(record.evidence_id)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
