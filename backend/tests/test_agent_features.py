from __future__ import annotations

import pandas as pd
import pytest

from backend.agents import features
from backend.agents.features import (
    FeatureError,
    atr,
    atr_pct,
    body_ratio,
    build_feature_snapshot,
    candle_direction,
    detect_bos_choch,
    detect_fvg,
    detect_liquidity_sweep,
    detect_order_block,
    ema,
    ema_value,
    is_bearish_engulfing,
    is_bullish_engulfing,
    is_doji,
    lower_wick_ratio,
    market_structure,
    power_of_three,
    premium_discount,
    rejection_signal,
    relative_volume,
    session_of,
    spread_bps,
    upper_wick_ratio,
)


def _flat_frame(
    count: int = 30,
    *,
    open_price: float = 100.0,
    close_price: float = 100.2,
    high: float = 101.0,
    low: float = 99.0,
    volume: float = 10.0,
    start: str = "2026-01-01",
    freq: str = "5min",
) -> pd.DataFrame:
    index = pd.date_range(start, periods=count, freq=freq, tz="UTC")
    return pd.DataFrame(
        {
            "open": [open_price] * count,
            "high": [high] * count,
            "low": [low] * count,
            "close": [close_price] * count,
            "volume": [volume] * count,
        },
        index=index,
    )


def _uptrend(count: int = 30) -> pd.DataFrame:
    rows = []
    for index in range(count):
        base = 100.0 + index
        rows.append(
            {
                "open": base - 0.5,
                "high": base + 1.0,
                "low": base - 1.0,
                "close": base + 0.5,
                "volume": 10.0,
            }
        )
    return pd.DataFrame(rows)


def _downtrend(count: int = 30) -> pd.DataFrame:
    rows = []
    for index in range(count):
        base = 200.0 - index
        rows.append(
            {
                "open": base + 0.5,
                "high": base + 1.0,
                "low": base - 1.0,
                "close": base - 0.5,
                "volume": 10.0,
            }
        )
    return pd.DataFrame(rows)


def test_atr_and_atr_pct_on_constant_range() -> None:
    frame = _flat_frame(30)
    assert atr(frame, 14) == pytest.approx(2.0)
    assert atr_pct(frame, 14) == pytest.approx(2.0 / 100.2 * 100.0)


def test_ema_matches_expected_values() -> None:
    values = ema(pd.Series([1.0, 2.0, 3.0]), 2)
    assert values is not None
    assert values.iloc[-1] == pytest.approx(2.5555555556)
    assert ema_value(pd.Series([1.0, 2.0, 3.0]), 2) == pytest.approx(2.5555555556)
    assert ema_value(pd.Series([1.0, 2.0]), 5) is None


def test_body_and_wick_ratios() -> None:
    row = pd.Series({"open": 100.0, "high": 105.0, "low": 95.0, "close": 104.0})
    assert body_ratio(row) == pytest.approx(0.4)
    assert upper_wick_ratio(row) == pytest.approx(0.1)
    assert lower_wick_ratio(row) == pytest.approx(0.5)
    assert is_doji(row) is False
    assert candle_direction(row) == "bullish"


def test_doji_and_relative_volume() -> None:
    doji = pd.Series({"open": 100.0, "high": 101.0, "low": 99.0, "close": 100.1})
    assert is_doji(doji) is True
    assert body_ratio(doji) == pytest.approx(0.05)

    frame = _flat_frame(21, volume=10.0)
    frame.loc[frame.index[-1], "volume"] = 30.0
    assert relative_volume(frame, 20) == pytest.approx(3.0)
    assert relative_volume(_flat_frame(5), 20) is None


def test_spread_bps() -> None:
    assert spread_bps(2400.0, 2400.8) == pytest.approx(0.8 / 2400.4 * 10_000.0)
    assert spread_bps(2400.0, 2399.0) is None
    assert spread_bps(None, 2400.0) is None


def test_feature_validation_rejects_bad_frames() -> None:
    with pytest.raises(FeatureError):
        atr(pd.DataFrame())
    with pytest.raises(FeatureError):
        atr(pd.DataFrame({"open": [1], "high": [2], "low": [0]}))
    with pytest.raises(FeatureError):
        atr(pd.DataFrame({"open": [1], "high": [0], "low": [2], "close": [1]}))
    with pytest.raises(FeatureError):
        atr(pd.DataFrame({"open": [1], "high": [2], "low": [0], "close": [None]}))


