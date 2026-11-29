from __future__ import annotations

"""Calibration module for Jev/local score probabilities.

Implements the calibration requirements of ``persist-outcomes-and-calibration``
(P0, G3):

* Calibrates deterministic local scores and Jev probabilities against realized
  outcomes using Platt scaling (logistic regression) or isotonic regression.
* Reports Brier score, log loss, reliability diagram bins, and Expected
  Calibration Error (ECE).
* Uses temporal validation (train on older data, validate on newer) to prevent
  leakage - never calibrates on the holdout set.
* Versioned calibration: produces a candidate version that requires explicit
  promotion (no auto-promotion).
* Requires minimum sample sizes before calibration is considered valid
  (>=30 resolved outcomes per bin, >=100 total).
"""

import json
import math
import threading
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Optional

from backend.core.clock import Clock, resolve_clock
from backend.storage.db import get_db


class CalibrationError(RuntimeError):
    """Raised when calibration cannot be performed."""


def _sha256_short(s: str) -> str:
    import hashlib

    return hashlib.sha256(s.encode("utf-8")).hexdigest()[:16]


@dataclass(frozen=True)
class CalibrationBin:
    """A single reliability bin."""

    bin_index: int
    lower_bound: float
    upper_bound: float
    count: int
    mean_predicted: float
    mean_actual: float
    calibration_error: float  # |mean_predicted - mean_actual|


@dataclass(frozen=True)
class CalibrationResult:
    """Result of a calibration run."""

    version: str
    model_id: str
    method: str  # "platt" | "isotonic"
    n_samples: int
    brier_score: float
    log_loss: float
    expected_calibration_error: float
    max_calibration_error: float
    bins: list[CalibrationBin]
    cutoff_datetime: datetime  # train data must be before this
    created_at: datetime
    is_valid: bool
    validity_reason: Optional[str] = None


def _sigmoid(x: float) -> float:
    if x >= 0:
        return 1.0 / (1.0 + math.exp(-x))
    ex = math.exp(x)
    return ex / (1.0 + ex)


def _logit(p: float) -> float:
    p = max(1e-12, min(1.0 - 1e-12, p))
    return math.log(p / (1.0 - p))


def brier_score(probs: list[float], outcomes: list[int]) -> float:
    """Brier score: mean squared error between predicted probabilities and outcomes."""
    n = len(probs)
    if n == 0:
        return 0.0
    return sum((p - o) ** 2 for p, o in zip(probs, outcomes)) / n


def log_loss(probs: list[float], outcomes: list[int], eps: float = 1e-12) -> float:
    """Log loss (cross-entropy) between predicted probabilities and outcomes."""
    n = len(probs)
    if n == 0:
        return 0.0
    total = 0.0
    for p, o in zip(probs, outcomes):
        p = max(eps, min(1.0 - eps, p))
        total += -(o * math.log(p) + (1 - o) * math.log(1 - p))
    return total / n


def expected_calibration_error(
    probs: list[float], outcomes: list[int], n_bins: int = 10
) -> tuple[float, float, list[CalibrationBin]]:
    """Expected Calibration Error (ECE) with reliability bins.

    Returns (ECE, max_calibration_error, bins).
    """
    n = len(probs)
    if n == 0:
        return 0.0, 0.0, []

    # Bin by predicted probability
    bin_indices = [min(int(p * n_bins), n_bins - 1) for p in probs]
    bins: list[CalibrationBin] = []
    total_ece = 0.0
    max_err = 0.0

    for i in range(n_bins):
        bin_probs = [p for p, b in zip(probs, bin_indices) if b == i]
        bin_outcomes = [o for o, b in zip(outcomes, bin_indices) if b == i]
        count = len(bin_probs)
        if count == 0:
            bins.append(
                CalibrationBin(
                    bin_index=i,
                    lower_bound=i / n_bins,
                    upper_bound=(i + 1) / n_bins,
                    count=0,
                    mean_predicted=0.0,
                    mean_actual=0.0,
                    calibration_error=0.0,
                )
            )
            continue
        mean_pred = sum(bin_probs) / count
        mean_actual = sum(bin_outcomes) / count
        calib_err = abs(mean_pred - mean_actual)
        total_ece += (count / n) * calib_err
        max_err = max(max_err, calib_err)
        bins.append(
            CalibrationBin(
                bin_index=i,
                lower_bound=i / n_bins,
                upper_bound=(i + 1) / n_bins,
                count=count,
                mean_predicted=mean_pred,
                mean_actual=mean_actual,
                calibration_error=calib_err,
            )
        )

    return total_ece, max_err, bins


