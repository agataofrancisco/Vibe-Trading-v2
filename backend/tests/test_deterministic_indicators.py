from __future__ import annotations

import pandas as pd
import pytest

from backend.strategies.deterministic import RsiReversalStrategy, SmaCrossStrategy, _atr, _rsi


def _frame(close):
    values = [float(value) for value in close]
    return pd.DataFrame(
        {
            "open": values,
            "high": [value + 1.0 for value in values],
            "low": [value - 1.0 for value in values],
            "close": values,
            "volume": [1.0] * len(values),
        }
    )


def test_sma_strategy_requires_new_crossover_not_persistent_state():
    persistent = _frame([float(i) for i in range(1, 80)])
    result = SmaCrossStrategy().analyze(
        persistent, "EURUSD", "M15", {"fast": 3, "slow": 5, "rr": 2.0}
    )

    assert result.signal == "no_trade"
    assert "No new SMA crossover" in " ".join(result.reasons)


def test_sma_strategy_emits_on_exact_closed_bar_crossover():
    close = [10.0] * 10 + [9.0, 9.0, 9.0, 12.0]
    result = SmaCrossStrategy().analyze(
        _frame(close), "EURUSD", "M15", {"fast": 2, "slow": 4, "rr": 2.0}
    )

    assert result.signal == "long"
    assert "crossed above" in " ".join(result.reasons)


def test_rsi_monotonic_up_down_and_flat_have_reference_values():
    assert _rsi(pd.Series(range(30), dtype=float), 14).iloc[-1] == pytest.approx(100.0)
    assert _rsi(pd.Series(range(30, 0, -1), dtype=float), 14).iloc[-1] == pytest.approx(0.0)
    assert _rsi(pd.Series([10.0] * 30), 14).iloc[-1] == pytest.approx(50.0)


def test_flat_rsi_does_not_create_reversal_signal():
    result = RsiReversalStrategy().analyze(
        _frame([10.0] * 30), "EURUSD", "M15", {"length": 14, "lower": 30, "upper": 70, "rr": 1.8}
    )

    assert result.signal == "no_trade"
    assert result.context["atr"] == pytest.approx(_atr(_frame([10.0] * 30), 14))