def test_insufficient_data_returns_none() -> None:
    assert atr(_flat_frame(5), 14) is None
    assert atr_pct(_flat_frame(5), 14) is None
    assert detect_liquidity_sweep(_flat_frame(5)) is None
    assert market_structure(_flat_frame(5)) is None
    assert detect_bos_choch(_flat_frame(5)) is None
    assert detect_fvg(_flat_frame(2)) is None
    assert detect_order_block(_flat_frame(3)) is None
    assert premium_discount(_flat_frame(10)) is None
    assert power_of_three(_flat_frame(10)) is None


def test_liquidity_sweep_high_and_low() -> None:
    high_frame = _flat_frame(25)
    high_frame.loc[high_frame.index[-1], ["open", "high", "low", "close"]] = [100.0, 103.0, 99.5, 100.5]
    sweep = detect_liquidity_sweep(high_frame)
    assert sweep is not None
    assert sweep["type"] == "sweep_high"
    assert sweep["direction"] == "bearish"

    low_frame = _flat_frame(25)
    low_frame.loc[low_frame.index[-1], ["open", "high", "low", "close"]] = [100.0, 100.5, 97.0, 100.5]
    sweep = detect_liquidity_sweep(low_frame)
    assert sweep is not None
    assert sweep["type"] == "sweep_low"
    assert sweep["direction"] == "bullish"

    inside = _flat_frame(25)
    inside.loc[inside.index[-1], ["open", "high", "low", "close"]] = [100.0, 100.5, 99.5, 100.2]
    assert detect_liquidity_sweep(inside) is None


def test_market_structure_trends_and_range() -> None:
    assert market_structure(_uptrend(30)) == "bullish_HH_HL"
    assert market_structure(_downtrend(30)) == "bearish_LH_LL"
    assert market_structure(_flat_frame(30)) == "range"


def test_bos_and_choch() -> None:
    breakout = _flat_frame(20)
    breakout.loc[breakout.index[-1], ["open", "high", "low", "close"]] = [100.0, 102.5, 99.5, 102.0]
    assert detect_bos_choch(breakout) == "bullish_BOS"

    breakdown = _flat_frame(20)
    breakdown.loc[breakdown.index[-1], ["open", "high", "low", "close"]] = [100.0, 100.5, 97.5, 98.0]
    assert detect_bos_choch(breakdown) == "bearish_BOS"

    frame = _uptrend(30)
    frame.loc[frame.index[-1], ["open", "high", "low", "close"]] = [128.0, 128.5, 120.0, 121.0]
    original_structure = features.market_structure
    features.market_structure = lambda *_args, **_kwargs: "bullish_HH_HL"
    try:
        assert detect_bos_choch(frame) == "bearish_CHOCH"
    finally:
        features.market_structure = original_structure


def test_fvg_bullish_bearish_and_none() -> None:
    bullish = pd.DataFrame(
        {
            "open": [99.5, 100.2, 102.2],
            "high": [100.0, 101.0, 103.0],
            "low": [99.0, 100.0, 102.0],
            "close": [99.8, 100.8, 102.8],
        }
    )
    fvg = detect_fvg(bullish)
    assert fvg is not None
    assert fvg["type"] == "bullish_FVG"
    assert fvg["lower"] == pytest.approx(100.0)
    assert fvg["upper"] == pytest.approx(102.0)

    bearish = pd.DataFrame(
        {
            "open": [100.5, 99.8, 98.2],
            "high": [101.0, 100.0, 98.5],
            "low": [100.0, 99.0, 97.5],
            "close": [100.2, 99.2, 97.8],
        }
    )
    fvg = detect_fvg(bearish)
    assert fvg is not None
    assert fvg["type"] == "bearish_FVG"

    none_frame = pd.DataFrame(
        {
            "open": [100.0, 100.0, 100.0],
            "high": [101.0, 101.0, 101.0],
            "low": [99.0, 99.0, 99.0],
            "close": [100.2, 100.2, 100.2],
        }
    )
    assert detect_fvg(none_frame) is None


