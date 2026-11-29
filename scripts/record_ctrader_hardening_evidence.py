"""Run reproducible offline cTrader hardening evidence (no real broker calls)."""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from backend.evidence.registry import load_registry

CHANGE = "harden-ctrader-execution"
TESTS = {
    "1.1": ["test_order_lifecycle.py", "test_ctrader_durable_lifecycle.py"],
    "1.2": ["test_resilience_sqlite_busy_locked.py", "test_ctrader_execution_contract.py"],
    "1.3": ["test_ctrader_durable_lifecycle.py", "test_ctrader_recovery_identity.py"],
    "1.4": ["test_ctrader_execution_contract.py", "test_resilience_order_ack_timeout.py"],
    "2.1": ["test_protection_health.py", "test_resilience_protection_amend_rejected.py"],
    "2.2": ["test_demo_execution_workflow.py", "test_resilience_protection_amend_rejected.py"],
    "2.3": ["test_reconciler.py", "test_resilience_order_ack_timeout.py", "test_ctrader_recovery_identity.py"],
    "2.4": ["test_ctrader_durable_lifecycle.py", "test_resilience_sqlite_busy_locked.py"],
    "3.1": ["test_ctrader_account_switching.py", "test_agent_execution_bridge.py"],
    "3.2": ["test_ctrader_account_switching.py", "test_ctrader_account_neutral_execution.py"],
    "3.3": ["test_live_trading_arm.py", "test_demo_account_safety.py"],
    "4.1": ["test_ctrader_execution_contract.py"],
    "4.2": ["test_ctrader_execution_contract.py"],
    "4.4": ["test_resilience_backend_restart_open_position.py", "test_resilience_ctrader_disconnect_protected_position.py"],
    "5.1": ["test_reconciler.py", "test_protection_health.py", "test_demo_execution_workflow.py",
            "test_resilience_order_ack_timeout.py", "test_resilience_sqlite_busy_locked.py"],
}


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("tasks", nargs="*")
    args = parser.parse_args(argv)
    tasks = args.tasks or sorted(TESTS)
    if any(task not in TESTS for task in tasks):
        parser.error("Only offline tasks are supported; Demo smoke requires separate authorization.")
    registry = load_registry()
    failed = False
    for task in tasks:
        paths = ["backend/tests/" + name for name in TESTS[task]]
        record = registry.run_and_record(
            requirement_ref=f"{CHANGE}/tasks#{task}",
            test_ids=[task],
            argv=[sys.executable, "-m", "pytest", "-o", "addopts=", *paths, "-q"],
            artifact_paths=paths + ["backend/services/execution_engine.py", "backend/storage/ctrader_lifecycle.py",
                                    "backend/services/ctrader_recovery.py", "backend/services/ctrader_writer.py"],
        )
        print(f"{task} {record.status} {record.evidence_id}")
        failed |= record.status != "PASS"
    return int(failed)


if __name__ == "__main__":
    raise SystemExit(main())
