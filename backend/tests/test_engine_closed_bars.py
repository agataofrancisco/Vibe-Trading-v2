"""Classic strategies decide on closed bars only (injected-clock-causal-access, task 3.8).

The broker is queried up to "now", so the last bar it returns may still be
forming. The engine runs a strategy once per new bar; if that run sees a bar
opened seconds ago, signals of the bar that just closed are lost (a breakout is
the clearest case) and live diverges from the backtest.
"""

from __future__ import annotations

import asyncio
from datetime import datetime, timedelta

import pandas as pd
import pytest

from backend.core.clock import FrozenClock
from backend.domain.models import EngineConfig, WatchlistItem
from backend.services import engine as engine_module
from backend.services.engine import V2Engine
from backend.services.execution_engine import ExecutionResult
from backend.services.market_data import MarketDataError
from backend.strategies.registry import get_strategy

NOW = datetime(2026, 10, 28, 14, 2)  # naive UTC
M5 = timedelta(minutes=5)


def _config(item: WatchlistItem) -> EngineConfig:
    return EngineConfig(
        enabled=True,
        paper_autotrade=True,
        ctrader_autotrade=False,
        kill_switch=False,
        min_confidence=0.0,
        watchlist=[item],
    )


def _item() -> WatchlistItem:
    return WatchlistItem(
        symbol="XAUUSD", timeframe="M5", strategy="breakout", enabled=True, trading_enabled=False, params={}
    )


def _range_then_breakout_then_forming() -> pd.DataFrame:
    """30 bars in a 99-101 range, a closed bar breaking out to 103, then a bar opened 2 min ago."""
    last_closed_open = NOW - timedelta(minutes=7)  # 13:55, closed at 14:00
    opens = [last_closed_open - M5 * i for i in range(30, 0, -1)]
    rows = [{"open": 100.0, "high": 101.0, "low": 99.0, "close": 100.0} for _ in opens]
    opens.append(last_closed_open)
    rows.append({"open": 100.5, "high": 103.2, "low": 100.4, "close": 103.0})  # breakout bar
    opens.append(NOW - timedelta(minutes=2))  # forming: opened 14:00, closes 14:05
    rows.append({"open": 103.0, "high": 103.1, "low": 102.9, "close": 103.05})
    return pd.DataFrame(rows, index=pd.DatetimeIndex(opens))


@pytest.fixture
def harness(monkeypatch):
    frame = _range_then_breakout_then_forming()
    seen: dict[str, object] = {}
    executions: list[dict] = []
    engine = V2Engine(clock=FrozenClock(NOW))

    real_strategy = get_strategy("breakout")

    class _SpyStrategy:
        def analyze(self, **kwargs):
            seen["df"] = kwargs["df"]
            return real_strategy.analyze(**kwargs)

    def _execute(**kwargs) -> ExecutionResult:
        executions.append(kwargs)
        return ExecutionResult(action_taken=True, intent_id=1, status="executed", summary="ok", retryable=False)

    marks: list[float] = []
    monkeypatch.setattr(engine_module, "get_bars", lambda *a, **k: seen.get("bars", frame))
    monkeypatch.setattr(engine_module, "get_strategy", lambda name: _SpyStrategy())
    monkeypatch.setattr(engine_module, "add_analysis", lambda analysis: analysis)
    monkeypatch.setattr(engine_module, "record_confluence_shadow", lambda *a, **k: None)
    monkeypatch.setattr(engine_module, "execute_paper_signal", _execute)
    monkeypatch.setattr(engine, "_mark_positions", lambda config, item, price: marks.append(price))
    monkeypatch.setattr(engine, "_sync_existing_ctrader_protection", lambda *a, **k: None)
    return engine, frame, seen, executions, marks


def test_strategy_sees_only_closed_bars_and_catches_the_breakout(harness):
    engine, frame, seen, executions, _ = harness
    bar_state: dict[str, int] = {}

    processed, acted = asyncio.run(engine._scan_item(_config(_item()), _item(), bar_state))

    assert (processed, acted) == (True, True)
    assert list(seen["df"].index) == list(frame.index[:-1])  # forming bar never reaches the strategy
    analysis = executions[0]["analysis"]
    assert analysis.signal == "long", analysis.reasons
    # The signal bar is the closed breakout bar; the order is marked at the freshest price.
    assert executions[0]["bar_timestamp"] == frame.index[-2].to_pydatetime()
    assert executions[0]["bar_snapshot"]["close"] == pytest.approx(103.0)
    assert executions[0]["mark_price"] == pytest.approx(103.05)
    assert bar_state["XAUUSD|M5"] == int(frame.index[-2].to_pydatetime().timestamp())


def test_old_behaviour_on_forming_bar_misses_the_breakout(harness):
    """Documents the defect: on the forming bar the breakout bar is inside the range."""
    _, frame, _, _, _ = harness
    analysis = get_strategy("breakout").analyze(df=frame, symbol="XAUUSD", timeframe="M5", params={})
    assert analysis.signal == "no_trade"


def test_same_closed_bar_is_not_reprocessed_but_positions_are_marked_live(harness):
    engine, _, _, executions, marks = harness
    bar_state: dict[str, int] = {}
    asyncio.run(engine._scan_item(_config(_item()), _item(), bar_state))
    item = _item()
    item.venue = "ctrader"
    again = asyncio.run(engine._scan_item(_config(item), item, bar_state))
    assert again == (False, False)
    assert len(executions) == 1
    assert marks == [pytest.approx(103.05)]


def test_only_a_forming_bar_is_retryable_market_data_error(harness):
    engine, frame, seen, executions, _ = harness
    seen["bars"] = frame.iloc[-1:]
    with pytest.raises(MarketDataError, match="No closed bar yet"):
        asyncio.run(engine._scan_item(_config(_item()), _item(), {}))
    assert executions == []
