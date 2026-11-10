from __future__ import annotations

import pandas as pd

from backend.agents.opportunities import rank_snapshot_opportunity
from backend.agents.snapshot import MarketSnapshot
from backend.domain.models import EngineConfig, WatchlistItem


def _frame() -> pd.DataFrame:
    close = [100 + index * 0.1 for index in range(80)]
    return pd.DataFrame(
        {
            "open": [value - 0.03 for value in close],
            "high": [value + 0.08 for value in close],
            "low": [value - 0.08 for value in close],
            "close": close,
            "volume": [100 + index for index in range(80)],
        },
        index=pd.date_range("2026-01-05", periods=80, freq="5min"),
    )


def test_rank_snapshot_rewards_aligned_liquid_data() -> None:
    item = WatchlistItem(
        symbol="EURUSD",
        timeframe="M5",
        strategy="multi_agent",
        params={"spread_bps": 1.0},
    )
    snapshot = MarketSnapshot(symbol="EURUSD", frames={"M5": _frame(), "M15": _frame()})

    ranked = rank_snapshot_opportunity(item, snapshot, EngineConfig(max_spread_bps=8.0))

    assert ranked.eligible is True
    assert ranked.regime == "bullish"
    assert ranked.score > 70.0


def test_rank_snapshot_rejects_missing_or_wide_spread() -> None:
    snapshot = MarketSnapshot(symbol="EURUSD", frames={"M5": _frame()})
    missing = rank_snapshot_opportunity(
        WatchlistItem(symbol="EURUSD", timeframe="M5", strategy="multi_agent"),
        snapshot,
        EngineConfig(max_spread_bps=8.0),
    )
    wide = rank_snapshot_opportunity(
        WatchlistItem(
            symbol="EURUSD",
            timeframe="M5",
            strategy="multi_agent",
            params={"spread_bps": 8.1},
        ),
        snapshot,
        EngineConfig(max_spread_bps=8.0),
    )

    assert missing.eligible is False
    assert missing.reasons == ("spread_unavailable",)
    assert wide.eligible is False
    assert wide.reasons == ("spread_too_wide",)
