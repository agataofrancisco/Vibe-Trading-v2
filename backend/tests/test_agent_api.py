from __future__ import annotations

from datetime import datetime

import pandas as pd
from fastapi.testclient import TestClient

from backend.agents.base import build_proposal
from backend.agents.snapshot import MarketSnapshot
from backend.domain.agent_models import (
    AgentCycleResult,
    AgentFeatures,
    GlobalRiskDecision,
    JevVerdict,
    OrchestratorDecision,
)
from backend.domain.models import EngineConfig, PaperPosition, WatchlistItem
from backend.storage.agent_repositories import (
    create_agent_decision,
    create_agent_proposal,
)
from backend.storage.repositories import save_engine_config


def _disable_boot_services(monkeypatch) -> None:
    monkeypatch.setenv("APP_START_CTRADER_ON_BOOT", "0")
    monkeypatch.setenv("APP_WARM_OLLAMA_ON_BOOT", "0")
    monkeypatch.setenv("APP_START_LEGACY_CONTROLLER_ON_BOOT", "0")
    monkeypatch.setenv("APP_START_EVENT_INTELLIGENCE_ON_BOOT", "0")


def _proposal():
    return build_proposal(
        agent="scalper",
        symbol="XAUUSD",
        timeframe="M1",
        direction="long",
        entry=2400.0,
        stop_loss=2395.0,
        take_profit=2410.0,
        confidence=0.8,
        quality_score=80.0,
        features=AgentFeatures(atr=1.2, ema_trend=1.0),
        bar_timestamp=datetime(2026, 1, 5, 8, 0),
        reasons=["sweep_low"],
    )


def _seed_proposal_and_decision() -> tuple[str, str]:
    proposal = _proposal()
    verdict = JevVerdict(
        proposal_id=proposal.proposal_id,
        source="deterministic",
        probability=0.62,
        confidence=0.24,
        recommendation="approve",
    )
    create_agent_proposal(proposal, verdict)
    decision = OrchestratorDecision(
        decision_id="dec_api",
        symbol="XAUUSD",
        selected=proposal,
        priority="scalper:M1",
    )
    risk = GlobalRiskDecision(
        approved=True,
        size_multiplier=1.0,
        details={"action": "approve"},
    )
    create_agent_decision(decision, risk)
    return proposal.proposal_id, decision.decision_id


def test_agents_status_contract_exposes_agents_jev_risk_and_positions(monkeypatch) -> None:
    _disable_boot_services(monkeypatch)
    save_engine_config(
        EngineConfig(
            enabled=False,
            ctrader_autotrade=False,
            multi_agent_enabled=True,
            jev_mode="hybrid",
            kill_switch=False,
            agent_enabled={"scalper": True, "day_trader": False, "swing": True},
        )
    )
    proposal_id, _ = _seed_proposal_and_decision()
    monkeypatch.setattr(
        "backend.api.router.list_paper_positions",
        lambda status=None: [
            PaperPosition(
                id=1,
                symbol="XAUUSD",
                timeframe="MULTI",
                strategy="multi_agent",
                direction="long",
                quantity=0.1,
                status="open",
                entry_price=2400.0,
                stop_loss=2395.0,
                take_profit=2410.0,
                opened_at=pd.Timestamp("2026-01-05T08:00:00").to_pydatetime(),
            ),
            PaperPosition(
                id=2,
                symbol="EURUSD",
                timeframe="M5",
                strategy="sma_cross",
                direction="short",
                quantity=0.1,
                status="open",
                entry_price=1.1,
                stop_loss=1.11,
                take_profit=1.08,
                opened_at=pd.Timestamp("2026-01-05T08:00:00").to_pydatetime(),
            ),
        ],
    )

    from backend.app import app

    with TestClient(app) as client:
        response = client.get("/api/agents/status")

    assert response.status_code == 200
    payload = response.json()
    assert payload["enabled"] is True
    assert payload["kill_switch"] is False
    assert payload["jev_mode"] == "hybrid"
    assert {agent["key"] for agent in payload["agents"]} == {
        "scalper",
        "day_trader",
        "swing",
    }
    assert payload["counts"]["open_positions"] == 1
    assert payload["open_positions"][0]["timeframe"] == "MULTI"
    assert payload["last_cycle"]["selected_proposal_id"] == proposal_id
    assert payload["recent_proposals"][0]["jev"]["source"] == "deterministic"
    assert payload["recent_proposals"][0]["decision"]["decision_id"] == "dec_api"


