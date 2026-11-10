from __future__ import annotations

from typing import Any, Mapping

import numpy as np
import pandas as pd

from backend.domain.agent_models import AgentFeatures

_REQUIRED_COLUMNS = ("open", "high", "low", "close")


class FeatureError(ValueError):
    """Raised when a bar frame cannot be used for deterministic features."""


def _prepare_frame(df: pd.DataFrame | None) -> pd.DataFrame:
    if df is None or not isinstance(df, pd.DataFrame) or df.empty:
        raise FeatureError("A non-empty OHLC DataFrame is required.")

    missing = [column for column in _REQUIRED_COLUMNS if column not in df.columns]
    if missing:
        raise FeatureError(f"Missing OHLC columns: {', '.join(missing)}.")

    frame = df.copy()
    for column in (*_REQUIRED_COLUMNS, "volume"):
        if column in frame.columns:
            frame[column] = pd.to_numeric(frame[column], errors="coerce")

    ohlc = frame[list(_REQUIRED_COLUMNS)]
    if ohlc.isna().any().any():
        raise FeatureError("OHLC values must be numeric and non-null.")
    if (frame["high"] < frame["low"]).any():
        raise FeatureError("High must be greater than or equal to low.")
    if (frame["high"] < frame[["open", "close"]].max(axis=1)).any():
        raise FeatureError("High must be greater than or equal to open and close.")
    if (frame["low"] > frame[["open", "close"]].min(axis=1)).any():
        raise FeatureError("Low must be less than or equal to open and close.")
    return frame


def _row_range(row: pd.Series) -> float:
    return float(row["high"]) - float(row["low"])


def atr_series(df: pd.DataFrame, period: int = 14) -> pd.Series | None:
    if period <= 0:
        raise ValueError("ATR period must be positive.")
    frame = _prepare_frame(df)
    if len(frame) < period + 1:
        return None
    previous_close = frame["close"].shift(1)
    true_range = pd.concat(
        [
            frame["high"] - frame["low"],
            (frame["high"] - previous_close).abs(),
            (frame["low"] - previous_close).abs(),
        ],
        axis=1,
    ).max(axis=1)
    return true_range.rolling(period).mean()


def atr(df: pd.DataFrame, period: int = 14) -> float | None:
    series = atr_series(df, period)
    if series is None:
        return None
    value = series.iloc[-1]
    return float(value) if pd.notna(value) else None


def atr_pct(df: pd.DataFrame, period: int = 14) -> float | None:
    value = atr(df, period)
    if value is None:
        return None
    close = float(_prepare_frame(df)["close"].iloc[-1])
    if close <= 0:
        return None
    return (value / close) * 100.0


def ema(series: pd.Series, period: int) -> pd.Series | None:
    if period <= 0:
        raise ValueError("EMA period must be positive.")
    numeric = pd.to_numeric(series, errors="coerce")
    if numeric.isna().any():
        raise FeatureError("EMA input must be numeric and non-null.")
    if len(numeric) < period:
        return None
    return numeric.ewm(span=period, adjust=False).mean()


def ema_value(series: pd.Series, period: int) -> float | None:
    values = ema(series, period)
    if values is None:
        return None
    return float(values.iloc[-1])


def body_ratio(row: pd.Series) -> float:
    bar_range = _row_range(row)
    if bar_range <= 0:
        return 0.0
    return abs(float(row["close"]) - float(row["open"])) / bar_range


def upper_wick_ratio(row: pd.Series) -> float:
    bar_range = _row_range(row)
    if bar_range <= 0:
        return 0.0
    wick = float(row["high"]) - max(float(row["open"]), float(row["close"]))
    return max(wick, 0.0) / bar_range


def lower_wick_ratio(row: pd.Series) -> float:
    bar_range = _row_range(row)
    if bar_range <= 0:
        return 0.0
    wick = min(float(row["open"]), float(row["close"])) - float(row["low"])
    return max(wick, 0.0) / bar_range


