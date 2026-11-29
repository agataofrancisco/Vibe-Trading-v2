"""T020: Open position at end of backtest — unresolved, with MTM in equity.

Exercises the REAL ReplayPipelineDriver end to end.
"""

from __future__ import annotations

import pytest

from backend.tests.adversarial._replay_helpers import ScriptedAgent, make_frame, run_driver


def test_t020_open_position_reported_unresolved_with_mtm(engine_config):
    bars = [
        (2000.0, 2001.0, 1999.0, 2000.0),  # 0 warmup
        (2000.0, 2001.0, 1999.0, 2000.0),  # 1 signal
        (2000.0, 2003.0, 1999.0, 2002.0),  # 2 entry at 2000
        (2002.0, 2006.0, 2001.0, 2005.0),  # 3 last bar: close 2005, no hit
    ]
    frame = make_frame(bars)
    agent = ScriptedAgent({1: {"direction": "long", "entry": 2000.0, "stop": 1990.0, "target": 2030.0}}, frame)

    result = run_driver(frame, agent, engine_config)

    assert len(result.unresolved) == 1
    row = result.unresolved[0]
    assert row["last_close"] == pytest.approx(2005.0)
    assert row["mtm_r"] == pytest.approx(0.5)  # (2005 - 2000) / 10
    assert result.metrics["trades"] == 0  # not counted as win/loss
    assert result.realized_equity == pytest.approx(10.0)
    assert result.ending_equity == pytest.approx(10.0 + row["mtm_pnl_currency"])
    assert result.ending_equity > result.realized_equity
    assert row["mfe_r"] >= row["mtm_r"]
    assert row["mae_r"] <= 0.0