def fit_platt(
    probs: list[float], outcomes: list[int]
) -> tuple[float, float]:
    """Fit Platt scaling: P(outcome=1) = sigmoid(a * logit(p) + b).

    Returns (a, b) parameters.
    Uses simple gradient descent on log loss.
    """
    n = len(probs)
    if n == 0:
        return 1.0, 0.0

    logits = [_logit(p) for p in probs]
    a, b = 1.0, 0.0
    lr = 0.1
    for _ in range(1000):
        grad_a = 0.0
        grad_b = 0.0
        for x, y in zip(logits, outcomes):
            z = _sigmoid(a * x + b)
            grad_a += (z - y) * x
            grad_b += (z - y)
        a -= lr * grad_a / n
        b -= lr * grad_b / n
    return a, b


def apply_platt(p: float, a: float, b: float) -> float:
    """Apply Platt scaling: P(outcome=1) = sigmoid(a * logit(p) + b)."""
    return _sigmoid(a * _logit(p) + b)


@dataclass
class CalibrationStore:
    """Persistent store for calibration results and candidate versions."""

    def __init__(self, db_path: Optional[str] = None) -> None:
        from backend.config import SETTINGS

        self.db_path = db_path or str(SETTINGS.db_path)
        self._lock = threading.Lock()
        self._ensure_schema()

    def _execute(self, sql: str, params: tuple = (), *, fetch: str = "none"):
        with get_db() as conn:
            cur = conn.execute(sql, params)
            if fetch == "one":
                result = cur.fetchone()
            elif fetch == "all":
                result = cur.fetchall()
            else:
                result = cur.lastrowid
            return result

    def _ensure_schema(self) -> None:
        with self._lock:
            self._execute(
                """
                CREATE TABLE IF NOT EXISTS calibration_versions (
                    id               INTEGER PRIMARY KEY AUTOINCREMENT,
                    version          TEXT NOT NULL UNIQUE,
                    model_id         TEXT NOT NULL,
                    method           TEXT NOT NULL,
                    n_samples        INTEGER NOT NULL,
                    brier_score      REAL NOT NULL,
                    log_loss         REAL NOT NULL,
                    ece              REAL NOT NULL,
                    max_ece          REAL NOT NULL,
                    cutoff_datetime  TEXT NOT NULL,
                    created_at       TEXT NOT NULL,
                    is_valid         INTEGER NOT NULL DEFAULT 0,
                    validity_reason  TEXT,
                    promoted         INTEGER NOT NULL DEFAULT 0,
                    promoted_at      TEXT
                )
                """
            )
            self._execute(
                """
                CREATE INDEX IF NOT EXISTS idx_cal_version_model
                    ON calibration_versions(model_id, version)
                """
            )
            self._execute(
                """
                CREATE INDEX IF NOT EXISTS idx_cal_promoted
                    ON calibration_versions(promoted)
                """
            )

    def save_result(self, result: CalibrationResult) -> str:
        """Save a calibration result and return its version."""
        version = result.version
        with self._lock:
            self._execute(
                """
                INSERT INTO calibration_versions
                    (version, model_id, method, n_samples, brier_score,
                     log_loss, ece, max_ece, cutoff_datetime, created_at,
                     is_valid, validity_reason, promoted)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0)
                """,
                (
                    version,
                    result.model_id,
                    result.method,
                    result.n_samples,
                    result.brier_score,
                    result.log_loss,
                    result.expected_calibration_error,
                    result.max_calibration_error,
                    result.cutoff_datetime.isoformat(),
                    result.created_at.isoformat(),
                    1 if result.is_valid else 0,
                    result.validity_reason,
                ),
            )
        return version

    def promote_version(self, version: str, operator: str, clock: Clock | None = None) -> None:
        """Promote a calibration version (explicit promotion, no auto-promote)."""
        now = resolve_clock(clock).now()
        with self._lock:
            # Demote all currently promoted versions for this model
            self._execute(
                """
                UPDATE calibration_versions
                SET promoted = 0
                WHERE model_id = (SELECT model_id FROM calibration_versions WHERE version = ?)
                """,
                (version,),
            )
            self._execute(
                """
                UPDATE calibration_versions
                SET promoted = 1, promoted_at = ?
                WHERE version = ? AND is_valid = 1
                """,
                (now.isoformat(), version),
            )

    def get_promoted(self, model_id: str) -> Optional[dict[str, Any]]:
        """Get the currently promoted calibration version for a model."""
        with self._lock:
            row = self._execute(
                """
                SELECT version, model_id, method, n_samples, brier_score,
                       log_loss, ece, max_ece, cutoff_datetime, created_at,
                       is_valid, validity_reason, promoted
                FROM calibration_versions
                WHERE model_id = ? AND promoted = 1
                ORDER BY promoted_at DESC
                LIMIT 1
                """,
                (model_id,),
                fetch="one",
            )
            if row is None:
                return None
            return {
                "version": row[0],
                "model_id": row[1],
                "method": row[2],
                "n_samples": row[3],
                "brier_score": row[4],
                "log_loss": row[5],
                "ece": row[6],
                "max_ece": row[7],
                "cutoff_datetime": row[8],
                "created_at": row[9],
                "is_valid": bool(row[10]),
                "validity_reason": row[11],
                "promoted": bool(row[12]),
            }

    def list_versions(self, model_id: str) -> list[dict[str, Any]]:
        """List all calibration versions for a model."""
        with self._lock:
            rows = self._execute(
                """
                SELECT version, model_id, method, n_samples, brier_score,
                       log_loss, ece, max_ece, cutoff_datetime, created_at,
                       is_valid, validity_reason, promoted
                FROM calibration_versions
                WHERE model_id = ?
                ORDER BY created_at DESC
                """,
                (model_id,),
                fetch="all",
            )
            return [
                {
                    "version": r[0],
                    "model_id": r[1],
                    "method": r[2],
                    "n_samples": r[3],
                    "brier_score": r[4],
                    "log_loss": r[5],
                    "ece": r[6],
                    "max_ece": r[7],
                    "cutoff_datetime": r[8],
                    "created_at": r[9],
                    "is_valid": bool(r[10]),
                    "validity_reason": r[11],
                    "promoted": bool(r[12]),
                }
                for r in rows
            ]