def is_doji(row: pd.Series, max_body_ratio: float = 0.15) -> bool:
    return body_ratio(row) <= max_body_ratio


def candle_direction(row: pd.Series) -> str:
    if float(row["close"]) > float(row["open"]):
        return "bullish"
    if float(row["close"]) < float(row["open"]):
        return "bearish"
    return "doji"


def relative_volume(df: pd.DataFrame, period: int = 20) -> float | None:
    if period <= 0:
        raise ValueError("Volume period must be positive.")
    frame = _prepare_frame(df)
    if "volume" not in frame.columns or len(frame) < period + 1:
        return None
    prior = frame["volume"].iloc[-period - 1 : -1].mean()
    if pd.isna(prior) or prior <= 0:
        return None
    return float(frame["volume"].iloc[-1] / prior)


def spread_bps(bid: float | None, ask: float | None, mid: float | None = None) -> float | None:
    if bid is None or ask is None:
        return None
    bid_value = float(bid)
    ask_value = float(ask)
    if bid_value <= 0 or ask_value <= 0 or ask_value < bid_value:
        return None
    mid_value = (bid_value + ask_value) / 2.0 if mid is None else float(mid)
    if mid_value <= 0:
        return None
    return ((ask_value - bid_value) / mid_value) * 10_000.0


def trend_strength(df: pd.DataFrame, window: int = 20) -> int:
    frame = _prepare_frame(df)
    if len(frame) < window + 3:
        return 0
    highs = frame["high"].rolling(3).max().dropna()
    lows = frame["low"].rolling(3).min().dropna()
    higher_highs = int((highs.diff() > 0).sum())
    lower_lows = int((lows.diff() < 0).sum())
    return higher_highs - lower_lows


def is_bullish_engulfing(df: pd.DataFrame) -> bool:
    frame = _prepare_frame(df)
    if len(frame) < 2:
        return False
    previous, last = frame.iloc[-2], frame.iloc[-1]
    return bool(
        previous["close"] < previous["open"]
        and last["close"] > last["open"]
        and last["open"] <= previous["close"]
        and last["close"] >= previous["open"]
    )


def is_bearish_engulfing(df: pd.DataFrame) -> bool:
    frame = _prepare_frame(df)
    if len(frame) < 2:
        return False
    previous, last = frame.iloc[-2], frame.iloc[-1]
    return bool(
        previous["close"] > previous["open"]
        and last["close"] < last["open"]
        and last["open"] >= previous["close"]
        and last["close"] <= previous["open"]
    )


def rejection_signal(df: pd.DataFrame) -> str | None:
    frame = _prepare_frame(df)
    last = frame.iloc[-1]
    body = body_ratio(last)
    if lower_wick_ratio(last) >= 0.5 and body <= 0.35 and last["close"] >= last["open"]:
        return "bullish_rejection"
    if upper_wick_ratio(last) >= 0.5 and body <= 0.35 and last["close"] <= last["open"]:
        return "bearish_rejection"
    return None


def session_of(timestamp: Any) -> str | None:
    if timestamp is None:
        return None
    try:
        parsed = pd.Timestamp(timestamp)
    except (TypeError, ValueError):
        return None
    if pd.isna(parsed):
        return None
    if parsed.tzinfo is None:
        parsed = parsed.tz_localize("UTC")
    else:
        parsed = parsed.tz_convert("UTC")
    hour = int(parsed.hour)
    if 0 <= hour < 7:
        return "asia"
    if 7 <= hour < 12:
        return "london"
    if 12 <= hour < 21:
        return "ny"
    return "off_hours"


