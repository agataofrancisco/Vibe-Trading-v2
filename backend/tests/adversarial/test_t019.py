"""T019: DST change — causality.

Session limits (London, New York) must match the official UTC calendar for
dates before and after the US/EU DST change.
"""

from __future__ import annotations

from datetime import UTC, datetime

from backend.calendar import session_bounds_utc


def _us_dst_dates():
    # US DST starts second Sunday in March, ends first Sunday in November.
    # 2026: starts 2026-03-08, ends 2026-11-01.
    before = datetime(2026, 3, 1, tzinfo=UTC)   # EST (UTC-5)
    after = datetime(2026, 3, 15, tzinfo=UTC)   # EDT (UTC-4)
    return before, after


def _eu_dst_dates():
    # EU DST starts last Sunday in March, ends last Sunday in October.
    # 2026: starts 2026-03-29, ends 2026-10-25.
    before = datetime(2026, 3, 20, tzinfo=UTC)  # CET (UTC+1)
    after = datetime(2026, 4, 10, tzinfo=UTC)   # CEST (UTC+2)
    return before, after


def test_t019_ny_session_bounds_respect_us_dst():
    before, after = _us_dst_dates()
    start_b, end_b = session_bounds_utc("ny", before)
    start_a, end_a = session_bounds_utc("ny", after)

    # NY: 09:30–16:00 local. EST = UTC-5 => 14:30–21:00 UTC. EDT = UTC-4 =>
    # 13:30–20:00 UTC.
    assert start_b.hour == 14 and start_b.minute == 30
    assert end_b.hour == 21 and end_b.minute == 0
    assert start_a.hour == 13 and start_a.minute == 30
    assert end_a.hour == 20 and end_a.minute == 0


def test_t019_london_session_bounds_respect_eu_dst():
    before, after = _eu_dst_dates()
    start_b, end_b = session_bounds_utc("london", before)
    start_a, end_a = session_bounds_utc("london", after)

    # London: 08:00–16:30 local. GMT = UTC+0 in winter, BST = UTC+1 in summer.
    assert start_b.hour == 8 and start_b.minute == 0
    assert end_b.hour == 16 and end_b.minute == 30
    assert start_a.hour == 7 and start_a.minute == 0
    assert end_a.hour == 15 and end_a.minute == 30
