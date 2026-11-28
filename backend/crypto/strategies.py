"""Deterministic research-only strategy; never submits an order."""
from __future__ import annotations

from decimal import Decimal


def momentum_snapshot(bars: list[dict], now_ms: int) -> dict:
    # 20 closed 1h bars; a state is not an order or a validated probability.
    known = [bar for bar in bars if bar["available_ms"] <= now_ms]
    if len(known) < 20:
        return {"signal": "observe", "reason": "insufficient_warmup", "price": None}
    window = known[-20:]
    last = window[-1]
    if now_ms - last["available_ms"] >= 3_600_000 + 120_000:
        return {"signal": "observe", "reason": "stale_candle", "price": str(last["close"])}
    prices = [bar["close"] for bar in window]
    mean = sum(prices, Decimal(0)) / Decimal(20)
    momentum = prices[-1] / prices[0] - 1
    signal = "long_candidate" if prices[-1] > mean and momentum > 0 else "flat"
    return {
        "signal": signal,
        "reason": "momentum_v0_research_only",
        "price": str(prices[-1]),
        "momentum_pct": str(momentum * 100),
        "available_ms": last["available_ms"],
    }