def detect_liquidity_sweep(df: pd.DataFrame, lookback: int = 20) -> dict[str, Any] | None:
    frame = _prepare_frame(df)
    if lookback <= 0 or len(frame) < lookback + 2:
        return None
    prior = frame.iloc[-lookback - 1 : -1]
    last = frame.iloc[-1]
    prior_high = float(prior["high"].max())
    prior_low = float(prior["low"].min())

    sweep_high = float(last["high"]) > prior_high and float(last["close"]) < prior_high
    sweep_low = float(last["low"]) < prior_low and float(last["close"]) > prior_low
    if not sweep_high and not sweep_low:
        return None

    if sweep_high and sweep_low:
        high_penetration = float(last["high"]) - prior_high
        low_penetration = prior_low - float(last["low"])
        sweep_high = high_penetration >= low_penetration
        sweep_low = not sweep_high

    if sweep_high:
        return {
            "type": "sweep_high",
            "direction": "bearish",
            "level": prior_high,
            "extreme": float(last["high"]),
            "close": float(last["close"]),
        }
    return {
        "type": "sweep_low",
        "direction": "bullish",
        "level": prior_low,
        "extreme": float(last["low"]),
        "close": float(last["close"]),
    }


def market_structure(df: pd.DataFrame, lookback: int = 5) -> str | None:
    frame = _prepare_frame(df)
    if lookback <= 0 or len(frame) < lookback * 2 + 1:
        return None

    highs = frame["high"].to_numpy(dtype=float)
    lows = frame["low"].to_numpy(dtype=float)
    swing_highs: list[float] = []
    swing_lows: list[float] = []

    for index in range(lookback, len(frame) - lookback):
        high_window = highs[index - lookback : index + lookback + 1]
        low_window = lows[index - lookback : index + lookback + 1]
        if highs[index] >= float(high_window.max()) - 1e-12:
            swing_highs.append(highs[index])
        if lows[index] <= float(low_window.min()) + 1e-12:
            swing_lows.append(lows[index])

    if len(swing_highs) >= 2 and len(swing_lows) >= 2:
        last_high, previous_high = swing_highs[-1], swing_highs[-2]
        last_low, previous_low = swing_lows[-1], swing_lows[-2]
        if last_high > previous_high and last_low > previous_low:
            return "bullish_HH_HL"
        if last_high < previous_high and last_low < previous_low:
            return "bearish_LH_LL"
        if last_high > previous_high and last_low < previous_low:
            return "expanding"
        if last_high < previous_high and last_low > previous_low:
            return "contracting"
        return "range"

    recent_high = float(highs[-lookback:].max())
    prior_high = float(highs[-2 * lookback : -lookback].max())
    recent_low = float(lows[-lookback:].min())
    prior_low = float(lows[-2 * lookback : -lookback].min())

    if recent_high > prior_high and recent_low > prior_low:
        return "bullish_HH_HL"
    if recent_high < prior_high and recent_low < prior_low:
        return "bearish_LH_LL"
    if recent_high > prior_high and recent_low < prior_low:
        return "expanding"
    if recent_high < prior_high and recent_low > prior_low:
        return "contracting"
    return "range"


def detect_bos_choch(df: pd.DataFrame, lookback: int = 5) -> str | None:
    frame = _prepare_frame(df)
    if lookback <= 0 or len(frame) < lookback + 2:
        return None

    prior_high = float(frame["high"].iloc[-lookback - 1 : -1].max())
    prior_low = float(frame["low"].iloc[-lookback - 1 : -1].min())
    previous_close = float(frame["close"].iloc[-2])
    last_close = float(frame["close"].iloc[-1])
    structure = market_structure(frame, lookback)

    if last_close > prior_high:
        if previous_close <= prior_high and structure and structure.startswith("bearish"):
            return "bullish_CHOCH"
        return "bullish_BOS"
    if last_close < prior_low:
        if previous_close >= prior_low and structure and structure.startswith("bullish"):
            return "bearish_CHOCH"
        return "bearish_BOS"
    return None


