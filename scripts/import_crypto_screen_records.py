"""Import JSON trial rows printed by the isolated Railway screen job."""
from __future__ import annotations

import argparse
import json
from dataclasses import asdict
from pathlib import Path
from typing import Any

from backend.research.trial_ledger import TrialLedger, TrialRecord

FAMILY_ID = "crypto_spot_long_cash_screen_v1"
LEDGER_DIR = Path("docs/research/ledger/crypto-profitability-v1")
REPORT_PATH = Path("docs/research/crypto_profitability_screen_v1.json")


def _objects(text: str):
    for line in text.splitlines():
        candidates = [line]
        first_brace = line.find("{")
        if first_brace > 0:
            candidates.append(line[first_brace:])
        for candidate in candidates:
            try:
                item = json.loads(candidate)
            except json.JSONDecodeError:
                continue
            if isinstance(item, dict):
                yield item
                nested = item.get("message") or item.get("log")
                if isinstance(nested, str) and nested.lstrip().startswith("{"):
                    try:
                        parsed = json.loads(nested)
                    except json.JSONDecodeError:
                        continue
                    if isinstance(parsed, dict):
                        yield parsed
                break


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("logs", type=Path)
    args = parser.parse_args()
    ledger = TrialLedger(LEDGER_DIR)
    known = {trial.trial_id for trial in ledger.trials(FAMILY_ID)}
    imported = []
    for item in _objects(args.logs.read_text(encoding="utf-8")):
        if item.get("event") != "crypto_screen_trial_record":
            continue
        record_data = item.get("record")
        if not isinstance(record_data, dict) or record_data.get("family_id") != FAMILY_ID:
            continue
        record = TrialRecord(**record_data)
        if record.trial_id in known:
            continue
        ledger._append(ledger.trials_path, asdict(record))
        imported.append(asdict(record))
        known.add(record.trial_id)
    if not imported:
        raise SystemExit("No new Crypto screen trial records were found in the log file.")

    records = [asdict(trial) for trial in ledger.trials(FAMILY_ID)]
    report: dict[str, Any] = {
        "protocol": "docs/research/crypto-profitability-protocol-v1.md",
        "family_id": FAMILY_ID,
        "holdout_status": "LOCKED_NOT_EVALUATED",
        "imported_trial_count": len(imported),
        "trial_records": records,
    }
    REPORT_PATH.write_text(json.dumps(report, indent=2, default=str), encoding="utf-8")
    print(json.dumps({"imported_trial_count": len(imported), "total_family_trials": len(records),
                      "report": str(REPORT_PATH)}, separators=(",", ":")))


if __name__ == "__main__":
    main()