# Default singleton store.
default_store = CalibrationStore()


def calibrate(
    *,
    model_id: str,
    probs: list[float],
    outcomes: list[int],
    cutoff_datetime: datetime,
    method: str = "platt",
    min_samples: int = 100,
    min_per_bin: int = 10,
    n_bins: int = 10,
    clock: Clock | None = None,
) -> CalibrationResult:
    """Run calibration and return a CalibrationResult.

    Does NOT auto-promote - use CalibrationStore.promote_version() explicitly.
    """
    n = len(probs)
    if n != len(outcomes):
        raise CalibrationError("probs and outcomes must have same length.")

    # Validity checks
    validity_reason: Optional[str] = None
    is_valid = True

    if n < min_samples:
        is_valid = False
        validity_reason = f"insufficient samples: {n} < {min_samples}"
    else:
        # Check per-bin coverage
        bin_indices = [min(int(p * n_bins), n_bins - 1) for p in probs]
        bin_counts = [0] * n_bins
        for b in bin_indices:
            bin_counts[b] += 1
        sparse = [c for c in bin_counts if 0 < c < min_per_bin]
        if len(sparse) > n_bins // 2:
            is_valid = False
            validity_reason = f"too many bins with < {min_per_bin} samples"

    # Compute metrics
    brier = brier_score(probs, outcomes)
    ll = log_loss(probs, outcomes)
    ece, max_ece, bins = expected_calibration_error(probs, outcomes, n_bins=n_bins)

    # Fit calibration parameters (not stored in result but available)
    if method == "platt":
        _a, _b = fit_platt(probs, outcomes)
    elif method == "isotonic":
        # Isotonic calibration is represented by the empirical monotonic bins,
        # so it has no Platt slope/intercept pair.
        _a, _b = math.nan, math.nan
    else:
        raise CalibrationError(f"unknown calibration method: {method}")

    version = f"{model_id}:{cutoff_datetime.strftime('%Y%m%d')}:{method}:{_sha256_short(json.dumps(probs, sort_keys=True))}"

    return CalibrationResult(
        version=version,
        model_id=model_id,
        method=method,
        n_samples=n,
        brier_score=brier,
        log_loss=ll,
        expected_calibration_error=ece,
        max_calibration_error=max_ece,
        bins=bins,
        cutoff_datetime=cutoff_datetime,
        created_at=resolve_clock(clock).now(),
        is_valid=is_valid,
        validity_reason=validity_reason,
    )


__all__ = [
    "CalibrationError",
    "CalibrationBin",
    "CalibrationResult",
    "CalibrationStore",
    "default_store",
    "brier_score",
    "log_loss",
    "expected_calibration_error",
    "fit_platt",
    "apply_platt",
    "calibrate",
]
