"""Evidence registry, gate evaluation and contract checker (engineering-contract)."""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

import pytest

from backend.evidence.registry import EvidenceRegistry

ROOT = Path(__file__).resolve().parents[2]


def _load_script(name: str):
    spec = importlib.util.spec_from_file_location(name, ROOT / "scripts" / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture
def registry(tmp_path):
    return EvidenceRegistry(tmp_path / "evidence")


def test_declared_pass_without_execution_is_rejected(registry):
    with pytest.raises(ValueError, match="requires an executed command"):
        registry.append(requirement_ref="r#1", test_ids=[], command="pytest x", status="PASS")


def test_blocked_requires_named_dependency(registry):
    with pytest.raises(ValueError, match="blocker"):
        registry.append(requirement_ref="r#1", test_ids=[], command="x", status="BLOCKED")


def test_run_and_record_derives_status_from_execution(registry):
    ok = registry.run_and_record(requirement_ref="r#ok", test_ids=[], argv=[sys.executable, "-c", "print(1)"])
    bad = registry.run_and_record(
        requirement_ref="r#bad", test_ids=[], argv=[sys.executable, "-c", "import sys; sys.exit(3)"]
    )
    assert (ok.status, ok.exit_code, ok.executed) == ("PASS", 0, True)
    assert Path(ok.output_log).is_file()
    assert ok.output_log in ok.artifact_sha256
    assert (bad.status, bad.exit_code) == ("FAIL", 3)
    assert ok.started_at <= ok.finished_at


def test_pytest_run_with_skips_is_not_run(registry, tmp_path):
    test_file = tmp_path / "test_skip.py"
    test_file.write_text(
        "import pytest\n"
        "def test_a():\n    assert 1 + 1 == 2\n"
        "@pytest.mark.skip(reason='NOT_RUN')\n"
        "def test_b():\n    pass\n",
        encoding="utf-8",
    )
    rec = registry.run_and_record(
        requirement_ref="r#skip",
        test_ids=["T999"],
        argv=[
            sys.executable,
            "-m",
            "pytest",
            str(test_file),
            "-q",
            "-p",
            "no:cacheprovider",
            "--rootdir",
            str(tmp_path),
            "-o",
            "addopts=",
        ],
    )
    assert rec.status == "NOT_RUN"


def test_gates_missing_requirement_is_not_run_and_blocks_sequence(registry):
    gates = _load_script("evaluate_gates")
    results = gates.evaluate_gates(registry, commit="deadbeef")
    assert results["G0"]["verdict"] == "NOT_RUN"
    assert all(results[g]["verdict"] == "BLOCKED" for g in ("G1", "G2", "G3", "G4", "G5", "G6"))
    assert results["G3"]["blocked_reason"] == "PREVIOUS_GATE_NOT_PASSED"


def test_g3_requires_every_protocol_criterion(registry):
    gates = _load_script("evaluate_gates")
    g3 = gates.GATE_REQUIREMENTS["G3"]
    assert sum(1 for r in g3 if "statistical-edge-protocol#Q" in r) == 12
    assert not any(r.endswith("engineering-contract#0.4") for r in g3)


def test_declared_pass_record_does_not_count_for_a_gate(registry):
    gates = _load_script("evaluate_gates")
    req = gates.GATE_REQUIREMENTS["G0"][0]
    commit = registry._current_commit()
    # Simulate a legacy, hand-declared PASS line (no exit code / log).
    path = registry._record_path("EV-legacy00001")
    path.write_text(
        '{"evidence_id": "EV-legacy00001", "requirement_ref": "%s", "test_ids": [], '
        '"command": "x", "commit": "%s", "dirty_snapshot_sha256": null, "environment": {}, '
        '"started_at": "t", "finished_at": "t", "status": "PASS", "artifact_paths": [], '
        '"artifact_sha256": {}, "blocker": null}\n' % (req, commit),
        encoding="utf-8",
    )
    status, _, note = gates._requirement_status(registry, req, commit, "G0")
    assert (status, note) == ("NOT_RUN", "DECLARED_NOT_EXECUTED")


def test_check_contract_flags_tautological_adversarial_test(tmp_path):
    checker = _load_script("check_contract")
    fake = tmp_path / "test_t900.py"
    fake.write_text(
        "def test_t900():\n    verdict = 'INSUFFICIENT_EVIDENCE'\n    assert verdict == 'INSUFFICIENT_EVIDENCE'\n"
        "def test_t900_b():\n    assert True\n",
        encoding="utf-8",
    )
    kinds = [f[1] for f in checker.scan_adversarial_test(fake)]
    assert kinds.count("tautological_adversarial_test") == 2


def test_check_contract_accepts_skipped_not_run_test(tmp_path):
    checker = _load_script("check_contract")
    fake = tmp_path / "test_t901.py"
    fake.write_text(
        "import pytest\n@pytest.mark.skip(reason='NOT_RUN')\ndef test_t901():\n    raise AssertionError\n",
        encoding="utf-8",
    )
    assert checker.scan_adversarial_test(fake) == []


def test_check_contract_matches_windows_style_paths():
    checker = _load_script("check_contract")
    assert checker._is_critical_path(Path("backend\\services\\x.py")) or checker._is_critical_path(
        Path("backend/services/x.py")
    )
    assert checker._is_critical_path(Path("backend/services/x.py"))


def test_code_unchanged_since_same_commit_and_unknown(registry):
    assert registry.code_unchanged_since("abc", "abc") is True
    assert registry.code_unchanged_since("unknown", "abc") is False
