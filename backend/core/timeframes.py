"""Timeframe durations (single source of truth).

Broker bars (cTrader trendbars, Alpaca bars) are timestamped at the bar
*open*. A bar is only usable once it has closed, at ``open + duration``.
"""

from __future__ import annotations

from datetime import timedelta

TIMEFRAME_MINUTES: dict[str, int] = {
    "M1": 1,
    "M2": 2,
    "M3": 3,
    "M4": 4,
    "M5": 5,
    "M10": 10,
    "M15": 15,
    "M30": 30,
    "H1": 60,
    "H4": 240,
    "H12": 720,
    "D1": 1440,
    "W1": 10080,
    "MN1": 43200,
}


def timeframe_minutes(timeframe: str) -> int | None:
    """Duration in minutes, or ``None`` for an unknown timeframe."""
    return TIMEFRAME_MINUTES.get(str(timeframe or "").strip().upper())


def timeframe_delta(timeframe: str) -> timedelta | None:
    minutes = timeframe_minutes(timeframe)
    return None if minutes is None else timedelta(minutes=minutes)
