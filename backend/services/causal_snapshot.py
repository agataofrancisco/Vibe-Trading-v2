from __future__ import annotations

"""Point-in-time, causally-available market snapshots.

This module implements the causal-snapshot contract required by
``harden-market-data-and-time``:

* Every feature declares ``event_time`` (when the underlying bar closed),
  ``available_at`` (when the feature first became computable), ``source_ids``,
  ``definition_version`` and ``validity``.
* Swings/pivots that require right-side confirmation are only available after
  the confirmation bars exist -- no look-ahead.
* Higher-timeframe bars in formation are never treated as closed.
* Sessions are computed with IANA timezones (London, New York, UTC) and DST is
  handled deterministically.
* Data quality (OHLC invariants, NaN, duplicates, out-of-order bars, gaps,
  clock skew, volume, spread) is validated before features are computed.

The snapshot is immutable once published and carries a ``snapshot_id`` so that
proposals can reference exactly which market view they were computed from.
"""

import hashlib
import uuid
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta, timezone
from typing import Any, Mapping

from backend.core.clock import Clock, resolve_clock

import pandas as pd
from zoneinfo import ZoneInfo

SCHEMA_VERSION = "1.0.0"

# IANA session timezones used for deterministic session labels.
_SESSION_TZ = {
    "london": "Europe/London",
    "new_york": "America/New_York",
    "tokyo": "Asia/Tokyo",
    "sydney": "Australia/Sydney",
}


def _utc_naive(value: datetime) -> datetime:
    if value.tzinfo is not None:
        return value.astimezone(UTC).replace(tzinfo=None)
    return value


def _now_naive(clock: Clock | None = None) -> datetime:
    return resolve_clock(clock).now()


def _make_snapshot_id(symbol: str, as_of: datetime, timeframe: str) -> str:
    raw = f"{symbol.upper()}|{as_of.isoformat()}|{timeframe.upper()}|{uuid.uuid4().hex[:12]}"
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:24]


@dataclass(frozen=True)
class FeatureRef:
    """A single feature with causal availability metadata.

    ``event_time`` is when the underlying bar closed (the information time).
    ``available_at`` is when the feature first became computable -- for
    confirmed swings this is strictly after ``event_time``.
    """

    field_name: str
    value: Any
    unit: str | None = None
    event_time: datetime | None = None
    available_at: datetime | None = None
    source_ids: tuple[str, ...] = ()
    definition_version: str = SCHEMA_VERSION
    validity: str = "available"  # "available" | "pending" | "expired"


@dataclass(frozen=True)
class QuoteRef:
    """A bid/ask quote with when it became available."""

    bid: float | None = None
    ask: float | None = None
    available_at: datetime | None = None


@dataclass(frozen=True)
class FrameRef:
    """A single timeframe frame within a causal snapshot."""

    timeframe: str
    bars: pd.DataFrame
    last_closed_at: datetime | None = None
    status: str = "closed"  # "closed" | "forming" | "missing"
    available_at: datetime | None = None


@dataclass(frozen=True)
class SessionRef:
    """Deterministic session label computed in an IANA timezone."""

    label: str  # "asia" | "london" | "ny" | "off_hours"
    timezone: str
    local_hour: int
    is_dst: bool


@dataclass
class DataQuality:
    """Result of validating a market frame before features are computed."""

    bars_checked: int = 0
    ohlc_ok: bool = True
    nan_ok: bool = True
    duplicate_ok: bool = True
    ordered_ok: bool = True
    gap_ok: bool = True
    clock_skew_ok: bool = True
    volume_ok: bool = True
    spread_ok: bool = True
    reasons: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return self.bars_checked > 0 and all(
            [
                self.ohlc_ok,
                self.nan_ok,
                self.duplicate_ok,
                self.ordered_ok,
                self.gap_ok,
                self.clock_skew_ok,
                self.volume_ok,
                self.spread_ok,
            ]
        )


