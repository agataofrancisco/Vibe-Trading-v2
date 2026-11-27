"""Fixtures for ``ict_po3@1.0.0`` with hand-calculated expected values.

ATR = 10, tick = 0.01, session date 2026-10-28 (US DST active → NY close 20:00 UTC).
Bullish reference fixture (bar index: time, O/H/L/C):

    0 00:00 2000/2005/1995/2000  → ACCUMULATION (range 2005/1995)
    1 00:15 2000/2008/1990/2001  → range 2008/1990 (width 18 = 1.8×ATR)
    2 06:00 2001/2003/1999/2002  → RANGE_LOCKED
    3 06:15 2002/2003/1986/1988  → SWEEP (1990-1986 = 4 = 0.4×ATR), swing 2005 captured
    4 06:30 1988/1993/1987/1992  → RECLAIM (close 1992 > 1990)
    5 06:45 1992/2008/1991/2007  → DISPLACEMENT (body 15 ≥ 12, 15/17 ≥ 0.6)
    6 07:00 2007/2012/2006/2009  → STRUCTURE SHIFT (2009 > 2005)
         entry = range_low 1990; stop = 1986 − max(1.0, 0) = 1985; R = 5;
         target = 1990 + 2.5×5 = 2002.5; RR_net = 12.5/5 = 2.5 ≥ 2
    7 07:15 2009/2010/2000/2003  → waits (low 2000 > 1990)
    8 07:30 2003/2004/1989.5/1995 → ENTRY_ELIGIBLE (retest of 1990)
"""

from __future__ import annotations

from datetime import datetime, timedelta

import pytest

from backend.strategies.po3 import Bar, Po3SetupRegistry, Po3StateMachine

DAY = datetime(2026, 10, 28)
SWING = 2005.0

BULL = [
    (DAY.replace(hour=0, minute=0), 2000, 2005, 1995, 2000),
    (DAY.replace(hour=0, minute=15), 2000, 2008, 1990, 2001),
    (DAY.replace(hour=6, minute=0), 2001, 2003, 1999, 2002),
    (DAY.replace(hour=6, minute=15), 2002, 2003, 1986, 1988),
    (DAY.replace(hour=6, minute=30), 1988, 1993, 1987, 1992),
    (DAY.replace(hour=6, minute=45), 1992, 2008, 1991, 2007),
    (DAY.replace(hour=7, minute=0), 2007, 2012, 2006, 2009),
    (DAY.replace(hour=7, minute=15), 2009, 2010, 2000, 2003),
    (DAY.replace(hour=7, minute=30), 2003, 2004, 1989.5, 1995),
]
EXPECTED = [
    (0, "ACCUMULATION"),
    (2, "RANGE_LOCKED"),
    (3, "SWEEP_DETECTED"),
    (4, "RECLAIM_CONFIRMED"),
    (5, "DISPLACEMENT_CONFIRMED"),
    (6, "STRUCTURE_SHIFT_CONFIRMED"),
    (8, "ENTRY_ELIGIBLE"),
]


def _bars(rows):
    return [Bar(i, ts, float(o), float(h), float(low), float(c)) for i, (ts, o, h, low, c) in enumerate(rows)]


def _mirror(rows, ref=2000.0):
    return [(ts, 2 * ref - o, 2 * ref - low, 2 * ref - h, 2 * ref - c) for ts, o, h, low, c in rows]


def _machine(direction="long", **kw):
    return Po3StateMachine(symbol="XAUUSD", session_date=DAY, direction=direction, atr=10.0, tick_size=0.01, **kw)


def _run(machine, rows, swing=SWING, **kw):
    for bar in _bars(rows):
        machine.on_bar(bar, last_confirmed_swing=swing, **kw)
    return machine


def test_valid_bullish_po3_transitions_and_hand_levels():
    m = _run(_machine(), BULL)
    r = m.result()
    assert r.transitions == EXPECTED
    assert r.entry_price == pytest.approx(1990.0, abs=0.01)
    assert r.stop_loss == pytest.approx(1985.0, abs=0.01)
    assert r.take_profit == pytest.approx(2002.5, abs=0.01)


def test_bearish_is_exact_mirror():
    m = _run(_machine("short"), _mirror(BULL), swing=2 * 2000 - SWING)
    r = m.result()
    assert r.transitions == EXPECTED
    assert r.entry_price == pytest.approx(2010.0, abs=0.01)
    assert r.stop_loss == pytest.approx(2015.0, abs=0.01)
    assert r.take_profit == pytest.approx(1997.5, abs=0.01)


