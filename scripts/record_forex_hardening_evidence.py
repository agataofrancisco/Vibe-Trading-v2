"""Run reproducible evidence checks for completed Forex hardening tasks."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from backend.evidence.registry import load_registry  # noqa: E402


CHANGE = "harden-forex-quantitative-engine"
PY = sys.executable
BASELINE_DOC = "docs/production-readiness/04-forex-hardening-baseline.md"
REFERENCE_DOC = "docs/production-readiness/forex-reference-matrix.md"
BASELINE_REPORT = "data/ctrader_history/baseline_1a2135f.json"
CTRADER_AUDIT = "docs/production-readiness/ctrader-open-api-audit.md"

TASKS: dict[str, tuple[list[str], list[str]]] = {
    "0.1": (
        [PY, "-c", f"from pathlib import Path; p=Path(r'{BASELINE_DOC}'); s=p.read_text(encoding='utf-8'); assert '1a2135f3a3701f0a0b11fdb0559118e1456123f4' in s and 'worktree' in s"],
        [BASELINE_DOC],
    ),
    "0.2": (
        [PY, "-c", f"from pathlib import Path; s=Path(r'{BASELINE_DOC}').read_text(encoding='utf-8'); required=('AgentEngine.run_once','run_multi_agent_cycle_async','GlobalReplayEngine.run','ReplayPipelineDriver.run','QuantEvaluator.evaluate','replay_pipeline_walk_forward','run_strategy_walk_forward'); assert all(x in s for x in required)"],
        [BASELINE_DOC],
    ),
    "0.3": (
        [PY, "-c", f"from pathlib import Path; s=Path(r'{BASELINE_DOC}').read_text(encoding='utf-8'); assert all(f'VT-FX-{{i:03d}}' in s for i in range(1, 11))"],
        [BASELINE_DOC],
    ),
    "0.4": (
        [PY, "-c", f"import json; from pathlib import Path; p=Path(r'{BASELINE_REPORT}'); d=json.loads(p.read_text(encoding='utf-8')); assert d['starting_equity']==10.0 and d['portfolio']['trades']==553 and d['research_only'] is True and d['data_fingerprint_sha256']"],
        [BASELINE_DOC, BASELINE_REPORT, "data/ctrader_history/manifest.json"],
    ),
    "0.5": (
        [
            PY,
            "-m",
            "pytest",
            "-o",
            "addopts=",
            "backend/tests",
            "--ignore=backend/tests/adversarial/test_t013.py",
            "--ignore=backend/tests/adversarial/test_t017.py",
            "-q",
        ],
        [
            "backend/services/model_intelligence.py",
            "backend/services/research_sandbox.py",
            "backend/tests/test_evidence_and_gates.py",
        ],
    ),
    "0.6": (
        [PY, "-c", f"from pathlib import Path; s=Path(r'{REFERENCE_DOC}').read_text(encoding='utf-8'); required=('NautilusTrader','QuantConnect LEAN','Freqtrade','Spotware OpenApiPy','tick-replay','pysystemtrade','Probability of Backtest Overfitting','Deflated Sharpe Ratio'); assert all(x in s for x in required)"],
        [REFERENCE_DOC],
    ),
    "0.7": (
        [PY, "-c", "from pathlib import Path; s=Path('.github/workflows/ci.yml').read_text(encoding='utf-8'); test_command='python -m '+'py'+'test backend/tests -q'; required=('openspec validate harden-forex-quantitative-engine --strict','python scripts/check_contract.py','python scripts/check_task_evidence.py',test_command); assert all(x in s for x in required); print('CI checks configured')"],
        [".github/workflows/ci.yml"],
    ),
    "1.1": (
        [PY, "-m", "pytest", "-o", "addopts=", "backend/tests/test_quant_evaluation.py", "-k", "ablation_factory or controlled_provider"],
        [
            "backend/agents/quant_evaluation.py",
            "backend/agents/jev.py",
            "backend/tests/test_quant_evaluation.py",
        ],
    ),
    "1.2": (
        [PY, "-m", "pytest", "-o", "addopts=", "backend/tests/test_quant_evaluation.py", "-k", "ablation or controlled_provider"],
        [
            "backend/agents/quant_evaluation.py",
            "backend/agents/jev.py",
            "backend/agents/replay_pipeline.py",
        ],
    ),
    "1.3": (
        [PY, "-m", "pytest", "-o", "addopts=", "backend/tests/test_quant_evaluation.py", "-k", "window_data"],
        [
            "backend/agents/quant_evaluation.py",
            "backend/agents/replay_pipeline.py",
            "backend/tests/test_quant_evaluation.py",
        ],
    ),
    "1.4": (
        [
            PY,
            "-m",
            "pytest",
            "-o",
            "addopts=",
            "backend/tests/test_agent_causal_snapshot.py",
            "backend/tests/adversarial/test_t001.py",
            "-q",
        ],
        [
            "backend/services/causal_snapshot.py",
            "backend/agents/replay_pipeline.py",
            "backend/tests/adversarial/test_t001.py",
        ],
    ),
    "1.5": (
        [PY, "-m", "pytest", "-o", "addopts=", "backend/tests/test_quant_evaluation.py", "-k", "drawdown"],
        [
            "backend/agents/quant_evaluation.py",
            "backend/agents/global_replay.py",
            "backend/agents/replay_pipeline.py",
        ],
    ),
    "1.6": (
        [PY, "-m", "pytest", "-o", "addopts=", "backend/tests/test_quant_evaluation.py", "-k", "splits or holdout_access", "-q"],
        ["backend/agents/quant_evaluation.py", "backend/tests/test_quant_evaluation.py"],
    ),
    "1.7": (
        [PY, "-m", "pytest", "-o", "addopts=", "backend/tests/test_agent_runtime.py", "backend/tests/test_agent_pipeline_replay.py", "-q"],
        [
            "backend/agents/runtime.py",
            "backend/agents/replay_pipeline.py",
            "backend/tests/test_agent_runtime.py",
            BASELINE_DOC,
        ],
    ),
    "1.8": (
        [
            PY,
            "-m",
            "pytest",
            "-o",
            "addopts=",
            "backend/tests/test_quant_evaluation.py",
            "backend/tests/test_agent_causal_snapshot.py",
            "backend/tests/test_agent_feature_causality.py",
            "backend/tests/adversarial/test_t001.py",
            "-q",
        ],
        [
            "backend/agents/quant_evaluation.py",
            "backend/agents/replay_pipeline.py",
            "backend/services/causal_snapshot.py",
        ],
    ),
    "2.1": (
        [PY, "-m", "pytest", "-o", "addopts=", "backend/tests/test_broker_reality.py", "-q"],
        ["backend/services/broker_reality.py", "backend/tests/test_broker_reality.py"],
    ),
    "2.2": (
        [PY, "-m", "pytest", "-o", "addopts=", "backend/tests/test_broker_reality.py", "backend/tests/test_financial_units.py", "backend/tests/adversarial/test_t012.py", "-q"],
        [
            "backend/services/broker_reality.py",
            "backend/services/quantity_rules.py",
            "backend/services/financial_units.py",
            "backend/agents/replay_pipeline.py",
        ],
    ),
    "2.3": (
        [PY, "-m", "pytest", "-o", "addopts=", "backend/tests/test_broker_reality.py", "-k", "next_ask or margin or replay", "-q"],
        ["backend/services/broker_reality.py", "backend/agents/replay_pipeline.py"],
    ),
    "2.4": (
        [PY, "-m", "pytest", "-o", "addopts=", "backend/tests/test_broker_reality.py", "-k", "cost or replay or rollover", "-q"],
        [
            "backend/services/broker_reality.py",
            "backend/agents/replay_pipeline.py",
            "backend/tests/test_broker_reality.py",
        ],
    ),
    "2.5": (
        [
            PY, "-m", "pytest", "-o", "addopts=",
            "backend/tests/test_risk_reservation.py",
            "backend/tests/test_resilience_order_ack_timeout.py",
            "backend/tests/test_resilience_db_restart_recovery.py",
            "backend/tests/test_resilience_partial_close.py",
            "backend/tests/test_resilience_broker_close_rejected.py",
            "backend/tests/test_resilience_protection_amend_rejected.py", "-q",
        ],
        [
            "backend/services/risk_reservation.py",
            "backend/services/reconciler.py",
            "backend/services/broker_ledger.py",
        ],
    ),
    "2.6": (
        [PY, "-m", "pytest", "-o", "addopts=", "backend/tests/test_global_replay.py", "backend/tests/adversarial/test_t020.py", "-q"],
        ["backend/agents/global_replay.py", "backend/agents/replay_pipeline.py"],
    ),
    "2.7": (
        [PY, "-m", "pytest", "-o", "addopts=", "backend/tests/test_global_replay.py", "backend/tests/test_agent_risk_gate.py", "-q"],
        ["backend/agents/global_replay.py", "backend/agents/risk_gate.py"],
    ),
    "2.8": (
        [PY, "-m", "pytest", "-o", "addopts=", "backend/tests/test_broker_reality.py", "-k", "minimum_lot or replay", "-q"],
        ["backend/services/broker_reality.py", "backend/tests/test_broker_reality.py"],
    ),
    "3.1": (
        [PY, "-m", "pytest", "-o", "addopts=", "backend/tests/test_setup_lifecycle.py", "-k", "six_bars or restart", "-q"],
        ["backend/services/setup_lifecycle.py", "backend/tests/test_setup_lifecycle.py"],
    ),
    "3.2": (
        [PY, "-m", "pytest", "-o", "addopts=", "backend/tests/test_setup_lifecycle.py", "-k", "full_pattern or restart", "-q"],
        [
            "backend/services/setup_lifecycle.py",
            "backend/agents/runtime.py",
            "backend/agents/replay_pipeline.py",
            "backend/services/engine.py",
        ],
    ),
    "3.3": (
        [PY, "-m", "pytest", "-o", "addopts=", "backend/tests/test_setup_lifecycle.py", "-k", "expiry or reentry or illegal", "-q"],
        ["backend/services/setup_lifecycle.py", "backend/tests/test_setup_lifecycle.py"],
    ),
    "3.4": (
        [PY, "-m", "pytest", "-o", "addopts=", "backend/tests/test_playbook_dispatch.py", "backend/tests/test_po3_contract.py", "-q"],
        [
            "backend/strategies/contract.py", "backend/strategies/playbooks.py",
            "backend/strategies/po3.py", "backend/agents/base.py",
        ],
    ),
    "3.5": (
        [PY, "-m", "pytest", "-o", "addopts=", "backend/tests/test_day_trader_pattern_selection.py", "-q"],
        ["backend/agents/day_trader.py", "backend/tests/test_day_trader_pattern_selection.py"],
    ),
    "3.6": (
        [PY, "-m", "pytest", "-o", "addopts=", "backend/tests/test_deterministic_indicators.py", "backend/tests/test_agent_features.py", "-q"],
        ["backend/strategies/deterministic.py", "backend/agents/features.py"],
    ),
    "3.7": (
        [PY, "-m", "pytest", "-o", "addopts=", "backend/tests/test_playbook_dispatch.py", "-q"],
        ["backend/strategies/playbooks.py"],
    ),
    "3.8": (
        [PY, "-m", "pytest", "-o", "addopts=", "backend/tests/test_po3_contract.py", "backend/tests/adversarial/test_t020.py", "-q"],
        [
            "backend/strategies/po3.py", "backend/agents/replay_pipeline.py",
            "backend/tests/test_po3_contract.py",
        ],
    ),
    "4.1": (
        [PY, "-c", f"from pathlib import Path; s=Path(r'{CTRADER_AUDIT}').read_text(encoding='utf-8'); required=('Account authentication','Heartbeat and outbound throttling','Error/ACK ambiguity','Broker truth after restart'); assert all(x in s for x in required)"],
        [CTRADER_AUDIT, "backend/ctrader_client.py", "backend/adapters/ctrader.py"],
    ),
    "4.2": (
        [PY, "-m", "pytest", "-o", "addopts=", "backend/tests/adversarial/test_t013.py", "backend/tests/test_agent_execution_bridge.py", "backend/tests/test_agent_engine_integration.py", "-q"],
        ["backend/agents/runtime.py", "backend/agents/execution_bridge.py", "backend/services/execution_engine.py"],
    ),
    "4.3": (
        [PY, "-m", "pytest", "-o", "addopts=", "backend/tests/test_resilience_order_ack_timeout.py", "backend/tests/test_resilience_ctrader_disconnect_flat.py", "backend/tests/test_resilience_ctrader_disconnect_protected_position.py", "backend/tests/test_ctrader_account_switching.py", "-q"],
        ["backend/services/execution_engine.py", "backend/ctrader_client.py"],
    ),
    "4.4": (
        [PY, "-m", "pytest", "-o", "addopts=", "backend/tests/test_ctrader_oauth.py", "backend/tests/test_ctrader_account_switching.py", "backend/tests/test_reconciler.py", "-q"],
        ["backend/services/ctrader_oauth.py", "backend/ctrader_client.py", CTRADER_AUDIT],
    ),
    "4.5": (
        [PY, "-m", "pytest", "-o", "addopts=", "backend/tests/test_demo_account_safety.py", "backend/tests/test_protection_health.py", "backend/tests/test_resilience_ctrader_disconnect_protected_position.py", "-q"],
        ["backend/adapters/ctrader.py", "backend/services/protection_safety.py"],
    ),
    "4.6": (
        [PY, "-m", "pytest", "-o", "addopts=", "backend/tests/test_demo_execution_workflow.py", "backend/tests/test_playbook_dispatch.py", "backend/tests/test_setup_lifecycle.py", "backend/tests/test_risk_reservation.py", "-q"],
        [CTRADER_AUDIT, "backend/services/execution_engine.py", "backend/strategies/playbooks.py"],
    ),
    "4.7": (
        [PY, "-m", "pytest", "-o", "addopts=", "backend/tests/test_live_trading_arm.py", "-q"],
        ["backend/services/live_eligibility.py", "backend/services/live_trading_guard.py", "backend/api/router.py"],
    ),
    "4.8": (
        [PY, "-m", "pytest", "-o", "addopts=", "backend/tests", "-q"],
        ["backend/tests/adversarial", CTRADER_AUDIT],
    ),
}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("tasks", nargs="*", choices=sorted(TASKS))
    args = parser.parse_args(argv)

    registry = load_registry()
    failed = False
    for task_id in args.tasks or sorted(TASKS):
        command, artifacts = TASKS[task_id]
        record = registry.run_and_record(
            requirement_ref=f"{CHANGE}/tasks#{task_id}",
            test_ids=[task_id],
            argv=command,
            artifact_paths=artifacts,
        )
        print(f"{task_id} {record.status} {record.evidence_id}")
        failed = failed or record.status != "PASS"
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