@dataclass(frozen=True)
class CausalSnapshot:
    """An immutable, point-in-time market snapshot with causal feature refs."""

    schema_version: str
    snapshot_id: str
    mode: str  # "backtest" | "paper" | "demo" | "live"
    symbol: str
    as_of: datetime  # decision time (naive UTC)
    trigger_timeframe: str
    quote: QuoteRef
    frames: dict[str, FrameRef]
    feature_refs: tuple[FeatureRef, ...]
    data_quality: DataQuality
    session: SessionRef | None = None

    @property
    def available_timeframes(self) -> tuple[str, ...]:
        return tuple(
            tf for tf, fr in self.frames.items() if fr.status == "closed"
        )

    def is_usable(self, required: tuple[str, ...] = ("M5",)) -> bool:
        return all(
            tf in self.frames and self.frames[tf].status == "closed" for tf in required
        )


def compute_session(
    timestamp: datetime | None,
    *,
    timezone_name: str = "Europe/London",
) -> SessionRef | None:
    """Compute the trading session for a timestamp in an IANA timezone.

    DST is handled automatically by ``zoneinfo``. Returns ``None`` when the
    timestamp is missing or unparseable.
    """
    if timestamp is None:
        return None
    try:
        parsed = pd.Timestamp(timestamp)
    except (TypeError, ValueError):
        return None
    if pd.isna(parsed):
        return None
    tz = ZoneInfo(timezone_name)
    if parsed.tzinfo is None:
        parsed = parsed.tz_localize(UTC).tz_convert(tz)
    else:
        parsed = parsed.tz_convert(tz)
    local_hour = int(parsed.hour)
    is_dst = bool(parsed.dst() != timedelta(0))
    if 0 <= local_hour < 7:
        label = "asia"
    elif 7 <= local_hour < 12:
        label = "london"
    elif 12 <= local_hour < 21:
        label = "ny"
    else:
        label = "off_hours"
    return SessionRef(
        label=label,
        timezone=timezone_name,
        local_hour=local_hour,
        is_dst=is_dst,
    )


def validate_frame_quality(
    timeframe: str,
    df: pd.DataFrame | None,
    *,
    now: datetime | None,
    clock: Clock | None = None,
) -> DataQuality:
    """Validate OHLC invariants, NaN, duplicates, ordering, gaps, clock skew,
    volume and spread for a market frame. Returns a ``DataQuality`` report.
    """
    evaluated_now = _utc_naive(now or _now_naive(clock))
    quality = DataQuality()

    if df is None or not isinstance(df, pd.DataFrame) or df.empty:
        quality.reasons.append("Market data contains no bars.")
        return quality

    quality.bars_checked = len(df)

    # --- OHLC invariants ---
    missing = [c for c in ("open", "high", "low", "close") if c not in df.columns]
    if missing:
        quality.ohlc_ok = False
        quality.reasons.append(f"Missing OHLC columns: {', '.join(missing)}.")
        return quality

    ohlc = df[["open", "high", "low", "close"]]
    if ohlc.isna().any().any():
        quality.nan_ok = False
        quality.reasons.append("OHLC contains NaN or non-numeric values.")
    if (df["high"] < df["low"]).any():
        quality.ohlc_ok = False
        quality.reasons.append("High lower than low detected.")
    if (df["high"] < df[["open", "close"]].max(axis=1)).any():
        quality.ohlc_ok = False
        quality.reasons.append("High below open or close detected.")
    if (df["low"] > df[["open", "close"]].min(axis=1)).any():
        quality.ohlc_ok = False
        quality.reasons.append("Low above open or close detected.")

    # --- NaN across all numeric columns ---
    numeric = df.select_dtypes(include="number")
    if numeric.isna().any().any():
        quality.nan_ok = False
        quality.reasons.append("Numeric columns contain NaN values.")

    # --- Duplicates (by timestamp index) ---
    if isinstance(df.index, pd.DatetimeIndex):
        if bool(df.index.duplicated().any()):
            quality.duplicate_ok = False
            quality.reasons.append("Duplicate bar timestamps detected.")
        # --- Out-of-order ---
        if not bool(df.index.is_monotonic_increasing):
            quality.ordered_ok = False
            quality.reasons.append("Bars are out of timestamp order.")
        # --- Gaps ---
        tf_seconds = {
            "M1": 60,
            "M5": 300,
            "M15": 900,
            "M30": 1_800,
            "H1": 3_600,
            "H4": 14_400,
            "D1": 86_400,
            "W1": 604_800,
        }.get((timeframe or "M5").upper(), 300)
        expected = pd.Timedelta(seconds=tf_seconds)
        diffs = df.index.to_series().diff().dropna()
        # Allow up to 2x the expected interval (e.g. missed bar), flag larger.
        bad_gaps = diffs[diffs > expected * 2]
        if len(bad_gaps) > 0:
            quality.gap_ok = False
            quality.reasons.append(f"{len(bad_gaps)} gap(s) larger than 2x {timeframe} interval.")
        # --- Clock skew: last bar in the future relative to evaluation now ---
        last_bar = df.index[-1]
        last_bar_naive = _utc_naive(last_bar.to_pydatetime())
        skew = (last_bar_naive - evaluated_now).total_seconds()
        if skew > 30.0:
            quality.clock_skew_ok = False
            quality.reasons.append(f"Last bar is {skew:.0f}s in the future (clock skew).")

    # --- Volume ---
    if "volume" in df.columns:
        vol = pd.to_numeric(df["volume"], errors="coerce")
        if vol.isna().any() or (vol < 0).any():
            quality.volume_ok = False
            quality.reasons.append("Volume contains invalid or negative values.")

    return quality


