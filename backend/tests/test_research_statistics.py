"""Selection-bias statistics: PSR, DSR, expected max Sharpe, PBO (trial-ledger)."""

from __future__ import annotations

import numpy as np
import pytest

from backend.research.statistics import (
    deflated_sharpe_ratio,
    evaporation_curve,
    expected_max_sharpe,
    moments,
    probabilistic_sharpe_ratio,
    probability_of_backtest_overfitting,
)


def test_moments_of_normal_sample():
    rng = np.random.default_rng(0)
    m = moments(rng.normal(0.1, 1.0, 20_000))
    assert m.sharpe == pytest.approx(0.1, abs=0.02)
    assert m.skew == pytest.approx(0.0, abs=0.06)
    assert m.kurtosis == pytest.approx(3.0, abs=0.15)


def test_moments_undefined_cases():
    assert moments([]).sharpe is None
    assert moments([0.5]).sharpe is None
    assert moments([1.0, 1.0, 1.0]).sharpe is None  # zero variance


def test_expected_max_sharpe_matches_order_statistics():
    # E[max of 100 standard normals] ~= 2.51
    assert expected_max_sharpe(100, 1.0) == pytest.approx(2.51, abs=0.05)
    assert expected_max_sharpe(1, 1.0) == 0.0
    assert expected_max_sharpe(50, 0.0) == 0.0
    assert expected_max_sharpe(1000, 1.0) > expected_max_sharpe(10, 1.0)


def test_psr_basic_properties():
    assert probabilistic_sharpe_ratio(0.0, 100) == pytest.approx(0.5)
    assert probabilistic_sharpe_ratio(0.3, 400) > 0.99
    assert probabilistic_sharpe_ratio(0.3, 1) is None


def test_single_trial_dsr_equals_psr():
    rng = np.random.default_rng(1)
    returns = rng.normal(0.15, 1.0, 300)
    result = deflated_sharpe_ratio(returns, n_trials=1, trial_sharpes=[0.15])
    assert result.threshold == 0.0
    assert result.dsr == pytest.approx(result.psr)


def test_more_trials_deflate_the_same_result():
    rng = np.random.default_rng(2)
    returns = rng.normal(0.12, 1.0, 250)
    sharpes_small = list(rng.normal(0.0, 0.1, 5))
    sharpes_large = list(rng.normal(0.0, 0.1, 200))
    few = deflated_sharpe_ratio(returns, 5, sharpes_small)
    many = deflated_sharpe_ratio(returns, 200, sharpes_large)
    assert many.threshold > few.threshold
    assert many.dsr < few.dsr


def test_best_of_many_noise_strategies_is_not_certified():
    """The headline failure mode: pick the best of 100 random strategies."""
    rng = np.random.default_rng(3)
    trials = rng.normal(0.0, 1.0, size=(100, 120))  # 100 strategies, 120 trades, zero edge
    sharpes = [moments(t).sharpe for t in trials]
    best = trials[int(np.argmax(sharpes))]
    raw = deflated_sharpe_ratio(best, 1, [max(sharpes)])
    honest = deflated_sharpe_ratio(best, 100, sharpes)
    assert raw.psr > 0.95  # looks significant on its own
    assert honest.dsr < 0.95  # not after accounting for the search


def test_deflation_does_not_catch_leakage():
    """A leaky 'oracle' passes DSR: only a structural guard can stop it."""
    rng = np.random.default_rng(4)
    oracle = np.abs(rng.normal(1.0, 0.3, 200))  # knows tomorrow: always wins
    sharpes = list(rng.normal(0.0, 0.1, 50)) + [moments(oracle).sharpe]
    assert deflated_sharpe_ratio(oracle, 51, sharpes).dsr > 0.99


def test_pbo_noise_is_around_half_and_true_edge_is_low():
    rng = np.random.default_rng(5)
    noise = rng.normal(0.0, 1.0, size=(320, 12))
    pbo_noise = probability_of_backtest_overfitting(noise, 16)
    assert pbo_noise.combinations == 12870
    assert 0.25 < pbo_noise.pbo < 0.75

    edge = noise.copy()
    edge[:, 3] += 0.6  # one genuinely better strategy, consistently
    assert probability_of_backtest_overfitting(edge, 16).pbo < 0.05


def test_pbo_reports_why_it_cannot_run():
    assert probability_of_backtest_overfitting(np.zeros((100, 1)), 16).pbo is None
    short = probability_of_backtest_overfitting(np.zeros((20, 4)), 16)
    assert short.pbo is None and "aligned observations" in short.reason


def test_evaporation_curve_tracks_running_best_and_threshold():
    curve = evaporation_curve([0.1, -0.2, 0.3, 0.05, None])
    assert [p["best_sharpe"] for p in curve] == [0.1, 0.1, 0.3, 0.3]
    assert curve[0]["threshold"] == 0.0
    assert curve[-1]["threshold"] > curve[1]["threshold"] > 0
