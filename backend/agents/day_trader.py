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
    body_ratio,
    build_feature_snapshot,
    detect_bos_choch,
    detect_fvg,
    detect_head_and_shoulders,
    detect_support_resistance,
    detect_triangle,
    detect_triple_top_bottom,
    ema,
    power_of_three,
)
from backend.domain.agent_models import TradeProposal


def select_pattern_candidate(candidates: list[dict]) -> dict | None:
    """Choose one coherent pattern atomically (type, strength, level, origin)."""

    eligible = [
        candidate
        for candidate in candidates
        if float(candidate.get("strength", 0.0)) >= 0.5
        and candidate.get("level") is not None
    ]
    if not eligible:
        return None
    return max(
        eligible,
        key=lambda candidate: (
            float(candidate["strength"]),
            str(candidate.get("origin", "")),
            str(candidate.get("type", "")),
        ),
    )


class DayTraderAgent(BaseAgent):
    key = "day_trader"
    timeframes = ("M15", "H1", "H4")
    default_min_quality = 50.0
    default_min_confidence = 0.50
    cooldown_sec = 1800.0

    TARGET_RR = 2.5
    min_rr = 2.0

    def analyze(self, context: AgentContext) -> TradeProposal | None:
        trigger = context.frame("M15")
        h1 = context.frame("H1")
        h4 = context.frame("H4")
        if trigger is None or h1 is None or h4 is None:
            return None
        if len(trigger) < 30 or len(h1) < 21 or len(h4) < 50:
            return None

        session = session_from_frame(trigger)
        if session not in {"london", "ny"}:
            return None

        h1_fast = ema(h1["close"], 9)
        h1_slow = ema(h1["close"], 21)
        h4_bias_series = ema(h4["close"], 50)
        if h1_fast is None or h1_slow is None or h4_bias_series is None:
            return None

        if float(h1_fast.iloc[-1]) > float(h1_slow.iloc[-1]):
            h1_direction = "long"
        elif float(h1_fast.iloc[-1]) < float(h1_slow.iloc[-1]):
            h1_direction = "short"
        else:
            return None

        h4_slope = float(h4_bias_series.iloc[-1]) - float(h4_bias_series.iloc[-10])
        if h4_slope > 0:
            h4_direction = "long"
        elif h4_slope < 0:
            h4_direction = "short"
        else:
            return None

        if h1_direction != h4_direction:
            return None
        direction = h1_direction

        po3 = power_of_three(trigger, 60)
        bos = detect_bos_choch(trigger, 5)
        fvg = detect_fvg(trigger)
        triangle = detect_triangle(trigger, lookback=60)
        triple = detect_triple_top_bottom(trigger, lookback=100)
        hands = detect_head_and_shoulders(trigger, lookback=100)
        sr_levels = detect_support_resistance(trigger, lookback=100, min_touches=3)
        signal_direction = "bullish" if direction == "long" else "bearish"

        po3_match = bool(
            po3 is not None
            and po3["direction"] == signal_direction
            and po3["phase"] in {"distribution", "manipulation"}
            and po3["displacement_atr"] >= 1.2
        )
        bos_match = bool(
            bos is not None
            and (
                (direction == "long" and bos.startswith("bullish"))
                or (direction == "short" and bos.startswith("bearish"))
            )
        )
        fvg_match = bool(fvg is not None and fvg["direction"] == signal_direction)

        # Classic chart patterns: breakout/breakdown of triangle, triple top/bottom,
        # head-and-shoulders, or bounce off support/resistance.  These give the
        # day_trader more setups in sideways or trend-exhaustion markets where
        # PO3/BOS/FVG are silent.
        pattern_direction: str | None = None
        pattern_strength = 0.0
        pattern_level: float | None = None
        pattern_type: str | None = None
        pattern_origin: str | None = None
        pattern_candidates: list[dict] = []

        if triangle is not None and triangle["direction"] == signal_direction:
            if float(triangle["strength"]) >= 0.5:
                pattern_candidates.append({
                    "direction": signal_direction,
                    "strength": float(triangle["strength"]),
                    "type": triangle["triangle_type"],
                    "level": float(triangle["upper_level"] if direction == "long" else triangle["lower_level"]),
                    "origin": "triangle",
                })
        if triple is not None and triple["direction"] == signal_direction:
            if float(triple["strength"]) >= 0.5:
                pattern_candidates.append({
                    "direction": signal_direction,
                    "strength": float(triple["strength"]),
                    "type": triple["type"],
                    "level": float(triple["level"]),
                    "origin": "triple",
                })
        if hands is not None and hands["direction"] == signal_direction:
            if float(hands["strength"]) >= 0.5:
                pattern_candidates.append({
                    "direction": signal_direction,
                    "strength": float(hands["strength"]),
                    "type": hands["type"],
                    "level": float(hands["level"]),
                    "origin": "head_and_shoulders",
                })

        # Support/resistance bounce: long near support, short near resistance.
        if sr_levels:
            last_close = float(trigger.iloc[-1]["close"])
            for level in sr_levels:
                if not level.get("near"):
                    continue
                if level["type"] == "support" and signal_direction == "bullish":
                    pattern_candidates.append({
                        "direction": "bullish", "strength": float(level["strength"]),
                        "type": "support_bounce", "level": float(level["level"]),
                        "origin": "support_resistance",
                    })
                elif level["type"] == "resistance" and signal_direction == "bearish":
                    pattern_candidates.append({
                        "direction": "bearish", "strength": float(level["strength"]),
                        "type": "resistance_bounce", "level": float(level["level"]),
                        "origin": "support_resistance",
                    })

        selected_pattern = select_pattern_candidate(pattern_candidates)
        if selected_pattern is not None:
            pattern_direction = str(selected_pattern["direction"])
            pattern_strength = float(selected_pattern["strength"])
            pattern_type = str(selected_pattern["type"])
            pattern_level = float(selected_pattern["level"])
            pattern_origin = str(selected_pattern["origin"])

        pattern_match = pattern_direction is not None

        if not po3_match and not bos_match and not fvg_match and not pattern_match:
            return None

        last = trigger.iloc[-1]
        entry = float(last["close"])
        atr_value = atr(trigger)
        if atr_value is None or atr_value <= 0:
            return None

        if direction == "long":
            anchor = (
                float(po3["box_low"])
                if po3 is not None
                else float(trigger["low"].iloc[-10:].min())
            )
            stop = min(float(last["low"]), anchor) - 0.25 * atr_value
            if stop >= entry:
                return None
            risk = entry - stop
            target = entry + self.TARGET_RR * risk
            prior_high = float(trigger["high"].iloc[-20:].max())
            if prior_high > entry:
                distance = prior_high - entry
                if 2.0 * risk <= distance <= 3.0 * risk:
                    target = prior_high
            # Chart-pattern target: break above triangle resistance / triple-top neckline / etc.
            if pattern_level is not None and pattern_level > entry:
                distance = pattern_level - entry
                if 2.0 * risk <= distance <= 4.0 * risk:
                    target = pattern_level
            if target <= entry:
                return None
        else:
            anchor = (
                float(po3["box_high"])
                if po3 is not None
                else float(trigger["high"].iloc[-10:].max())
            )
            stop = max(float(last["high"]), anchor) + 0.25 * atr_value
            if stop <= entry:
                return None
            risk = stop - entry
            target = entry - self.TARGET_RR * risk
            prior_low = float(trigger["low"].iloc[-20:].min())
            if prior_low < entry:
                distance = entry - prior_low
                if 2.0 * risk <= distance <= 3.0 * risk:
                    target = prior_low
            # Chart-pattern target: break below triangle support / triple-bottom neckline / etc.
            if pattern_level is not None and pattern_level < entry:
                distance = entry - pattern_level
                if 2.0 * risk <= distance <= 4.0 * risk:
                    target = pattern_level
            if target >= entry:
                return None

        rr = abs(target - entry) / abs(entry - stop)
        po3_quality = 1.0 if po3_match else (0.5 if po3 is not None and po3["phase"] == "manipulation" else 0.0)
        bos_quality = 1.0 if bos_match else 0.0
        fvg_quality = 1.0 if fvg_match else 0.0
        pattern_quality = float(pattern_strength)
        ema_quality = 1.0
        session_quality = 1.0
        quality = (
            25.0 * po3_quality
            + 15.0 * bos_quality
            + 15.0 * fvg_quality
            + 20.0 * pattern_quality
            + 15.0 * ema_quality
            + 10.0 * session_quality
        )
        confidence = (
            0.30 * po3_quality
            + 0.20 * bos_quality
            + 0.15 * fvg_quality
            + 0.15 * pattern_quality
            + 0.10 * ema_quality
            + 0.10 * session_quality
        )

        try:
            features = build_feature_snapshot(
                trigger,
                "M15",
                session_ts=last_bar_time(trigger),
            )
        except Exception:
            return None
        features.extra["h1_direction"] = h1_direction
        features.extra["h4_direction"] = h4_direction
        features.extra["h1_ema_fast"] = float(h1_fast.iloc[-1])
        features.extra["h1_ema_slow"] = float(h1_slow.iloc[-1])
        features.extra["h4_ema50"] = float(h4_bias_series.iloc[-1])
        features.extra["h4_ema50_slope"] = h4_slope
        features.extra["po3"] = po3
        features.extra["bos"] = bos
        features.extra["trigger_body_ratio"] = body_ratio(last)

        reasons = [
            f"session={session}",
            f"h1_direction={h1_direction}",
            f"h4_direction={h4_direction}",
            f"po3_match={po3_match}",
            f"bos={bos}",
            f"fvg={fvg['type'] if fvg else None}",
            f"pattern={pattern_type}",
            f"pattern_level={pattern_level:.5f}" if pattern_level is not None else "pattern_level=None",
            f"rr={rr:.2f}",
        ]
        return build_proposal(
            agent=self.key,
            symbol=context.symbol,
            timeframe="M15",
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
            strategy_id="day_trader",
            strategy_version="1.0.0",
            context={
                "h1_direction": h1_direction,
                "h4_direction": h4_direction,
                "po3_match": po3_match,
                "bos_match": bos_match,
                "fvg_match": fvg_match,
                "pattern_type": pattern_type,
                "pattern_level": pattern_level,
                "pattern_strength": float(pattern_strength),
                "pattern_origin": pattern_origin,
                "spread_bps": context.spread_bps,
            },
        )
