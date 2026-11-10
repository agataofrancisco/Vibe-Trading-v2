from __future__ import annotations

from datetime import datetime

import pytest

from backend.agents.replay import default_agents, replay_history, replay_snapshot
from backend.domain.models import EngineConfig
from backend.tests.test_agents import (
    _day_trader_snapshot,
    _scalper_snapshot,
    _context,
)


def test_replay_snapshot_runs_all_agents_deterministically() -> None:
    snapshot = _day_trader_snapshot(valid=True)
    config = EngineConfig(multi_agent_enabled=True)
    now = datetime(2026, 1, 5, 11, 30)

    first = replay_snapshot(snapshot, config, spread_bps=1.0, now=now)
    second = replay_snapshot(snapshot, config, spread_bps=1.0, now=now)

    assert first.proposals
    assert first.metrics["proposal_count"] == len(first.proposals)
    assert first.metrics["by_agent"].get("day_trader") == 1
    assert [p.model_dump(exclude={"created_at"}) for p in first.proposals] == [
        p.model_dump(exclude={"created_at"}) for p in second.proposals
    ]


def test_replay_history_aggregates_unique_proposals() -> None:
    snapshot = _scalper_snapshot(valid=True)
    frame = snapshot.frames["M1"]
    config = EngineConfig(multi_agent_enabled=True)

    result = replay_history(
        "XAUUSD",
        {"M1": frame},
        config,
        start_index=30,
        step=1,
        spread_bps=1.0,
        agents=(default_agents()[0],),
    )

    assert result.snapshots_processed == len(frame) - 30
    assert result.metrics["proposal_count"] == 1
    assert result.metrics["by_agent"] == {"scalper": 1}
    assert result.proposals[0].symbol == "XAUUSD"


def test_replay_history_is_deterministic() -> None:
    snapshot = _scalper_snapshot(valid=True)
    frame = snapshot.frames["M1"]
    config = EngineConfig(multi_agent_enabled=True)

    first = replay_history(
        "XAUUSD",
        {"M1": frame},
        config,
        start_index=30,
        step=1,
        agents=(default_agents()[0],),
    )
    second = replay_history(
        "XAUUSD",
        {"M1": frame},
        config,
        start_index=30,
        step=1,
        agents=(default_agents()[0],),
    )

    assert [p.proposal_id for p in first.proposals] == [
        p.proposal_id for p in second.proposals
    ]


def test_replay_history_rejects_empty_frames() -> None:
    with pytest.raises(ValueError):
        replay_history("XAUUSD", {}, EngineConfig())
