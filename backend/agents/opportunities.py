from __future__ import annotations

import asyncio
from dataclasses import dataclass
from typing import Iterable

from backend.agents.features import FeatureError, build_feature_snapshot
from backend.agents.snapshot import MarketSnapshot, build_market_snapshot_async
from backend.domain.models import EngineConfig, WatchlistItem


@dataclass(frozen=True)
class OpportunityRank:
    """Price-free, deterministic pre-ranking for a multi-agent watchlist.

    This is not an entry signal and never places an order.  It makes scan
    priority observable: liquid instruments with healthy data and a coherent
    multi-timeframe regime are evaluated before weak or expensive candidates.
    """

    symbol: str
    score: float
    eligible: bool
    regime: str | None
    available_timeframes: tuple[str, ...]
    reasons: tuple[str, ...]
    spread_bps: float | None

    def as_dict(self) -> dict[str, object]:
        return {
            "symbol": self.symbol,
            "score": self.score,
            "eligible": self.eligible,
            "regime": self.regime,
            "available_timeframes": list(self.available_timeframes),
            "reasons": list(self.reasons),
            "spread_bps": self.spread_bps,
        }


def rank_snapshot_opportunity(
    item: WatchlistItem,
    snapshot: MarketSnapshot,
    config: EngineConfig,
) -> OpportunityRank:
    symbol = item.symbol.upper()
    spread_raw = item.params.get("spread_bps")
    try:
        spread_bps = float(spread_raw) if spread_raw is not None else None
    except (TypeError, ValueError):
        spread_bps = None
    reasons: list[str] = []
    if not snapshot.frames:
        return OpportunityRank(symbol, 0.0, False, None, (), ("no_market_data",), spread_bps)
    if spread_bps is None:
        return OpportunityRank(
            symbol, 0.0, False, None, snapshot.available_timeframes,
            ("spread_unavailable",), spread_bps,
        )
    if spread_bps > config.max_spread_bps:
        return OpportunityRank(
            symbol, 0.0, False, None, snapshot.available_timeframes,
            ("spread_too_wide",), spread_bps,
        )

    regimes: list[str] = []
    usable = 0
    for timeframe, frame in snapshot.frames.items():
        try:
            features = build_feature_snapshot(frame, timeframe)
        except (FeatureError, ValueError, IndexError):
            continue
        usable += 1
        structure = str(features.structure or "").lower()
        if structure.startswith("bullish"):
            regimes.append("bullish")
        elif structure.startswith("bearish"):
            regimes.append("bearish")

    if usable == 0:
        return OpportunityRank(
            symbol, 0.0, False, None, snapshot.available_timeframes,
            ("features_unavailable",), spread_bps,
        )

    bullish = regimes.count("bullish")
    bearish = regimes.count("bearish")
    direction_count = max(bullish, bearish)
    regime = "bullish" if bullish > bearish else "bearish" if bearish > bullish else "mixed"
    alignment = direction_count / usable
    coverage = usable / max(1, len(snapshot.available_timeframes) + len(snapshot.missing_timeframes))
    spread_quality = max(0.0, 1.0 - spread_bps / max(config.max_spread_bps, 0.0001))
    score = round(100.0 * (0.50 * alignment + 0.30 * spread_quality + 0.20 * coverage), 2)
    if regime == "mixed":
        reasons.append("mixed_timeframe_regime")
    else:
        reasons.append(f"{regime}_alignment={alignment:.2f}")
    reasons.append(f"spread_quality={spread_quality:.2f}")
    reasons.append(f"coverage={coverage:.2f}")
    return OpportunityRank(
        symbol=symbol,
        score=score,
        eligible=True,
        regime=regime,
        available_timeframes=snapshot.available_timeframes,
        reasons=tuple(reasons),
        spread_bps=spread_bps,
    )


async def rank_watchlist_opportunities(
    items: Iterable[WatchlistItem],
    config: EngineConfig,
) -> list[OpportunityRank]:
    candidates = [
        item for item in items
        if item.enabled and item.venue == "ctrader" and item.strategy == "multi_agent"
    ]

    async def rank_one(item: WatchlistItem) -> OpportunityRank:
        snapshot = await build_market_snapshot_async(
            item.symbol,
            venue=item.venue,
            alpaca_asset_class=item.alpaca_asset_class,
        )
        return rank_snapshot_opportunity(item, snapshot, config)

    ranked = await asyncio.gather(*(rank_one(item) for item in candidates))
    return sorted(ranked, key=lambda item: (not item.eligible, -item.score, item.symbol))