def detect_fvg(df: pd.DataFrame) -> dict[str, Any] | None:
    frame = _prepare_frame(df)
    if len(frame) < 3:
        return None
    first = frame.iloc[-3]
    last = frame.iloc[-1]

    if float(last["low"]) > float(first["high"]):
        lower = float(first["high"])
        upper = float(last["low"])
        return {
            "type": "bullish_FVG",
            "direction": "bullish",
            "lower": lower,
            "upper": upper,
            "mid": (lower + upper) / 2.0,
        }
    if float(last["high"]) < float(first["low"]):
        lower = float(last["high"])
        upper = float(first["low"])
        return {
            "type": "bearish_FVG",
            "direction": "bearish",
            "lower": lower,
            "upper": upper,
            "mid": (lower + upper) / 2.0,
        }
    return None


def detect_order_block(df: pd.DataFrame, lookback: int = 20) -> dict[str, Any] | None:
    frame = _prepare_frame(df)
    if len(frame) < 5:
        return None

    window = frame.iloc[-min(lookback, len(frame)) :]
    atr_value = atr(window, min(14, max(2, len(window) - 1)))
    if atr_value is None or atr_value <= 0:
        fallback = float((window["high"] - window["low"]).mean())
        if fallback <= 0:
            return None
        atr_value = fallback

    body = (frame["close"] - frame["open"]).abs()
    bar_range = (frame["high"] - frame["low"]).replace(0.0, np.nan)
    body_share = (body / bar_range).fillna(0.0)
    displacement_mask = (body >= atr_value * 0.8) & (body_share >= 0.6)
    displacement_positions = np.flatnonzero(displacement_mask.to_numpy())
    if len(displacement_positions) == 0:
        return None

    displacement_position = int(displacement_positions[-1])
    displacement = frame.iloc[displacement_position]

    if float(displacement["close"]) > float(displacement["open"]):
        for position in range(displacement_position - 1, -1, -1):
            candle = frame.iloc[position]
            if float(candle["close"]) < float(candle["open"]):
                lower = float(candle["low"])
                upper = float(candle["high"])
                return {
                    "type": "bullish_OB",
                    "direction": "bullish",
                    "lower": lower,
                    "upper": upper,
                    "mid": (lower + upper) / 2.0,
                }
    else:
        for position in range(displacement_position - 1, -1, -1):
            candle = frame.iloc[position]
            if float(candle["close"]) > float(candle["open"]):
                lower = float(candle["low"])
                upper = float(candle["high"])
                return {
                    "type": "bearish_OB",
                    "direction": "bearish",
                    "lower": lower,
                    "upper": upper,
                    "mid": (lower + upper) / 2.0,
                }
    return None


def premium_discount(df: pd.DataFrame, lookback: int = 50) -> str | None:
    frame = _prepare_frame(df)
    if lookback <= 0 or len(frame) < min(lookback, 20):
        return None
    window = frame.iloc[-min(lookback, len(frame)) :]
    swing_high = float(window["high"].max())
    swing_low = float(window["low"].min())
    if swing_high <= swing_low:
        return "equilibrium"

    midpoint = (swing_high + swing_low) / 2.0
    buffer = 0.01 * (swing_high - swing_low)
    close = float(frame["close"].iloc[-1])
    if close > midpoint + buffer:
        return "premium"
    if close < midpoint - buffer:
        return "discount"
    return "equilibrium"


