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
    atr_pct,
    build_feature_snapshot,
    detect_fvg,
    detect_liquidity_sweep,
    detect_order_block,
    is_bearish_engulfing,
    is_bullish_engulfing,
    is_doji,
    rejection_signal,
    relative_volume,
)
from backend.domain.agent_models import TradeProposal


class ScalperAgent(BaseAgent):
    key = "scalper"
    timeframes = ("M1", "M5", "M15")
    default_min_quality = 65.0
    default_min_confidence = 0.60
    cooldown_sec = 300.0

    MIN_ATR_PCT = 0.02
    MAX_ATR_PCT = 2.0
    TARGET_RR = 1.5
    min_rr = 1.0

    def analyze(self, context: AgentContext) -> TradeProposal | None:
        trigger = context.frame("M1")
        trigger_timeframe = "M1"
        if trigger is None or len(trigger) < 30:
            trigger = context.frame("M5")
            trigger_timeframe = "M5"
        if trigger is None or len(trigger) < 30:
            return None

        if (
            context.spread_bps is not None
            and context.spread_bps > context.config.max_spread_bps
        ):
            return None

        session = session_from_frame(trigger)
        if session not in {"london", "ny"}:
            return None

        atr_value = atr(trigger)
        atr_percent = atr_pct(trigger)
        if atr_value is None or atr_percent is None or atr_value <= 0:
            return None
        if not (self.MIN_ATR_PCT <= atr_percent <= self.MAX_ATR_PCT):
            return None

        volume_ratio = relative_volume(trigger, 20)
        if volume_ratio is None or volume_ratio < 1.0:
            return None

        last = trigger.iloc[-1]
        prior = trigger.iloc[-21:-1]
        sweep = detect_liquidity_sweep(trigger, 20)
        rejection = rejection_signal(trigger)
        bullish_engulfing = is_bullish_engulfing(trigger)
        bearish_engulfing = is_bearish_engulfing(trigger)
        doji = is_doji(last)
        fvg = detect_fvg(trigger)
        order_block = detect_order_block(trigger)

        prior_low = float(prior["low"].min())
        prior_high = float(prior["high"].max())
        near_low = abs(float(last["close"]) - prior_low) <= 0.25 * atr_value
        near_high = abs(float(last["close"]) - prior_high) <= 0.25 * atr_value
        zone_context = near_low or near_high or fvg is not None or order_block is not None

        bullish_votes: list[str] = []
        bearish_votes: list[str] = []

        if sweep is not None:
            if sweep["type"] == "sweep_low":
                bullish_votes.append("sweep_low")
            else:
                bearish_votes.append("sweep_high")

        rejection_vote = rejection is not None and (sweep is not None or zone_context)
        if rejection_vote and rejection == "bullish_rejection":
            bullish_votes.append("bullish_rejection")
        elif rejection_vote and rejection == "bearish_rejection":
            bearish_votes.append("bearish_rejection")

        engulfing_vote = sweep is not None or zone_context
        if engulfing_vote and bullish_engulfing:
            bullish_votes.append("bullish_engulfing")
        if engulfing_vote and bearish_engulfing:
            bearish_votes.append("bearish_engulfing")

        doji_low_vote = doji and near_low
        doji_high_vote = doji and near_high
        if doji_low_vote:
            bullish_votes.append("doji_at_low")
        if doji_high_vote:
            bearish_votes.append("doji_at_high")

        if not bullish_votes and not bearish_votes:
            return None
        if bullish_votes and bearish_votes:
            return None

        direction = "long" if bullish_votes else "short"
        entry = float(last["close"])

        if direction == "long":
            sweep_extreme = (
                float(sweep["extreme"])
                if sweep is not None and sweep["type"] == "sweep_low"
                else float(last["low"])
            )
            stop = min(float(last["low"]), sweep_extreme) - 0.25 * atr_value
            if stop >= entry:
                return None
            risk = entry - stop
            target = entry + self.TARGET_RR * risk
            if prior_high > entry:
                distance = prior_high - entry
                if risk <= distance <= self.TARGET_RR * risk:
                    target = prior_high
            if target <= entry:
                return None
        else:
            sweep_extreme = (
                float(sweep["extreme"])
                if sweep is not None and sweep["type"] == "sweep_high"
                else float(last["high"])
            )
            stop = max(float(last["high"]), sweep_extreme) + 0.25 * atr_value
            if stop <= entry:
                return None
            risk = stop - entry
            target = entry - self.TARGET_RR * risk
            if prior_low < entry:
                distance = entry - prior_low
                if risk <= distance <= self.TARGET_RR * risk:
                    target = prior_low
            if target >= entry:
                return None

        rr = abs(target - entry) / abs(entry - stop)
        doji_quality = 1.0 if (doji_low_vote or doji_high_vote) else 0.0
        sweep_quality = 1.0 if any(vote.startswith("sweep_") for vote in (bullish_votes + bearish_votes)) else 0.0
        rejection_quality = 1.0 if rejection_vote else 0.0
        volume_quality = min(1.0, volume_ratio / 2.0)
        session_quality = 1.0
        rr_quality = min(1.0, rr / self.TARGET_RR)
        quality = (
            25.0 * doji_quality
            + 20.0 * sweep_quality
            + 20.0 * rejection_quality
            + 15.0 * volume_quality
            + 10.0 * session_quality
            + 10.0 * rr_quality
        )
        confidence = (
            0.35 * sweep_quality
            + 0.30 * rejection_quality
            + 0.15 * doji_quality
            + 0.10 * volume_quality
            + 0.10 * session_quality
        )

        try:
            features = build_feature_snapshot(
                trigger,
                trigger_timeframe,
                session_ts=last_bar_time(trigger),
            )
        except Exception:
            return None

        reasons = [
            f"session={session}",
            f"signals={','.join(bullish_votes or bearish_votes)}",
            f"atr_pct={atr_percent:.3f}",
            f"relative_volume={volume_ratio:.2f}",
            f"rr={rr:.2f}",
        ]
        return build_proposal(
            agent=self.key,
            symbol=context.symbol,
            timeframe=trigger_timeframe,
            direction=direction,
            entry=entry,
            stop_loss=stop,
            take_profit=target,
            confidence=confidence,
            quality_score=quality,
            features=features,
            reasons=reasons,
            session=session,
            bar_timestamp=last_bar_time(trigger),
            strategy_id="scalper_price_action",
            strategy_version="1.0.0",
            context={
                "signals": bullish_votes or bearish_votes,
                "sweep": sweep,
                "rejection": rejection,
                "atr_pct": atr_percent,
                "relative_volume": volume_ratio,
                "spread_bps": context.spread_bps,
            },
        )