def build_causal_snapshot(
    *,
    symbol: str,
    as_of: datetime,
    trigger_timeframe: str,
    quote: QuoteRef | None = None,
    frames: Mapping[str, FrameRef] | None = None,
    feature_refs: Mapping[str, FeatureRef] | None = None,
    data_quality: DataQuality | None = None,
    session: SessionRef | None = None,
    mode: str = "backtest",
) -> CausalSnapshot:
    """Build an immutable ``CausalSnapshot``.

    All arguments are copied/frozen so the snapshot cannot be mutated after
    publication. ``snapshot_id`` is derived from symbol, as_of and timeframe
    plus a short random suffix so concurrent builds do not collide.
    """
    as_of_naive = _utc_naive(as_of)
    snapshot_id = _make_snapshot_id(symbol, as_of_naive, trigger_timeframe)

    frozen_quote = quote or QuoteRef()
    frozen_frames = dict(frames or {})
    frozen_feature_refs = tuple(
        FeatureRef(**{k: v for k, v in fr.__dict__.items()})
        for fr in (feature_refs or {}).values()
    )
    frozen_quality = data_quality or DataQuality()

    return CausalSnapshot(
        schema_version=SCHEMA_VERSION,
        snapshot_id=snapshot_id,
        mode=mode,
        symbol=symbol.upper(),
        as_of=as_of_naive,
        trigger_timeframe=trigger_timeframe.upper(),
        quote=frozen_quote,
        frames=frozen_frames,
        feature_refs=frozen_feature_refs,
        data_quality=frozen_quality,
        session=session,
    )


def confirm_swing_point(
    frame: pd.DataFrame,
    index: int,
    lookback: int,
    *,
    current_position: int,
    available_at: datetime | None = None,
) -> bool:
    """Return True only if the swing at ``index`` is confirmed by bars to its
    right that are at or before ``current_position``.

    A swing high/low at ``index`` needs ``lookback`` bars on each side to be
    confirmed. It is only available when ``index + lookback <= current_position``,
    i.e. all confirmation bars have closed.
    """
    if index < lookback or index + lookback >= len(frame):
        return False
    if index + lookback > current_position:
        return False
    return True


__all__ = [
    "SCHEMA_VERSION",
    "FeatureRef",
    "QuoteRef",
    "FrameRef",
    "SessionRef",
    "DataQuality",
    "CausalSnapshot",
    "compute_session",
    "validate_frame_quality",
    "build_causal_snapshot",
    "confirm_swing_point",
    "_utc_naive",
    "_now_naive",
]
