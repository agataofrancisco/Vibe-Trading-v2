"""T011: Adverse gap beyond stop — fill at the open, loss worse than −1R.

Exercises the REAL ReplayPipelineDriver end to end.
"""

from __future__ import annotations

import pytest

from backend.tests.adversarial._replay_helpers import ScriptedAgent, make_frame, run_driver


def test_t011_adverse_gap_through_stop_fills_at_open(engine_config):
    bars = [
        (2000.0, 2001.0, 1999.0, 2000.0),  # 0 warmup
        (2000.0, 2001.0, 1999.0, 2000.0),  # 1 signal
        (2000.0, 2002.0, 1998.0, 1999.0),  # 2 entry at open 2000, no hit (stop 1990)
        (1980.0, 1982.0, 1975.0, 1978.0),  # 3 opens at 1980, below the stop
        (1978.0, 1979.0, 1977.0, 1978.0),
    ]
    frame = make_frame(bars)
    agent = ScriptedAgent({1: {"direction": "long", "entry": 2000.0, "stop": 1990.0, "target": 2020.0}}, frame)

    result = run_driver(frame, agent, engine_config)

    closed = [t for t in result.trades if t.closed_at is not None]
    assert len(closed) == 1
    trade = closed[0]
    assert trade.exit_reason == "stop_loss"
    assert trade.net_r == pytest.approx(-2.0)  # (1980 - 2000) / 10
    assert trade.net_r < -1.0


def test_t011_entry_gap_through_stop_cancels_intent(engine_config):
    """If the next-bar open is already beyond the stop, no position is opened."""
    bars = [
        (2000.0, 2001.0, 1999.0, 2000.0),
        (2000.0, 2001.0, 1999.0, 2000.0),  # 1 signal
        (1985.0, 1986.0, 1984.0, 1985.0),  # 2 opens below the stop 1990
        (1985.0, 1986.0, 1984.0, 1985.0),
    ]
    frame = make_frame(bars)
    agent = ScriptedAgent({1: {"direction": "long", "entry": 2000.0, "stop": 1990.0, "target": 2020.0}}, frame)

    result = run_driver(frame, agent, engine_config)

    assert not result.trades
    assert [c["reason"] for c in result.cancelled_intents] == ["entry_gap_through_stop"]