def test_agents_proposals_and_performance_contracts(monkeypatch) -> None:
    _disable_boot_services(monkeypatch)
    proposal_id, _ = _seed_proposal_and_decision()

    from backend.app import app

    with TestClient(app) as client:
        proposals = client.get("/api/agents/proposals?symbol=XAUUSD&limit=10")
        performance = client.get("/api/agents/performance?days=30")

    assert proposals.status_code == 200
    body = proposals.json()
    assert body["count"] == 1
    assert body["proposals"][0]["proposal_id"] == proposal_id
    assert body["proposals"][0]["jev"]["probability"] == 0.62
    assert body["latest_decision"]["decision_id"] == "dec_api"

    assert performance.status_code == 200
    assert performance.json()["rows"] == []


def test_agents_config_update_and_enable_are_persisted(monkeypatch) -> None:
    _disable_boot_services(monkeypatch)
    save_engine_config(EngineConfig(enabled=False, ctrader_autotrade=False))

    from backend.app import app

    with TestClient(app) as client:
        update = client.put(
            "/api/agents/config",
            json={
                "multi_agent_enabled": True,
                "jev_mode": "deterministic",
                "agent_enabled": {
                    "scalper": False,
                    "day_trader": True,
                    "swing": True,
                },
                "agent_risk_budget_pct": {
                    "scalper": 0.5,
                    "day_trader": 1.0,
                    "swing": 1.5,
                },
            },
        )
        assert update.status_code == 200
        assert update.json()["multi_agent_enabled"] is True
        assert update.json()["agent_enabled"]["scalper"] is False

        enable = client.post(
            "/api/agents/scalper/enable",
            json={"enabled": True},
        )
        assert enable.status_code == 200
        assert enable.json()["enabled"] is True
        assert enable.json()["config"]["agent_enabled"]["scalper"] is True

        unknown = client.post(
            "/api/agents/unknown/enable",
            json={"enabled": True},
        )
        assert unknown.status_code == 404


def test_agents_mutating_endpoints_require_api_key_when_configured(monkeypatch) -> None:
    _disable_boot_services(monkeypatch)
    monkeypatch.setenv("TRADEAGENT_API_KEY", "secret-key")
    save_engine_config(EngineConfig(enabled=False, ctrader_autotrade=False))

    from backend.app import app

    with TestClient(app) as client:
        missing = client.put(
            "/api/agents/config",
            json={"multi_agent_enabled": True},
        )
        wrong = client.put(
            "/api/agents/config",
            json={"multi_agent_enabled": True},
            headers={"x-api-key": "wrong"},
        )
        accepted = client.put(
            "/api/agents/config",
            json={"multi_agent_enabled": True},
            headers={"x-api-key": "secret-key"},
        )
        missing_enable = client.post(
            "/api/agents/scalper/enable",
            json={"enabled": False},
        )

    assert missing.status_code == 401
    assert wrong.status_code == 401
    assert accepted.status_code == 200
    assert missing_enable.status_code == 401


def test_agents_run_once_dry_run_does_not_execute(monkeypatch) -> None:
    _disable_boot_services(monkeypatch)
    save_engine_config(
        EngineConfig(
            enabled=False,
            ctrader_autotrade=False,
            multi_agent_enabled=True,
            kill_switch=False,
            watchlist=[
                WatchlistItem(
                    symbol="XAUUSD",
                    timeframe="M5",
                    strategy="multi_agent",
                    venue="ctrader",
                    params={"spread_bps": 1.5},
                )
            ],
        )
    )
    snapshot = MarketSnapshot(symbol="XAUUSD")
    calls: list[dict] = []

    async def fake_snapshot(*args, **kwargs):
        return snapshot

    async def fake_runtime(symbol, config, **kwargs):
        calls.append({"symbol": symbol, "snapshot": kwargs.get("snapshot")})
        return AgentCycleResult(
            symbol=symbol,
            proposals=[],
            summary="dry_run",
            action_taken=False,
        )

    monkeypatch.setattr("backend.api.router.build_market_snapshot_async", fake_snapshot)
    monkeypatch.setattr("backend.api.router.run_multi_agent_cycle_async", fake_runtime)
    monkeypatch.setattr(
        "backend.api.router.engine._multi_agent_equity_context",
        lambda config: (100_000.0, []),
    )
    monkeypatch.setattr(
        "backend.api.router.engine._multi_agent_positions",
        lambda: [],
    )
    monkeypatch.setattr(
        "backend.api.router.engine._multi_agent_open_position",
        lambda symbol: None,
    )

    from backend.app import app

    with TestClient(app) as client:
        response = client.post(
            "/api/agents/run-once",
            json={"symbol": "XAUUSD", "execute": False},
        )

    assert response.status_code == 200
    payload = response.json()
    assert payload["execute"] is False
    assert payload["result"]["summary"] == "dry_run"
    assert calls == [{"symbol": "XAUUSD", "snapshot": snapshot}]
