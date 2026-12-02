from datetime import UTC, datetime
from decimal import Decimal

import pytest

from backend.crypto.breakout_backtest import (
    breakout_decision,
    run_breakout_backtest,
    run_long_cash_segment,
    sma200_decision,
    time_series_momentum_decision,
)
from backend.crypto.providers import ProviderError, parse_closed_klines
from backend.crypto.risk import SymbolRules


def _bar(index: int, close: str):
    open_ms = int(datetime(2024, 1, 1, tzinfo=UTC).timestamp() * 1000) + index * 86_400_000
    price = Decimal(close)
    return {"open_ms": open_ms, "available_ms": open_ms + 86_400_000,
            "open": price, "high": price, "low": price, "close": price,
            "volume": Decimal("1")}


def test_breakout_entry_compares_close_only_to_prior_bars():
    bars = [_bar(0, "10"), _bar(1, "9"), _bar(2, "11")]

    assert breakout_decision(bars, lookback=2, position_open=False)["action"] == "enter_long"
    assert breakout_decision(bars[:2], lookback=2, position_open=False)["reason"] == "insufficient_warmup"


def test_breakout_exit_requires_close_below_prior_range_low():
    bars = [_bar(0, "10"), _bar(1, "11"), _bar(2, "9")]

    decision = breakout_decision(bars, lookback=2, position_open=True)

    assert decision == {"action": "exit_long", "reason": "close_below_prior_range_low"}


def test_sma200_long_cash_rule_uses_current_and_prior_closes():
    bars = [_bar(index, "100") for index in range(199)] + [_bar(199, "101")]

    assert sma200_decision(bars, lookback=200, position_open=False)["action"] == "enter_long"
    assert sma200_decision(bars, lookback=200, position_open=True)["action"] == "hold"


def test_time_series_momentum_compares_with_exact_prior_observation():
    bars = [_bar(index, "100") for index in range(365)] + [_bar(365, "101")]

    assert time_series_momentum_decision(bars, lookback=365, position_open=False)["action"] == "enter_long"
    bars[-1]["close"] = Decimal("99")
    assert time_series_momentum_decision(bars, lookback=365, position_open=True)["action"] == "exit_long"


def test_sma_segment_fills_after_signal_and_marks_open_position():
    bars = [_bar(index, str(100 + index)) for index in range(300)]

    result = run_long_cash_segment(
        bars, symbol="BTCUSDT", start=200, end=300, lookback=200,
        decision_fn=sma200_decision,
        rules=SymbolRules(Decimal(0), Decimal("0.00000001"), Decimal(0)),
        fee_bps_per_side=Decimal("10"), slippage_bps_per_side=Decimal("5"),
    )

    assert result["strategy"]["open_position"] is True
    assert result["strategy"]["closed_trades"] == 0
    assert result["strategy"]["ending_equity"] != result["strategy"]["starting_equity"]


def test_daily_binance_parser_requires_utc_day_continuity():
    interval_ms = 86_400_000
    rows = []
    for index in range(2):
        opened = index * interval_ms
        rows.append([opened, "100", "101", "99", "100", "1", opened + interval_ms - 1])

    assert len(parse_closed_klines(rows, 2 * interval_ms, interval_ms=interval_ms)) == 2
    gap_row = rows[1].copy()
    gap_row[0] = interval_ms * 2
    gap_row[6] = interval_ms * 3 - 1
    with pytest.raises(ProviderError, match="gap"):
        parse_closed_klines([rows[0], gap_row], 3 * interval_ms, interval_ms=interval_ms)


def test_breakout_backtest_reports_missing_days_without_synthesizing():
    bars = [_bar(index, "100") for index in range(500)]
    bars.pop(201)

    result = run_breakout_backtest(bars, symbol="BTCUSDT", data_hash="test", lookbacks=(50,))

    assert result["source_gaps"] == {"gap_count": 1, "missing_days": 1, "largest_gap_days": 1}


def test_daily_history_can_skip_partial_exchange_session_explicitly():
    interval_ms = 86_400_000
    rows = []
    for index in range(3):
        opened = index * interval_ms
        closed = opened + interval_ms - 1
        if index == 1:
            closed = opened + 30 * 60_000 - 1
        rows.append([opened, "100", "101", "99", "100", "1", closed])

    bars = parse_closed_klines(rows, 3 * interval_ms, interval_ms=interval_ms,
                               allow_gaps=True, skip_partial=True)

    assert [bar["open_ms"] for bar in bars] == [0, 2 * interval_ms]
