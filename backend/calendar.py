import json
import math
import os
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Optional, Literal
from backend.core.clock import resolve_clock, utc_timestamp

Impact = Literal["high", "medium", "low", "unknown"]


def _env_event():
    try:
        ts = os.getenv("CALENDAR_NEXT_TS")
        if not ts:
            return None
        ts_val = float(ts)
        if not math.isfinite(ts_val) or ts_val <= utc_timestamp(resolve_clock(None).now()):
            return None
        title = os.getenv("CALENDAR_NEXT_TITLE") or "High-impact event"
        impact = os.getenv("CALENDAR_NEXT_IMPACT") or "high"
        return {
            "ts": ts_val,
            "title": title,
            "impact": impact if impact in ("high", "medium", "low") else "high",
            "source": "env",
        }
    except Exception:
        return None


def _file_event() -> Optional[dict]:
    try:
        path = Path(__file__).parent / "data" / "calendar.json"
        if not path.exists():
            return None
        with path.open("r", encoding="utf-8") as f:
            data = json.load(f)
        if not isinstance(data, list):
            return None
        now = utc_timestamp(resolve_clock(None).now())
        candidates = [
            e for e in data if isinstance(e, dict) and e.get("ts") and float(e["ts"]) > now and e.get("impact") in ("high", "medium", "low")
        ]
        if not candidates:
            return None
        nxt = sorted(candidates, key=lambda e: e["ts"])[0]
        return {
            "ts": float(nxt["ts"]),
            "title": nxt.get("title") or "Event",
            "impact": nxt.get("impact", "high"),
            "source": nxt.get("source") or "file",
        }
    except Exception:
        return None


def get_next_event() -> Optional[dict]:
    """Return the next upcoming event (ts unix seconds). Sources: env, then optional data/calendar.json."""
    evt = _env_event()
    if evt:
        return evt
    return _file_event()


# ---------------------------------------------------------------------------
# Session bounds (DST-aware, UTC)
# ---------------------------------------------------------------------------

# NY session: 09:30–16:00 local (EST = UTC-5, EDT = UTC-4)
# London session: 08:00–16:30 local (GMT = UTC+0, BST = UTC+1)
# Asia session: 00:00–06:00 UTC (no DST adjustment needed; fixed UTC window)
_SESSION_LOCAL = {
    "ny": (9, 30, 16, 0),
    "london": (8, 0, 16, 30),
}

# DST transition rules (simplified, year-agnostic for the supported range):
#   US: second Sunday in March → first Sunday in November
#   EU: last Sunday in March   → last Sunday in October


def _nth_weekday_of_month(year: int, month: int, weekday: int, n: int) -> int:
    """Return the day of month (1-31) for the nth weekday of the month."""
    count = 0
    for day in range(1, 32):
        try:
            d = datetime(year, month, day, tzinfo=UTC)
        except ValueError:
            break
        if d.weekday() == weekday:
            count += 1
            if count == n:
                return day
    return -1


def _last_weekday_of_month(year: int, month: int, weekday: int) -> int:
    """Return the day of month for the last weekday of the month."""
    day = 31
    while day >= 1:
        try:
            d = datetime(year, month, day, tzinfo=UTC)
        except ValueError:
            day -= 1
            continue
        if d.weekday() == weekday:
            return day
        day -= 1
    return -1


def _us_dst_start(year: int) -> datetime:
    # Second Sunday in March, 07:00 UTC (2:00 EST → 3:00 EDT)
    day = _nth_weekday_of_month(year, 3, 6, 2)
    return datetime(year, 3, day, 7, 0, tzinfo=UTC)


def _us_dst_end(year: int) -> datetime:
    # First Sunday in November, 06:00 UTC (2:00 EDT → 1:00 EST)
    day = _nth_weekday_of_month(year, 11, 6, 1)
    return datetime(year, 11, day, 6, 0, tzinfo=UTC)


def _eu_dst_start(year: int) -> datetime:
    # Last Sunday in March, 01:00 UTC (1:00 UTC → 2:00 CEST local... actually EU changes at 01:00 UTC)
    day = _last_weekday_of_month(year, 3, 6)
    return datetime(year, 3, day, 1, 0, tzinfo=UTC)


def _eu_dst_end(year: int) -> datetime:
    # Last Sunday in October, 01:00 UTC
    day = _last_weekday_of_month(year, 10, 6)
    return datetime(year, 10, day, 1, 0, tzinfo=UTC)


def _is_dst(dt: datetime, region: str) -> bool:
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=UTC)
    year = dt.year
    if region == "us":
        return _us_dst_start(year) <= dt < _us_dst_end(year)
    if region == "eu":
        return _eu_dst_start(year) <= dt < _eu_dst_end(year)
    return False


def session_bounds_utc(session: str, on: datetime) -> tuple[datetime, datetime]:
    """Return (start_utc, end_utc) for a trading session on a given date.

    Supports ``ny`` and ``london`` with DST-aware conversions.
    """
    if on.tzinfo is None:
        on = on.replace(tzinfo=UTC)
    else:
        on = on.astimezone(UTC)

    if session not in _SESSION_LOCAL:
        raise ValueError(f"Unknown session: {session}")

    sh, sm, eh, em = _SESSION_LOCAL[session]

    if session == "ny":
        dst = _is_dst(on, "us")
        offset = -4 if dst else -5
    elif session == "london":
        dst = _is_dst(on, "eu")
        offset = +1 if dst else 0
    else:
        offset = 0

    start = on.replace(hour=sh, minute=sm, second=0, microsecond=0)
    end = on.replace(hour=eh, minute=em, second=0, microsecond=0)
    # Convert from local to UTC: utc = local - offset
    start_utc = start - timedelta(hours=offset)
    end_utc = end - timedelta(hours=offset)
    return start_utc, end_utc