def power_of_three(df: pd.DataFrame, lookback: int = 60) -> dict[str, Any] | None:
    frame = _prepare_frame(df)
    if len(frame) < 20:
        return None

    window = frame.iloc[-min(lookback, len(frame)) :]
    total = len(window)
    accumulation_end = max(5, int(total * 0.5))
    manipulation_end = max(accumulation_end + 2, int(total * 0.75))
    if manipulation_end >= total:
        manipulation_end = total - 2
    accumulation = window.iloc[:accumulation_end]
    manipulation = window.iloc[accumulation_end:manipulation_end]
    distribution = window.iloc[manipulation_end:]
    if len(accumulation) < 5 or len(manipulation) < 2 or len(distribution) < 1:
        return None

    window_atr = atr(window, min(14, max(2, total - 1)))
    accumulation_atr = atr(
        accumulation,
        min(14, max(2, len(accumulation) - 1)),
    )
    atr_candidates = [
        value for value in (window_atr, accumulation_atr) if value is not None
    ]
    if not atr_candidates:
        return None
    atr_value = max(atr_candidates)
    if atr_value <= 0:
        return None

    box_high = float(accumulation["high"].max())
    box_low = float(accumulation["low"].min())
    box_range = box_high - box_low
    compression = box_range <= atr_value * 3.0

    last_close = float(distribution["close"].iloc[-1])
    manipulation_close = float(manipulation["close"].iloc[-1])
    sweep_high = float(manipulation["high"].max()) > box_high and last_close < box_high
    sweep_low = float(manipulation["low"].min()) < box_low and last_close > box_low
    displacement_atr = abs(last_close - manipulation_close) / atr_value

    direction = "neutral"
    if sweep_high and displacement_atr >= 1.0 and last_close < box_high:
        direction = "bearish"
    elif sweep_low and displacement_atr >= 1.0 and last_close > box_low:
        direction = "bullish"

    if compression and direction != "neutral":
        phase = "distribution"
    elif compression and (sweep_high or sweep_low):
        phase = "manipulation"
    elif compression:
        phase = "accumulation"
    else:
        phase = "none"

    return {
        "phase": phase,
        "direction": direction,
        "compression": compression,
        "sweep_high": sweep_high,
        "sweep_low": sweep_low,
        "displacement_atr": float(displacement_atr),
        "box_high": box_high,
        "box_low": box_low,
    }


def build_feature_snapshot(
    df: pd.DataFrame,
    timeframe: str = "M5",
    *,
    session_ts: Any = None,
) -> AgentFeatures:
    frame = _prepare_frame(df)
    last = frame.iloc[-1]
    sweep = detect_liquidity_sweep(frame)
    structure = market_structure(frame)
    bos_choch = detect_bos_choch(frame)
    fvg = detect_fvg(frame)
    order_block = detect_order_block(frame)
    zone = premium_discount(frame)
    po3 = power_of_three(frame)

    timestamp = session_ts
    if timestamp is None and isinstance(frame.index, pd.DatetimeIndex):
        timestamp = frame.index[-1]

    return AgentFeatures(
        atr=atr(frame),
        atr_pct=atr_pct(frame),
        ema_fast=ema_value(frame["close"], 20),
        ema_slow=ema_value(frame["close"], 50),
        ema_trend=ema_value(frame["close"], 200),
        body_ratio=body_ratio(last),
        upper_wick_ratio=upper_wick_ratio(last),
        lower_wick_ratio=lower_wick_ratio(last),
        relative_volume=relative_volume(frame),
        structure=structure,
        bos_choch=bos_choch,
        fvg=fvg["type"] if fvg else None,
        order_block=order_block["type"] if order_block else None,
        premium_discount=zone,
        liquidity_sweep=sweep["type"] if sweep else None,
        power_of_three=po3["phase"] if po3 else None,
        displacement_atr=po3["displacement_atr"] if po3 else None,
        session=session_of(timestamp),
        extra={
            "timeframe": str(timeframe).upper(),
            "liquidity_sweep": sweep,
            "fvg": fvg,
            "order_block": order_block,
            "power_of_three": po3,
            "structure": structure,
            "bos_choch": bos_choch,
            "trend_strength": trend_strength(frame),
            "bullish_engulfing": is_bullish_engulfing(frame),
            "bearish_engulfing": is_bearish_engulfing(frame),
            "rejection": rejection_signal(frame),
        },
    )


def feature_summary(features: AgentFeatures) -> Mapping[str, Any]:
    """Compact mapping used in proposal reasons and logs."""

    return {
        "atr": features.atr,
        "structure": features.structure,
        "bos_choch": features.bos_choch,
        "fvg": features.fvg,
        "order_block": features.order_block,
        "premium_discount": features.premium_discount,
        "liquidity_sweep": features.liquidity_sweep,
        "power_of_three": features.power_of_three,
        "session": features.session,
    }
