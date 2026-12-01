"""Causal, confirmed chart-pattern setups used by isolated day-trader arms.

Every detector here builds the pattern from bars *before* the decision bar and
uses the decision bar only as the confirmation trigger.  Nothing reads bars
after the decision bar.  Geometry is returned so setup scoring can grade the
structure itself instead of relying on unrelated confluence (PO3/BOS/FVG).
"""

from __future__ import annotations

from typing import Any

import pandas as pd

from backend.agents.features import (
    _clamp,
    _prepare_frame,
    _swing_points,
    atr,
    detect_triangle,
)


def detect_confirmed_triangle(
    df: pd.DataFrame, *, lookback: int = 60, convergence_pct: float = 0.3
) -> dict[str, Any] | None:
    """Return a triangle only on its first close-confirmed breakout bar.

    The triangle is built without the current bar, so the breakout candle
    cannot move the trend lines it is supposed to cross.  The previous close
    must be inside the triangle and the current close outside it.
    """
    frame = _prepare_frame(df)
    if len(frame) < lookback + 1:
        return None

    history = frame.iloc[:-1]
    triangle = detect_triangle(history, lookback=lookback, convergence_pct=convergence_pct)
    if triangle is None:
        return None

    previous_close = float(frame["close"].iloc[-2])
    current = frame.iloc[-1]
    current_close = float(current["close"])
    upper_level = float(triangle["upper_level"])
    lower_level = float(triangle["lower_level"])
    if previous_close <= upper_level < current_close:
        direction = "bullish"
        breakout_level = upper_level
        invalidation_level = lower_level
    elif previous_close >= lower_level > current_close:
        direction = "bearish"
        breakout_level = lower_level
        invalidation_level = upper_level
    else:
        return None

    window = history.iloc[-lookback:]
    swing_highs, swing_lows = _swing_points(window, lookback=5)
    width_start = float(swing_highs[0][1]) - float(swing_lows[0][1])
    width_end = upper_level - lower_level
    compression = (
        _clamp(1.0 - width_end / width_start, 0.0, 1.0) if width_start > 0 else 0.0
    )
    atr_value = atr(history) or 0.0
    candle_range = float(current["high"]) - float(current["low"])
    body = abs(current_close - float(current["open"]))
    return {
        **triangle,
        "direction": direction,
        "breakout_level": breakout_level,
        "invalidation_level": invalidation_level,
        "confirmed": True,
        "current_price": current_close,
        "upper_touches": len(swing_highs),
        "lower_touches": len(swing_lows),
        "width_start": width_start,
        "width_end": width_end,
        "compression": compression,
        "breakout_atr": abs(current_close - breakout_level) / atr_value if atr_value > 0 else 0.0,
        "breakout_body_ratio": body / candle_range if candle_range > 0 else 0.0,
    }


def detect_hammer(
    df: pd.DataFrame, *, trend_lookback: int = 5
) -> dict[str, Any] | None:
    """Detect a bullish hammer *shape* on the last bar after a short decline."""
    frame = _prepare_frame(df)
    if trend_lookback < 2 or len(frame) < trend_lookback + 1:
        return None

    candle = frame.iloc[-1]
    open_price = float(candle["open"])
    high = float(candle["high"])
    low = float(candle["low"])
    close = float(candle["close"])
    candle_range = high - low
    if candle_range <= 0:
        return None

    body = abs(close - open_price)
    effective_body = max(body, candle_range * 0.02)
    lower_wick = min(open_price, close) - low
    upper_wick = high - max(open_price, close)
    prior_closes = frame["close"].iloc[-trend_lookback - 1 : -1]
    declining = float(prior_closes.iloc[-1]) < float(prior_closes.iloc[0])
    closes_near_high = (high - close) / candle_range <= 0.35
    if not (
        declining
        and lower_wick >= 2.0 * effective_body
        and upper_wick <= effective_body
        and body / candle_range <= 0.35
        and closes_near_high
    ):
        return None

    return {
        "type": "hammer",
        "direction": "bullish",
        "level": high,
        "invalidation_level": low,
        "strength": _clamp(lower_wick / candle_range, 0.0, 1.0),
        "wick_ratio": _clamp(lower_wick / candle_range, 0.0, 1.0),
        "confirmed": True,
        "current_price": close,
    }


def detect_confirmed_hammer(
    df: pd.DataFrame,
    *,
    sweep_lookback: int = 20,
    structure_lookback: int = 100,
    support_atr: float = 0.5,
) -> dict[str, Any] | None:
    """Structural bullish hammer: liquidity sweep, reclaim, then confirmation.

    * The hammer is the previous bar (``-2``); the decision bar (``-1``) is the
      confirmation and must close above the hammer high.
    * The hammer low must sweep the lowest low of the ``sweep_lookback`` bars
      before it and the hammer must close back above that low (reclaim).
    * Support proximity and room to the next resistance are measured from
      bars before the hammer only; they are graded, not required.
    """
    frame = _prepare_frame(df)
    if len(frame) < max(sweep_lookback, 15) + 3:
        return None

    hammer = detect_hammer(frame.iloc[:-1])
    if hammer is None:
        return None

    before = frame.iloc[:-2]
    prior = before.iloc[-sweep_lookback:]
    prior_low = float(prior["low"].min())
    hammer_bar = frame.iloc[-2]
    hammer_low = float(hammer_bar["low"])
    hammer_high = float(hammer_bar["high"])
    hammer_close = float(hammer_bar["close"])
    if not (hammer_low < prior_low < hammer_close):
        return None

    confirm = frame.iloc[-1]
    confirm_close = float(confirm["close"])
    if confirm_close <= hammer_high:
        return None

    atr_value = atr(before) or 0.0
    if atr_value <= 0:
        return None

    structure = before.iloc[-structure_lookback:]
    _, swing_lows = _swing_points(structure, lookback=3)
    support_distances = [abs(hammer_low - price) / atr_value for _, price in swing_lows]
    support_distance_atr = min(support_distances) if support_distances else None
    resistance = float(structure["high"].max())
    confirm_range = float(confirm["high"]) - float(confirm["low"])
    return {
        "type": "hammer",
        "direction": "bullish",
        "level": resistance,
        "invalidation_level": hammer_low,
        "strength": float(hammer["strength"]),
        "wick_ratio": float(hammer["wick_ratio"]),
        "confirmed": True,
        "current_price": confirm_close,
        "hammer_high": hammer_high,
        "swept_low": prior_low,
        "sweep_depth_atr": (prior_low - hammer_low) / atr_value,
        "confirm_atr": (confirm_close - hammer_high) / atr_value,
        "confirm_body_ratio": (
            abs(confirm_close - float(confirm["open"])) / confirm_range if confirm_range > 0 else 0.0
        ),
        "support_distance_atr": support_distance_atr,
        "near_support": support_distance_atr is not None and support_distance_atr <= support_atr,
        "room_atr": max(0.0, (resistance - confirm_close) / atr_value),
    }


__all__ = ["detect_confirmed_triangle", "detect_hammer", "detect_confirmed_hammer"]
