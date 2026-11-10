from __future__ import annotations

from datetime import datetime

import pandas as pd
import pytest

from backend.agents.base import AgentContext
from backend.agents.day_trader import DayTraderAgent
from backend.agents.scalper import ScalperAgent
from backend.agents.snapshot import MarketSnapshot
from backend.agents.swing import SwingAgent
from backend.domain.models import EngineConfig


def _frame(
    rows: list[dict],
    *,
    start: str = "2026-01-05 08:00",
    freq: str = "1min",
) -> pd.DataFrame:
    index = pd.date_range(start, periods=len(rows), freq=freq, tz="UTC")
    return pd.DataFrame(rows, index=index)


def _flat_rows(
    count: int,
    *,
    open_price: float = 100.0,
    high: float = 100.2,
    low: float = 99.8,
    close: float = 100.05,
    volume: float = 10.0,
) -> list[dict]:
    return [
        {
            "open": open_price,
            "high": high,
            "low": low,
            "close": close,
            "volume": volume,
        }
        for _ in range(count)
    ]


def _linear_rows(
    count: int,
    *,
    start: float = 100.0,
    step: float = 0.2,
    wick: float = 0.5,
    volume: float = 10.0,
) -> list[dict]:
    rows = []
    base = start
    for _ in range(count):
        rows.append(
            {
                "open": base,
                "high": base + wick,
                "low": base - wick,
                "close": base + 0.2,
                "volume": volume,
            }
        )
        base += step
    return rows


def _context(
    snapshot: MarketSnapshot,
    *,
    now: datetime | None = None,
    spread_bps: float | None = 1.0,
    **config,
) -> AgentContext:
    return AgentContext(
        symbol=snapshot.symbol,
        snapshot=snapshot,
        config=EngineConfig(multi_agent_enabled=True, **config),
        spread_bps=spread_bps,
        now=now or datetime(2026, 1, 5, 8, 39),
    )


# ── Scalper ────────────────────────────────────────────────────────────────


def _scalper_snapshot(valid: bool = True, *, session: str = "london") -> MarketSnapshot:
    start = "2026-01-05 08:00" if session == "london" else "2026-01-05 02:00"
    if valid:
        rows = _flat_rows(40)
        rows[-1] = {
            "open": 99.9,
            "high": 100.1,
            "low": 99.0,
            "close": 100.05,
            "volume": 30.0,
        }
    else:
        rows = _flat_rows(40, open_price=100.05, close=100.0)
    return MarketSnapshot(
        symbol="XAUUSD",
        frames={"M1": _frame(rows, start=start, freq="1min")},
    )


def test_scalper_emits_sweep_and_rejection_long() -> None:
    snapshot = _scalper_snapshot(valid=True)
    proposal = ScalperAgent().propose(_context(snapshot))

    assert proposal is not None
    assert proposal.agent == "scalper"
    assert proposal.timeframe == "M1"
    assert proposal.direction == "long"
    assert proposal.stop_loss < proposal.entry < proposal.take_profit
    assert proposal.rr >= 1.0
    assert proposal.quality_score >= 65.0
    assert "sweep_low" in proposal.reasons[1]


def test_scalper_no_trade_without_setup() -> None:
    snapshot = _scalper_snapshot(valid=False)
    assert ScalperAgent().propose(_context(snapshot)) is None


def test_scalper_rejects_wide_spread_and_wrong_session() -> None:
    snapshot = _scalper_snapshot(valid=True)
    assert ScalperAgent().propose(_context(snapshot, spread_bps=20.0)) is None

    asia = _scalper_snapshot(valid=True, session="asia")
    assert ScalperAgent().propose(_context(asia)) is None


# ── Day Trader ─────────────────────────────────────────────────────────────


def _day_trader_trigger(valid: bool = True) -> list[dict]:
    rows = _flat_rows(30, high=101.0, low=99.0, close=100.2)
    if not valid:
        return rows + _flat_rows(30, high=101.0, low=99.0, close=100.2)

    for index in range(15):
        if index < 5:
            rows.append(
                {
                    "open": 100.0,
                    "high": 100.5,
                    "low": 98.0,
                    "close": 100.5,
                    "volume": 20.0,
                }
            )
        else:
            rows.append(
                {
                    "open": 100.0,
                    "high": 100.5,
                    "low": 99.5,
                    "close": 100.0,
                    "volume": 10.0,
                }
            )
    for index in range(15):
        price = 100.0 + index * 0.2
        rows.append(
            {
                "open": price,
                "high": price + 0.3,
                "low": price - 0.2,
                "close": price + 0.2,
                "volume": 30.0,
            }
        )
    return rows


