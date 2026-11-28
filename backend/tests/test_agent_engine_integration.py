from __future__ import annotations

import asyncio
from datetime import datetime
from types import SimpleNamespace

import pandas as pd

from backend.agents.base import build_proposal
from backend.agents.execution_bridge import proposal_to_analysis
from backend.agents.snapshot import MarketSnapshot
from backend.domain.agent_models import (
    AgentCycleResult,
    AgentFeatures,
    GlobalRiskDecision,
    OrchestratorDecision,
)
from backend.domain.models import EngineConfig, WatchlistItem
from backend.services import engine as engine_module
from backend.services.execution_engine import ExecutionResult


def _snapshot() -> tuple[MarketSnapshot, int]:
    index = pd.DatetimeIndex([datetime(2026, 1, 5, 8, 0)])
    frame = pd.DataFrame(
        {
            "open": [2398.0],
            "high": [2402.0],
            "low": [2397.0],
            "close": [2400.0],
            "volume": [100.0],
        },
        index=index,
    )
    return (
        MarketSnapshot(symbol="XAUUSD", frames={"M1": frame}),
        int(index[-1].to_pydatetime().timestamp()),
    )


def _analysis():
    proposal = build_proposal(
        agent="swing",
        symbol="XAUUSD",
        timeframe="H4",
        direction="long",
        entry=2400.0,
        stop_loss=2380.0,
        take_profit=2440.0,
        confidence=0.8,
        quality_score=80.0,
        features=AgentFeatures(atr=2.0, ema_trend=1.0),
        bar_timestamp=datetime(2026, 1, 5, 8, 0),
    )
    decision = OrchestratorDecision(
        decision_id="dec_multi",
        symbol="XAUUSD",
        selected=proposal,
        priority="swing:H4",
    )
    risk = GlobalRiskDecision(
        approved=True,
        size_multiplier=0.5,
        details={"action": "reduce"},
        reasons=["reduce"],
    )
    return proposal, proposal_to_analysis(proposal, risk=risk, decision=decision), risk


def test_engine_multi_agent_branch_uses_multi_bar_state_and_execution_contract(
    monkeypatch,
) -> None:
    snapshot, expected_ts = _snapshot()
    proposal, analysis, risk = _analysis()
    runtime_calls: list[dict] = []
    execution_calls: list[dict] = []
    status_calls: list[tuple[str, str]] = []

    async def fake_snapshot(*args, **kwargs):
        return snapshot

    async def fake_runtime(symbol, config, **kwargs):
        runtime_calls.append({"symbol": symbol, "config": config, **kwargs})
        return AgentCycleResult(
            symbol=symbol,
            proposals=[proposal],
            decision=OrchestratorDecision(
                decision_id="dec_multi",
                symbol=symbol,
                selected=proposal,
                priority="swing:H4",
            ),
            risk=risk,
            analysis=analysis,
            action_taken=False,
            summary="selected",
        )

    def fake_execute(**kwargs):
        execution_calls.append(kwargs)
        return ExecutionResult(
            action_taken=True,
            intent_id=1,
            status="executed",
            summary="executed",
        )

    monkeypatch.setattr(engine_module, "build_market_snapshot_async", fake_snapshot)
    monkeypatch.setattr(
        engine_module,
        "record_market_bar_freshness",
        lambda *args, **kwargs: (True, {}, None),
    )
    monkeypatch.setattr(engine_module, "run_multi_agent_cycle_async", fake_runtime)
    monkeypatch.setattr(engine_module, "execute_paper_signal", fake_execute)
    monkeypatch.setattr(
        engine_module,
        "get_broker_status",
        lambda: SimpleNamespace(account_snapshot=None),
    )
    monkeypatch.setattr(engine_module, "list_paper_positions", lambda *args, **kwargs: [])
    monkeypatch.setattr(engine_module, "get_open_position", lambda *args, **kwargs: None)
    monkeypatch.setattr(engine_module, "record_equity_snapshot", lambda *args, **kwargs: None)
    monkeypatch.setattr(engine_module, "list_equity_snapshots", lambda *args, **kwargs: [])
    monkeypatch.setattr(engine_module, "add_analysis", lambda *args, **kwargs: None)
    monkeypatch.setattr(
        engine_module,
        "record_confluence_shadow",
        lambda *args, **kwargs: None,
    )
    monkeypatch.setattr(
        engine_module,
        "update_agent_proposal_status",
        lambda proposal_id, status, **kwargs: status_calls.append((proposal_id, status)),
    )

    config = EngineConfig(multi_agent_enabled=True, kill_switch=False)
    item = WatchlistItem(
        symbol="XAUUSD",
        timeframe="M5",
        strategy="multi_agent",
        enabled=True,
        trading_enabled=False,
        venue="ctrader",
        params={"spread_bps": 1.5},
    )
    state: dict[str, int] = {}
    engine = engine_module.V2Engine()

    processed, acted = asyncio.run(engine._scan_item(config, item, state))

    assert (processed, acted) == (True, True)
    assert state["XAUUSD|MULTI"] == expected_ts
    assert len(runtime_calls) == 1
    assert runtime_calls[0]["symbol"] == "XAUUSD"
    assert runtime_calls[0]["snapshot"] is snapshot
    assert runtime_calls[0]["spread_bps"] == 1.5
    # Agents decide at the close of the last closed trigger bar (open 08:00 + M1),
    # exactly like the replay driver, not at the bar open time.
    assert runtime_calls[0]["now"] == datetime(2026, 1, 5, 8, 1)

    assert len(execution_calls) == 1
    execution = execution_calls[0]
    assert execution["watch_item"].timeframe == "MULTI"
    assert execution["watch_item"].strategy == "multi_agent"
    assert execution["analysis"].timeframe == "H4"
    assert execution["analysis"].strategy == "multi_agent"
    assert execution["quantity_multiplier"] == 0.5
    assert execution["config"].risk_per_trade_pct == 1.5
    assert status_calls == [(proposal.proposal_id, "executed")]

    # The same bar must not run the runtime or execution again.
    replay = asyncio.run(engine._scan_item(config, item, state))
    assert replay == (False, False)
    assert len(runtime_calls) == 1
    assert len(execution_calls) == 1
