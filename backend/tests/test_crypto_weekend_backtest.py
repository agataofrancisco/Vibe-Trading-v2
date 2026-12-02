from datetime import UTC, datetime
from decimal import Decimal

import backend.crypto.weekend_backtest as weekend
from backend.crypto.risk import SymbolRules
from backend.crypto.weekend_backtest import _intrabar_exit, _simulate_weekend, weekend_eth_decision


def _friday_bars():
    start = int(datetime(2026, 11, 24, 10, tzinfo=UTC).timestamp() * 1000)
    return [
        {"open_ms": start + index * 3_600_000, "available_ms": start + (index + 1) * 3_600_000 - 1,
         "open": Decimal("100"), "high": Decimal("101"), "low": Decimal("99"),
         "close": Decimal("100"), "volume": Decimal("1")}
        for index in range(80)
    ]


def test_intrabar_exit_prioritizes_stop_when_both_levels_touch():
    bar = {"open": Decimal("100"), "high": Decimal("110"), "low": Decimal("90")}
    position = {"stop_price": Decimal("95"), "take_profit_price": Decimal("107.5")}

    assert _intrabar_exit(bar, position) == (Decimal("95"), "stop_loss")


def test_intrabar_exit_accounts_for_gap_below_stop():
    bar = {"open": Decimal("90"), "high": Decimal("92"), "low": Decimal("89")}
    position = {"stop_price": Decimal("95"), "take_profit_price": Decimal("107.5")}

    assert _intrabar_exit(bar, position) == (Decimal("90"), "stop_loss_gap")


def test_weekend_entry_is_blocked_by_crisis_filter(monkeypatch):
    bars = _friday_bars()
    monkeypatch.setattr(weekend, "_ema", lambda *_: Decimal("100"))
    monkeypatch.setattr(weekend, "_rsi", lambda *_: Decimal("50"))

    decision = weekend_eth_decision(bars, crisis_score=0.66)

    assert decision["action"] == "hold_flat"
    assert decision["reason"] == "market_crisis_filter"


def test_weekend_entry_is_only_allowed_inside_friday_window(monkeypatch):
    bars = _friday_bars()
    monkeypatch.setattr(weekend, "_ema", lambda *_: Decimal("100"))
    monkeypatch.setattr(weekend, "_rsi", lambda *_: Decimal("50"))
    bars[-1]["open_ms"] += 7 * 3_600_000

    decision = weekend_eth_decision(bars)

    assert decision["action"] == "hold_flat"
    assert decision["reason"] == "outside_weekly_entry_window"


def test_weekend_entry_passes_on_eligible_friday_close(monkeypatch):
    bars = _friday_bars()
    monkeypatch.setattr(weekend, "_ema", lambda *_: Decimal("100"))
    monkeypatch.setattr(weekend, "_rsi", lambda *_: Decimal("50"))

    decision = weekend_eth_decision(bars)

    assert decision["action"] == "enter_long"
    assert decision["stop_loss_pct"] == "0.045"
    assert decision["take_profit_pct"] == "0.075"


def test_portfolio_drawdown_closes_position_and_locks_new_entries(monkeypatch):
    entry_decision_bars = {0, 168, 336, 504, 672, 840}
    stop_bars = {index + 2 for index in entry_decision_bars}
    bars = []
    for index in range(1000):
        low = Decimal("95") if index in stop_bars else Decimal("99")
        bars.append({
            "open_ms": index * 3_600_000, "available_ms": (index + 1) * 3_600_000 - 1,
            "open": Decimal("100"), "high": Decimal("101"), "low": low,
            "close": max(low, Decimal("100")), "volume": Decimal("1"),
        })

    def decision(history, **_kwargs):
        index = int(history[-1]["open_ms"] // 3_600_000)
        if index in entry_decision_bars:
            return {"action": "enter_long", "setup_id": f"test-entry-{index}",
                    "week": (1970, index // 168 + 1)}
        return {"action": "hold_flat"}

    monkeypatch.setattr(weekend, "weekend_eth_decision", decision)

    result = _simulate_weekend(
        bars, segment_start=0, segment_end=len(bars), symbol="ETHUSDT",
        starting_equity=Decimal("10000"),
        rules=SymbolRules(Decimal(0), Decimal("0.00000001"), Decimal(0)),
        fee_bps_per_side=Decimal("10"), slippage_bps_per_side=Decimal("5"),
        max_drawdown_pct=Decimal("0.20"),
    )

    assert result["closed_trades"] == 5
    assert result["exit_reasons"] == {"stop_loss": 5}
    assert result["open_position"] is False
    assert result["drawdown_guard_tripped"] is True