def _day_trader_snapshot(
    valid: bool = True,
    *,
    h4_direction: str = "long",
    session: str = "london",
) -> MarketSnapshot:
    start = {
        "london": "2026-01-04 20:45",
        "ny": "2026-01-04 23:45",
        "asia": "2026-01-04 11:00",
    }[session]
    h4_step = 0.2 if h4_direction == "long" else -0.2
    return MarketSnapshot(
        symbol="EURUSD",
        frames={
            "M15": _frame(_day_trader_trigger(valid), start=start, freq="15min"),
            "H1": _frame(_linear_rows(120), start="2026-01-01", freq="1h"),
            "H4": _frame(_linear_rows(120, step=h4_step), start="2025-12-01", freq="4h"),
        },
    )


def test_day_trader_emits_po3_long() -> None:
    snapshot = _day_trader_snapshot(valid=True)
    proposal = DayTraderAgent().propose(_context(snapshot))

    assert proposal is not None
    assert proposal.agent == "day_trader"
    assert proposal.timeframe == "M15"
    assert proposal.direction == "long"
    assert proposal.stop_loss < proposal.entry < proposal.take_profit
    assert proposal.rr >= 2.0
    assert proposal.quality_score >= 60.0


def test_day_trader_no_trade_without_trigger() -> None:
    snapshot = _day_trader_snapshot(valid=False)
    assert DayTraderAgent().propose(_context(snapshot)) is None


def test_day_trader_blocks_h1_h4_conflict() -> None:
    snapshot = _day_trader_snapshot(valid=True, h4_direction="short")
    assert DayTraderAgent().propose(_context(snapshot)) is None


def test_day_trader_blocks_wrong_session() -> None:
    snapshot = _day_trader_snapshot(valid=True, session="asia")
    assert DayTraderAgent().propose(_context(snapshot)) is None


# ── Swing ──────────────────────────────────────────────────────────────────


def _swing_d1_rows(*, extended: bool = False) -> list[dict]:
    rows = _linear_rows(230, step=0.2, wick=1.0)
    if extended:
        rows.append(
            {
                "open": 150.0,
                "high": 201.0,
                "low": 149.0,
                "close": 200.0,
                "volume": 10.0,
            }
        )
        return rows

    base = 145.8
    for _ in range(20):
        rows.append(
            {
                "open": base,
                "high": base + 1.0,
                "low": base - 1.0,
                "close": base - 0.2,
                "volume": 10.0,
            }
        )
        base -= 0.24
    return rows


def _swing_snapshot(
    *,
    extended: bool = False,
    w1_direction: str = "long",
) -> MarketSnapshot:
    w1_step = 0.5 if w1_direction == "long" else -0.5
    return MarketSnapshot(
        symbol="GBPUSD",
        frames={
            "H4": _frame(_linear_rows(120, step=0.2, wick=1.0), start="2025-12-01", freq="4h"),
            "D1": _frame(_swing_d1_rows(extended=extended), start="2025-01-01", freq="1D"),
            "W1": _frame(_linear_rows(60, step=w1_step, wick=1.0), start="2024-01-01", freq="7D"),
        },
    )


def test_swing_emits_pullback_long() -> None:
    snapshot = _swing_snapshot()
    proposal = SwingAgent().propose(_context(snapshot))

    assert proposal is not None
    assert proposal.agent == "swing"
    assert proposal.timeframe == "H4"
    assert proposal.direction == "long"
    assert proposal.stop_loss < proposal.entry < proposal.take_profit
    assert proposal.rr >= 3.0
    assert proposal.quality_score >= 55.0


def test_swing_blocks_extended_price() -> None:
    snapshot = _swing_snapshot(extended=True)
    assert SwingAgent().propose(_context(snapshot)) is None


def test_swing_blocks_opposing_weekly_structure() -> None:
    snapshot = _swing_snapshot(w1_direction="short")
    assert SwingAgent().propose(_context(snapshot)) is None


def test_swing_no_trade_on_flat_d1() -> None:
    flat_d1 = _flat_rows(250, high=101.0, low=99.0, close=100.0)
    snapshot = MarketSnapshot(
        symbol="GBPUSD",
        frames={
            "H4": _frame(_linear_rows(120, step=0.2, wick=1.0), start="2025-12-01", freq="4h"),
            "D1": _frame(flat_d1, start="2025-01-01", freq="1D"),
            "W1": _frame(_linear_rows(60, step=0.5, wick=1.0), start="2024-01-01", freq="7D"),
        },
    )
    assert SwingAgent().propose(_context(snapshot)) is None
