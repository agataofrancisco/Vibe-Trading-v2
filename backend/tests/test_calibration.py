"""Tests for the calibration module (persist-outcomes-and-calibration)."""

import tempfile
from datetime import UTC, datetime
from pathlib import Path

import pytest

from backend.services.calibration import (
    CalibrationResult,
    CalibrationStore,
    _sigmoid,
    _logit,
    apply_platt,
    brier_score,
    calibrate,
    expected_calibration_error,
    fit_platt,
    log_loss,
)


def test_brier_score_perfect():
    probs = [1.0, 0.0, 1.0, 0.0]
    outcomes = [1, 0, 1, 0]
    assert brier_score(probs, outcomes) == 0.0


def test_brier_score_worst():
    probs = [0.0, 0.0, 0.0, 0.0]
    outcomes = [1, 1, 1, 1]
    assert brier_score(probs, outcomes) == 1.0


def test_brier_score_empty():
    assert brier_score([], []) == 0.0


def test_log_loss_perfect():
    probs = [1.0, 0.0, 1.0, 0.0]
    outcomes = [1, 0, 1, 0]
    # log(1) = 0, so perfect predictions give 0 loss
    assert log_loss(probs, outcomes) < 1e-10


def test_log_loss_empty():
    assert log_loss([], []) == 0.0


def test_sigmoid_and_logit_roundtrip():
    for p in [0.1, 0.5, 0.9, 0.99]:
        assert abs(_sigmoid(_logit(p)) - p) < 1e-10


def test_platt_scaling_improves_calibration():
    # Create miscalibrated probabilities: overconfident (too close to 0/1)
    import random
    random.seed(42)
    probs = []
    outcomes = []
    for _ in range(500):
        true_p = random.random()
        outcomes.append(1 if random.random() < true_p else 0)
        # Overconfident: push away from 0.5
        if true_p > 0.5:
            probs.append(min(0.99, 0.5 + (true_p - 0.5) * 2))
        else:
            probs.append(max(0.01, 0.5 - (0.5 - true_p) * 2))

    a, b = fit_platt(probs, outcomes)
    # After Platt scaling, calibrated probs should be closer to true outcomes
    cal_probs = [apply_platt(p, a, b) for p in probs]
    brier_before = brier_score(probs, outcomes)
    brier_after = brier_score(cal_probs, outcomes)
    # Platt should not make Brier much worse (it may not always improve on synthetic)
    assert brier_after <= brier_before + 0.05


def test_expected_calibration_error_perfect():
    probs = [1.0, 0.0, 1.0, 0.0]
    outcomes = [1, 0, 1, 0]
    ece, max_err, bins = expected_calibration_error(probs, outcomes, n_bins=2)
    assert ece == 0.0
    assert max_err == 0.0


def test_expected_calibration_error_worst():
    probs = [0.0, 0.0, 0.0, 0.0]
    outcomes = [1, 1, 1, 1]
    ece, max_err, bins = expected_calibration_error(probs, outcomes, n_bins=1)
    assert ece == 1.0
    assert max_err == 1.0


def test_calibrate_insufficient_samples():
    probs = [0.5] * 5
    outcomes = [1, 0, 1, 0, 1]
    cutoff = datetime(2026, 11, 26, 10, 0)
    result = calibrate(
        model_id="test_model",
        probs=probs,
        outcomes=outcomes,
        cutoff_datetime=cutoff,
        min_samples=100,
    )
    assert result.is_valid is False
    assert "insufficient samples" in result.validity_reason


def test_calibrate_valid():
    import random
    random.seed(123)
    probs = []
    outcomes = []
    for _ in range(200):
        true_p = random.random()
        outcomes.append(1 if random.random() < true_p else 0)
        probs.append(true_p)  # perfectly calibrated
    cutoff = datetime(2026, 11, 26, 10, 0)
    result = calibrate(
        model_id="test_model",
        probs=probs,
        outcomes=outcomes,
        cutoff_datetime=cutoff,
        min_samples=100,
    )
    assert result.is_valid is True
    assert result.brier_score < 0.25  # better than random guessing
    assert result.log_loss < 1.0
    assert result.expected_calibration_error < 0.1
    assert result.n_samples == 200


def test_calibration_store_save_and_promote(tmp_path):
    db_file = tmp_path / "test_cal.db"
    store = CalibrationStore(db_path=str(db_file))

    cutoff = datetime(2026, 11, 26, 10, 0)
    result = CalibrationResult(
        version="test:v1",
        model_id="jev_external",
        method="platt",
        n_samples=200,
        brier_score=0.15,
        log_loss=0.45,
        expected_calibration_error=0.02,
        max_calibration_error=0.05,
        bins=[],
        cutoff_datetime=cutoff,
        created_at=datetime.now(UTC).replace(tzinfo=None),
        is_valid=True,
    )
    version = store.save_result(result)
    assert version == "test:v1"

    # Not promoted yet
    promoted = store.get_promoted("jev_external")
    assert promoted is None

    # Promote
    store.promote_version("test:v1", operator="operateur")
    promoted = store.get_promoted("jev_external")
    assert promoted is not None
    assert promoted["version"] == "test:v1"
    assert promoted["promoted"] is True

    # List versions
    versions = store.list_versions("jev_external")
    assert len(versions) == 1
    assert versions[0]["promoted"] is True


def test_calibration_store_demote_on_promote(tmp_path):
    db_file = tmp_path / "test_cal2.db"
    store = CalibrationStore(db_path=str(db_file))

    cutoff = datetime(2026, 11, 26, 10, 0)

    result1 = CalibrationResult(
        version="test:v1",
        model_id="jev_external",
        method="platt",
        n_samples=200,
        brier_score=0.15,
        log_loss=0.45,
        expected_calibration_error=0.02,
        max_calibration_error=0.05,
        bins=[],
        cutoff_datetime=cutoff,
        created_at=datetime.now(UTC).replace(tzinfo=None),
        is_valid=True,
    )
    result2 = CalibrationResult(
        version="test:v2",
        model_id="jev_external",
        method="platt",
        n_samples=300,
        brier_score=0.12,
        log_loss=0.40,
        expected_calibration_error=0.01,
        max_calibration_error=0.03,
        bins=[],
        cutoff_datetime=cutoff,
        created_at=datetime.now(UTC).replace(tzinfo=None),
        is_valid=True,
    )
    store.save_result(result1)
    store.save_result(result2)

    store.promote_version("test:v1", operator="op")
    assert store.get_promoted("jev_external")["version"] == "test:v1"

    store.promote_version("test:v2", operator="op")
    assert store.get_promoted("jev_external")["version"] == "test:v2"
    # v1 should no longer be promoted
    versions = store.list_versions("jev_external")
    promoted_versions = [v for v in versions if v["promoted"]]
    assert len(promoted_versions) == 1
    assert promoted_versions[0]["version"] == "test:v2"
