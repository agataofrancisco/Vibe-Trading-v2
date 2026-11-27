from __future__ import annotations

from backend.agents.base import (
    AgentContext,
    BaseAgent,
    build_proposal,
    last_bar_time,
    session_from_frame,
)
from backend.agents.features import (
    atr,
    build_feature_snapshot,
    detect_fvg,
    detect_order_block,
    ema_value,
    market_structure,
    power_of_three,
    relative_volume,
)
from backend.domain.agent_models import TradeProposal


class SwingAgent(BaseAgent):
    key = "swing"
    timeframes = ("H4", "D1", "W1")
    default_min_quality = 55.0
    default_min_confidence = 0.50
    cooldown_sec = 86_400.0

    TARGET_RR = 4.0
    min_rr = 3.0

    def analyze(self, context: AgentContext) -> TradeProposal | None:
        h4 = context.frame("H4")
        d1 = context.frame("D1")
        w1 = context.frame("W1")
        if h4 is None or d1 is None or w1 is None:
            return None
        if len(h4) < 20 or len(d1) < 200 or len(w1) < 10:
            return None

        d1_fast = ema_value(d1["close"], 50)
        d1_slow = ema_value(d1["close"], 200)
        if d1_fast is None or d1_slow is None or d1_fast == d1_slow:
            return None

        w1_structure = market_structure(w1, 5)
        if w1_structure is None:
            return None

        if d1_fast > d1_slow:
            direction = "long"
            if w1_structure.startswith("bearish"):
                return None
        else:
            direction = "short"
            if w1_structure.startswith("bullish"):
                return None

        atr_d1 = atr(d1)
        atr_h4 = atr(h4)
        if atr_d1 is None or atr_h4 is None or atr_d1 <= 0 or atr_h4 <= 0:
            return None

        d1_close = float(d1["close"].iloc[-1])
        distance_atr = abs(d1_close - d1_fast) / atr_d1
        if distance_atr > 2.5:
            return None
        near_ema = distance_atr <= 0.75

        fvg = detect_fvg(h4)
        order_block = detect_order_block(h4)
        po3 = power_of_three(d1)
        signal_direction = "bullish" if direction == "long" else "bearish"

        fvg_match = bool(fvg is not None and fvg["direction"] == signal_direction)
        ob_match = bool(
            order_block is not None and order_block["direction"] == signal_direction
        )
        po3_match = bool(
            po3 is not None
            and po3["direction"] == signal_direction
            and po3["phase"] in {"distribution", "manipulation"}
        )
        pullback_match = near_ema or fvg_match or ob_match or po3_match
        if not pullback_match:
            return None

        entry = float(h4["close"].iloc[-1])
        if direction == "long":
            stop = float(h4["low"].iloc[-10:].min()) - 0.25 * atr_h4
            if stop >= entry:
                return None
            risk = entry - stop
            target = entry + self.TARGET_RR * risk
            weekly_high = float(w1["high"].iloc[-20:].max())
            if weekly_high > entry:
                distance = weekly_high - entry
                if 3.0 * risk <= distance <= 5.0 * risk:
                    target = weekly_high
            if target <= entry:
                return None
        else:
            stop = float(h4["high"].iloc[-10:].max()) + 0.25 * atr_h4
            if stop <= entry:
                return None
            risk = stop - entry
            target = entry - self.TARGET_RR * risk
            weekly_low = float(w1["low"].iloc[-20:].min())
            if weekly_low < entry:
                distance = entry - weekly_low
                if 3.0 * risk <= distance <= 5.0 * risk:
                    target = weekly_low
            if target >= entry:
                return None

        rr = abs(target - entry) / abs(entry - stop)
        h4_structure = market_structure(h4, 5)
        if h4_structure is None:
            structure_quality = 0.0
        elif (
            (direction == "long" and h4_structure.startswith("bullish"))
            or (direction == "short" and h4_structure.startswith("bearish"))
        ):
            structure_quality = 1.0
        elif h4_structure == "range":
            structure_quality = 0.5
        else:
            structure_quality = 0.0

        trend_quality = 1.0
        pullback_quality = 1.0 if pullback_match else 0.0
        po3_quality = 1.0 if po3_match else 0.0
        volume_ratio = relative_volume(h4, 20) or 0.0
        volume_quality = min(1.0, volume_ratio / 2.0)
        quality = (
            30.0 * trend_quality
            + 25.0 * structure_quality
            + 20.0 * pullback_quality
            + 15.0 * po3_quality
            + 10.0 * volume_quality
        )
        confidence = (
            0.35 * trend_quality
            + 0.25 * structure_quality
            + 0.20 * pullback_quality
            + 0.20 * po3_quality
        )

        try:
            features = build_feature_snapshot(
                h4,
                "H4",
                session_ts=last_bar_time(h4),
            )
        except Exception:
            return None
        features.extra["d1_ema_fast"] = d1_fast
        features.extra["d1_ema_slow"] = d1_slow
        features.extra["w1_structure"] = w1_structure
        features.extra["h4_structure"] = h4_structure
        features.extra["distance_atr"] = distance_atr
        features.extra["po3"] = po3
        features.extra["fvg_match"] = fvg_match
        features.extra["ob_match"] = ob_match

        reasons = [
            f"d1_ema_fast={d1_fast:.5f}",
            f"d1_ema_slow={d1_slow:.5f}",
            f"w1_structure={w1_structure}",
            f"h4_structure={h4_structure}",
            f"distance_atr={distance_atr:.2f}",
            f"near_ema={near_ema}",
            f"rr={rr:.2f}",
        ]
        return build_proposal(
            agent=self.key,
            symbol=context.symbol,
            timeframe="H4",
            direction=direction,
            entry=entry,
            stop_loss=stop,
            take_profit=target,
            confidence=confidence,
            quality_score=quality,
            features=features,
            reasons=reasons,
            session=session_from_frame(h4),
            bar_timestamp=last_bar_time(h4),
            strategy_id="swing",
            strategy_version="1.0.0",
            context={
                "w1_structure": w1_structure,
                "h4_structure": h4_structure,
                "distance_atr": distance_atr,
                "near_ema": near_ema,
                "po3_match": po3_match,
                "spread_bps": context.spread_bps,
            },
        )