def test_order_block_detects_last_opposite_candle() -> None:
    frame = _flat_frame(20)
    bearish = pd.DataFrame(
        {
            "open": [100.0],
            "high": [100.5],
            "low": [98.5],
            "close": [99.0],
            "volume": [10.0],
        }
    )
    displacement = pd.DataFrame(
        {
            "open": [99.0],
            "high": [104.5],
            "low": [98.8],
            "close": [104.0],
            "volume": [20.0],
        }
    )
    frame = pd.concat([frame, bearish, displacement], ignore_index=True)

    order_block = detect_order_block(frame)
    assert order_block is not None
    assert order_block["type"] == "bullish_OB"
    assert order_block["lower"] == pytest.approx(98.5)
    assert order_block["upper"] == pytest.approx(100.5)


def test_premium_discount_zones() -> None:
    def zone_frame(close: float) -> pd.DataFrame:
        return _flat_frame(
            50,
            open_price=close - 1.0,
            close_price=close,
            high=200.0,
            low=100.0,
        )

    assert premium_discount(zone_frame(190.0)) == "premium"
    assert premium_discount(zone_frame(110.0)) == "discount"
    assert premium_discount(zone_frame(150.0)) == "equilibrium"


def test_power_of_three_bearish_distribution() -> None:
    rows = []
    for _ in range(30):
        rows.append({"open": 100.0, "high": 101.0, "low": 99.0, "close": 100.2, "volume": 10.0})
    for index in range(15):
        if index < 5:
            rows.append({"open": 100.0, "high": 103.0, "low": 99.0, "close": 100.5, "volume": 20.0})
        else:
            rows.append({"open": 100.0, "high": 100.5, "low": 99.5, "close": 100.0, "volume": 10.0})
    for index in range(15):
        price = 100.0 - index * 0.2
        rows.append(
            {
                "open": price + 0.1,
                "high": price + 0.2,
                "low": price - 0.3,
                "close": price - 0.1,
                "volume": 30.0,
            }
        )
    frame = pd.DataFrame(rows)

    po3 = power_of_three(frame)
    assert po3 is not None
    assert po3["compression"] is True
    assert po3["sweep_high"] is True
    assert po3["direction"] == "bearish"
    assert po3["phase"] == "distribution"


def test_session_of_utc_hours() -> None:
    assert session_of(pd.Timestamp("2026-01-05 02:00", tz="UTC")) == "asia"
    assert session_of(pd.Timestamp("2026-01-05 08:00", tz="UTC")) == "london"
    assert session_of(pd.Timestamp("2026-01-05 14:00", tz="UTC")) == "ny"
    assert session_of(pd.Timestamp("2026-01-05 22:00", tz="UTC")) == "off_hours"
    assert session_of(None) is None


def test_engulfing_and_rejection_helpers() -> None:
    bullish = pd.DataFrame(
        {
            "open": [101.0, 99.5],
            "high": [101.5, 102.5],
            "low": [100.0, 99.0],
            "close": [100.5, 102.0],
        }
    )
    assert is_bullish_engulfing(bullish) is True

    bearish = pd.DataFrame(
        {
            "open": [99.0, 101.5],
            "high": [100.0, 102.0],
            "low": [98.5, 98.5],
            "close": [99.5, 98.8],
        }
    )
    assert is_bearish_engulfing(bearish) is True

    rejection = pd.DataFrame(
        {
            "open": [100.0],
            "high": [100.4],
            "low": [97.0],
            "close": [100.3],
        }
    )
    assert rejection_signal(rejection) == "bullish_rejection"


def test_build_feature_snapshot_returns_all_contract_fields() -> None:
    count = 250
    rows = []
    for index in range(count):
        base = 100.0 + index * 0.1
        rows.append(
            {
                "open": base,
                "high": base + 1.0,
                "low": base - 1.0,
                "close": base + 0.5,
                "volume": 10.0 + index % 5,
            }
        )
    index = pd.date_range("2026-01-01", periods=count, freq="5min", tz="UTC")
    frame = pd.DataFrame(rows, index=index)

    snapshot = build_feature_snapshot(frame, "M5")
    assert snapshot.atr is not None
    assert snapshot.atr_pct is not None
    assert snapshot.ema_fast is not None
    assert snapshot.ema_slow is not None
    assert snapshot.ema_trend is not None
    assert snapshot.body_ratio is not None
    assert snapshot.session in {"asia", "london", "ny", "off_hours"}
    assert snapshot.extra["timeframe"] == "M5"
    assert "power_of_three" in snapshot.extra
