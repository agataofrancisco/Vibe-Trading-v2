"""Replay and live runtime make the same decision on the same snapshot (single-replay-kernel, task 5.6).

The replay driver's decision at time t is compared with the live runtime cycle
(``run_multi_agent_cycle``) given the same causal snapshot and the same ``now``.
"""

from __future__ import annotations

from datetime import datetime

from backend.agents.global_replay import GlobalReplayEngine
from backend.agents.replay_pipeline import ReplayPipelineDriver
from backend.agents.replay_state import CostModel
from backend.agents.runtime import default_agents, run_multi_agent_cycle
from backend.domain.models import EngineConfig
from backend.tests.test_replay_determinism import _data


def test_runtime_selects_the_same_proposal_as_replay():
    data = _data()
    config = EngineConfig(kill_switch=False, multi_agent_enabled=True)
    engine = GlobalReplayEngine(symbols=("XAUUSD",), timeframes=tuple(data), config=config, cost_model=None)
    engine.load_data({"XAUUSD": data})
    driver = ReplayPipelineDriver(
        engine=engine, agents=default_agents(), config=config, cost_model=CostModel(spread_bps=1.0),
        primary_timeframe="M15", lookback=300,
    )
    driver.run()
    assert driver.decisions, "fixture must produce a replay decision"
    decision = driver.decisions[0]
    now = datetime.fromisoformat(decision["time"])

    snapshot = driver._build_snapshot("XAUUSD", now)
    live = run_multi_agent_cycle(
        "XAUUSD", config, snapshot=snapshot, spread_bps=1.0, now=now, agents=default_agents(), equity=10.0
    )

    assert live.decision is not None and live.decision.selected is not None
    assert live.decision.selected.proposal_id == decision["proposal_id"]
    assert live.decision.selected.entry == decision["entry"]
