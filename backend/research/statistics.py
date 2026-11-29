"""Selection-bias statistics (pure functions, no I/O).

* Probabilistic / Deflated Sharpe Ratio — Bailey & López de Prado (2014),
  "The Deflated Sharpe Ratio", Journal of Portfolio Management.
* Probability of Backtest Overfitting via CSCV — Bailey, Borwein, López de
  Prado & Zhu (2014), "The Probability of Backtest Overfitting".

Sharpe ratios here are **per observation** (per trade or per day), never
annualised: the DSR formulas are stated in those units.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from itertools import combinations
from statistics import NormalDist
from typing import Sequence

import numpy as np

EULER_GAMMA = 0.5772156649015329
_N = NormalDist()


@dataclass(frozen=True)
class ReturnMoments:
    n: int
    mean: float
    std: float
    sharpe: float | None  # None when undefined (n < 2 or zero variance)
    skew: float
    kurtosis: float  # Pearson kurtosis (normal = 3), not excess


def moments(returns: Sequence[float]) -> ReturnMoments:
    x = np.asarray([float(r) for r in returns if r is not None and math.isfinite(float(r))], dtype=float)
    n = int(x.size)
    if n == 0:
        return ReturnMoments(0, 0.0, 0.0, None, 0.0, 3.0)
    mean = float(x.mean())
    std = float(x.std(ddof=1)) if n > 1 else 0.0
    if n < 2 or std <= 1e-12:
        return ReturnMoments(n, mean, std, None, 0.0, 3.0)
    z = (x - mean) / float(x.std(ddof=0))
    return ReturnMoments(n, mean, std, mean / std, float(np.mean(z**3)), float(np.mean(z**4)))


def probabilistic_sharpe_ratio(
    sharpe: float, n_obs: int, skew: float = 0.0, kurtosis: float = 3.0, benchmark: float = 0.0
) -> float | None:
    """P(true Sharpe > benchmark) given the observed per-observation Sharpe."""
    if n_obs < 2:
        return None
    denominator = 1.0 - skew * sharpe + (kurtosis - 1.0) / 4.0 * sharpe**2
    if denominator <= 0:
        return None
    return _N.cdf((sharpe - benchmark) * math.sqrt(n_obs - 1) / math.sqrt(denominator))


def expected_max_sharpe(n_trials: int, sharpe_variance: float) -> float:
    """Expected maximum Sharpe among ``n_trials`` unskilled trials (the DSR threshold)."""
    if n_trials <= 1 or sharpe_variance <= 0:
        return 0.0
    first = _N.inv_cdf(1.0 - 1.0 / n_trials)
    second = _N.inv_cdf(1.0 - 1.0 / (n_trials * math.e))
    return math.sqrt(sharpe_variance) * ((1.0 - EULER_GAMMA) * first + EULER_GAMMA * second)


@dataclass(frozen=True)
class DeflatedSharpe:
    sharpe: float | None
    n_obs: int
    n_trials: int
    sharpe_variance: float
    threshold: float  # expected max Sharpe under the null, given the search
    psr: float | None  # vs zero
    dsr: float | None  # vs threshold

    def to_dict(self) -> dict[str, float | int | None]:
        return dict(vars(self))


def deflated_sharpe_ratio(
    returns: Sequence[float], n_trials: int, trial_sharpes: Sequence[float]
) -> DeflatedSharpe:
    """DSR of ``returns`` after a search of ``n_trials`` whose Sharpes were ``trial_sharpes``."""
    m = moments(returns)
    finite = [float(s) for s in trial_sharpes if s is not None and math.isfinite(float(s))]
    variance = float(np.var(finite, ddof=1)) if len(finite) > 1 else 0.0
    threshold = expected_max_sharpe(max(1, int(n_trials)), variance)
    if m.sharpe is None:
        return DeflatedSharpe(None, m.n, int(n_trials), variance, threshold, None, None)
    psr = probabilistic_sharpe_ratio(m.sharpe, m.n, m.skew, m.kurtosis, 0.0)
    dsr = probabilistic_sharpe_ratio(m.sharpe, m.n, m.skew, m.kurtosis, threshold)
    return DeflatedSharpe(m.sharpe, m.n, int(n_trials), variance, threshold, psr, dsr)


def deflated_sharpe_from_estimate(
    sharpe: float, n_obs: int, n_trials: int, trial_sharpes: Sequence[float]
) -> DeflatedSharpe:
    """DSR when only a Sharpe estimate and a sample size are known (normal moments assumed)."""
    finite = [float(s) for s in trial_sharpes if s is not None and math.isfinite(float(s))]
    variance = float(np.var(finite, ddof=1)) if len(finite) > 1 else 0.0
    threshold = expected_max_sharpe(max(1, int(n_trials)), variance)
    psr = probabilistic_sharpe_ratio(sharpe, n_obs, 0.0, 3.0, 0.0)
    dsr = probabilistic_sharpe_ratio(sharpe, n_obs, 0.0, 3.0, threshold)
    return DeflatedSharpe(sharpe, int(n_obs), int(n_trials), variance, threshold, psr, dsr)


@dataclass(frozen=True)
class PBOResult:
    pbo: float | None
    n_strategies: int
    n_observations: int
    partitions: int
    combinations: int
    reason: str | None = None

    def to_dict(self) -> dict[str, float | int | str | None]:
        return dict(vars(self))


def _block_sharpe(block: np.ndarray) -> np.ndarray:
    std = block.std(axis=0, ddof=1)
    mean = block.mean(axis=0)
    with np.errstate(divide="ignore", invalid="ignore"):
        sr = np.where(std > 1e-12, mean / std, 0.0)
    return sr


def probability_of_backtest_overfitting(matrix: np.ndarray, partitions: int = 16) -> PBOResult:
    """CSCV estimate of PBO.

    ``matrix`` is T x N: aligned per-period returns of N candidate strategies
    over the same T periods. Rows are cut into ``partitions`` contiguous blocks;
    every half/half split is an in-sample / out-of-sample pair. PBO is the share
    of splits where the in-sample winner ranks at or below the median out of
    sample.
    """
    data = np.asarray(matrix, dtype=float)
    if data.ndim != 2:
        return PBOResult(None, 0, 0, partitions, 0, "matrix must be 2-D")
    t, n = data.shape
    if n < 2:
        return PBOResult(None, n, t, partitions, 0, "needs at least 2 strategies")
    if partitions % 2 or partitions < 2:
        return PBOResult(None, n, t, partitions, 0, "partitions must be an even number >= 2")
    if t < partitions * 2:
        return PBOResult(None, n, t, partitions, 0, f"needs at least {partitions * 2} aligned observations")
    blocks = np.array_split(np.arange(t - t % partitions), partitions)
    below = 0
    total = 0
    for chosen in combinations(range(partitions), partitions // 2):
        is_rows = np.concatenate([blocks[i] for i in chosen])
        oos_rows = np.concatenate([blocks[i] for i in range(partitions) if i not in chosen])
        best = int(np.argmax(_block_sharpe(data[is_rows])))
        oos = _block_sharpe(data[oos_rows])
        # relative rank of the IS winner out of sample, in (0, 1)
        rank = (np.sum(oos < oos[best]) + 0.5 * (np.sum(oos == oos[best]) - 1) + 1) / (n + 1)
        logit = math.log(rank / (1.0 - rank))
        below += 1 if logit <= 0 else 0
        total += 1
    return PBOResult(below / total, n, t, partitions, total)


def evaporation_curve(trial_sharpes: Sequence[float]) -> list[dict[str, float | int]]:
    """Best Sharpe so far vs the deflation threshold implied by the search so far."""
    curve = []
    seen: list[float] = []
    best = -math.inf
    for k, sharpe in enumerate(trial_sharpes, start=1):
        if sharpe is None or not math.isfinite(float(sharpe)):
            continue
        seen.append(float(sharpe))
        best = max(best, float(sharpe))
        variance = float(np.var(seen, ddof=1)) if len(seen) > 1 else 0.0
        curve.append({"trial": k, "best_sharpe": best, "threshold": expected_max_sharpe(len(seen), variance)})
    return curve