def test_sweep_and_reclaim_in_the_same_candle():
    rows = list(BULL[:3]) + [(BULL[3][0], 2002, 2003, 1986, 1992)]
    m = _run(_machine(), rows)
    assert m.result().transitions[-2:] == [(3, "SWEEP_DETECTED"), (3, "RECLAIM_CONFIRMED")]


def test_sweep_without_reclaim_is_invalidated():
    t = BULL[3][0]
    rows = list(BULL[:4]) + [
        (t + timedelta(minutes=15), 1988, 1989.5, 1987, 1989),
        (t + timedelta(minutes=30), 1989, 1989.5, 1987, 1988),
        (t + timedelta(minutes=45), 1988, 1989.5, 1986.5, 1987),
    ]
    m = _run(_machine(), rows)
    assert (m.state, m.reason) == ("INVALIDATED", "NO_RECLAIM")


def test_sustained_breakout_is_not_a_sweep():
    rows = list(BULL[:3]) + [(BULL[3][0], 2002, 2003, 1970, 1975)]  # 20 = 2.0×ATR
    m = _run(_machine(), rows)
    assert (m.state, m.reason) == ("INVALIDATED", "BREAKOUT_NOT_SWEEP")


def test_range_too_wide_is_invalidated():
    rows = [BULL[0], (BULL[1][0], 2000, 2030, 1990, 2001), BULL[2]]  # width 40 > 30
    m = _run(_machine(), rows)
    assert (m.state, m.reason) == ("INVALIDATED", "RANGE_TOO_WIDE")


def test_range_is_not_recomputed_after_lock():
    rows = list(BULL[:3]) + [(DAY.replace(hour=8), 2002, 2050, 1995, 2040)]
    m = _run(_machine(), rows)
    assert (m.range_high, m.range_low) == (2008.0, 1990.0)


@pytest.mark.parametrize("body, confirmed", [(12.0, True), (11.99, False)])
def test_displacement_threshold_boundary(body, confirmed):
    rows = list(BULL[:5]) + [(BULL[5][0], 1992, 1992 + body + 0.5, 1991.5, 1992 + body)]
    m = _run(_machine(), rows)
    assert (m.state == "DISPLACEMENT_CONFIRMED") is confirmed


def test_setup_expires_after_eight_bars_without_entry():
    rows = list(BULL[:7])
    t = BULL[6][0]
    for k in range(1, 10):
        rows.append((t + timedelta(minutes=15 * k), 2005, 2006, 2000, 2004))
    m = Po3StateMachine(symbol="XAUUSD", session_date=DAY, direction="long", atr=10.0, tick_size=0.01)
    bars = _bars(rows)
    for bar in bars[:-1]:
        m.on_bar(bar, last_confirmed_swing=SWING)
    assert m.state == "STRUCTURE_SHIFT_CONFIRMED"  # 8 bars waited
    m.on_bar(bars[-1], last_confirmed_swing=SWING)
    assert (m.state, m.reason) == ("EXPIRED", "NO_ENTRY")


def test_duplicate_setup_is_blocked():
    registry = Po3SetupRegistry()
    _run(_machine(registry=registry), BULL)
    second = _run(_machine(registry=registry), BULL)
    assert (second.state, second.reason) == ("INVALIDATED", "DUPLICATE_SETUP")


def test_opposing_level_caps_target_and_rejects_low_rr():
    m = _run(_machine(), BULL, opposing_level=1995.0)
    assert (m.state, m.reason) == ("INVALIDATED", "RR_TOO_LOW")


def test_spread_widens_the_stop_buffer():
    m = _run(_machine(), BULL, spread=2.0)
    assert m.result().stop_loss == pytest.approx(1984.0, abs=0.01)


@pytest.mark.parametrize(
    "day, closed_hour",
    [(datetime(2026, 10, 28), 20), (datetime(2026, 11, 4), 21)],  # US DST ends 2026-11-01
)
def test_session_end_follows_us_dst(day, closed_hour):
    m = Po3StateMachine(symbol="XAUUSD", session_date=day, direction="long", atr=10.0, tick_size=0.01)
    rows = [(day.replace(hour=0), 2000, 2005, 1995, 2000), (day.replace(hour=6), 2001, 2003, 1999, 2002)]
    for bar in _bars(rows):
        m.on_bar(bar, last_confirmed_swing=SWING)
    assert m.state == "RANGE_LOCKED"
    m.on_bar(Bar(2, day.replace(hour=closed_hour - 1, minute=45), 2002, 2003, 2001, 2002))
    assert m.state == "RANGE_LOCKED"
    m.on_bar(Bar(3, day.replace(hour=closed_hour), 2002, 2003, 2001, 2002))
    assert (m.state, m.reason) == ("EXPIRED", "SESSION_END")
