"""Deterministic research-only strategy; never submits an order."""
from __future__ import annotations

from decimal import Decimal

PLAYBOOK_ID = "spot_momentum_v1"
WARMUP_BARS = 20
STOP_LOSS_PCT = Decimal("0.05")
MAX_HOLD_BARS = 24


def spot_momentum_decision(
    bars: list[dict], *, symbol: str, position: dict | None = None,
) -> dict:
    """Pure, causal long/flat playbook shared by paper and research replay.

    Entries and exits are decided from a closed candle and must be filled only
    on the next executable observation. Stop and expiry are close-confirmed.
    """
    if not bars:
        return {"action": "observe", "reason": "no_closed_bars"}
    last = bars[-1]
    snapshot = momentum_snapshot(bars, last["available_ms"])
    setup_id = f"{PLAYBOOK_ID}:{symbol.upper()}:{last['available_ms']}"
    if position is None:
        if snapshot["signal"] == "long_candidate":
            if len(bars) > 1:
                previous = momentum_snapshot(bars[:-1], bars[-2]["available_ms"])
                if previous["signal"] == "long_candidate":
                    return {"action": "hold_flat", "reason": "duplicate_setup", "decision_ms": last["available_ms"]}
            return {"action": "enter_long", "reason": "momentum_confirmed", "setup_id": setup_id,
                    "decision_ms": last["available_ms"], "stop_loss_pct": str(STOP_LOSS_PCT)}
        return {"action": "hold_flat", "reason": snapshot["reason"], "decision_ms": last["available_ms"]}

    if last["close"] <= position["stop_price"]:
        reason = "stop_loss_close"
    elif int(position.get("bars_held", 0)) >= MAX_HOLD_BARS:
        reason = "time_expiry"
    elif snapshot["signal"] != "long_candidate":
        reason = "momentum_flat"
    else:
        return {"action": "hold_long", "reason": "momentum_continues", "setup_id": position["setup_id"],
                "decision_ms": last["available_ms"]}
    return {"action": "exit_long", "reason": reason, "setup_id": position["setup_id"],
            "decision_ms": last["available_ms"]}


def momentum_snapshot(bars: list[dict], now_ms: int) -> dict:
    # 20 closed 1h bars; a state is not an order or a validated probability.
    known = []
    for bar in reversed(bars):
        if bar["available_ms"] <= now_ms:
            known.append(bar)
            if len(known) == WARMUP_BARS:
                break
    known.reverse()
    if len(known) < WARMUP_BARS:
        return {"signal": "observe", "reason": "insufficient_warmup", "price": None}
    window = known[-WARMUP_BARS:]
    last = window[-1]
    if now_ms - last["available_ms"] >= 3_600_000 + 120_000:
        return {"signal": "observe", "reason": "stale_candle", "price": str(last["close"])}
    prices = [bar["close"] for bar in window]
    mean = sum(prices, Decimal(0)) / Decimal(WARMUP_BARS)
    momentum = prices[-1] / prices[0] - 1
    signal = "long_candidate" if prices[-1] > mean and momentum > 0 else "flat"
    return {
        "signal": signal,
        "reason": "momentum_v1_research_only",
        "price": str(prices[-1]),
        "momentum_pct": str(momentum * 100),
        "available_ms": last["available_ms"],
    }
