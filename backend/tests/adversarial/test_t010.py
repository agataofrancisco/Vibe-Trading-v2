"""T010: Stop and target in the same candle — conservative policy (stop wins).

Exercises the REAL ReplayPipelineDriver: a long is filled at the next bar
open, then a bar touching both stop and target resolves as a stop loss.
"""

from __future__ import annotations

import pytest

from backend.agents.replay_pipeline import resolve_bar
from backend.tests.adversarial._replay_helpers import ScriptedAgent, make_frame, run_driver


def test_t010_stop_and_target_same_candle_stop_wins_in_replay(engine_config):
    bars = [
        (2000.0, 2001.0, 1999.0, 2000.0),  # 0 warmup
        (2000.0, 2001.0, 1999.0, 2000.0),  # 1 signal bar (close)
        (2000.0, 2001.0, 1999.5, 2000.5),  # 2 entry at open=2000, no hit
        (2000.5, 2025.0, 1985.0, 2000.0),  # 3 touches target 2020 AND stop 1990
        (2000.0, 2001.0, 1999.0, 2000.0),
    ]
    frame = make_frame(bars)
    agent = ScriptedAgent({1: {"direction": "long", "entry": 2000.0, "stop": 1990.0, "target": 2020.0}}, frame)

    result = run_driver(frame, agent, engine_config)

    closed = [t for t in result.trades if t.closed_at is not None]
    assert len(closed) == 1, result.cancelled_intents
    trade = closed[0]
    assert trade.exit_reason == "stop_loss"
    assert trade.entry == pytest.approx(2000.0)  # next-bar open, not the signal close
    assert trade.net_r == pytest.approx(-1.0)


def test_t010_resolve_bar_policy_is_symmetric_for_shorts():
    assert resolve_bar("short", 2010.0, 1980.0, 2000.0, 2015.0, 1975.0, is_entry_bar=False) == (
        "stop_loss",
        2010.0,
    )
