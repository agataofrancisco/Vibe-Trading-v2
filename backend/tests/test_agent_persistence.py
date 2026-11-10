from __future__ import annotations

from datetime import UTC, datetime, timedelta

from backend.agents.base import build_proposal
from backend.domain.agent_models import (
    AgentFeatures,
    GlobalRiskDecision,
    JevVerdict,
    OrchestratorDecision,
)
from backend.storage.agent_repositories import (
    create_agent_decision,
    create_agent_proposal,
    get_agent_performance,
    get_agent_proposal,
    get_high_water_mark,
    list_agent_decisions,
    list_agent_proposals,
    list_equity_snapshots,
    record_equity_snapshot,
    update_agent_proposal_status,
    upsert_agent_performance,
)
from backend.storage.db import get_db, init_db


def _proposal(*, symbol: str = "XAUUSD", minute: int = 0):
    return build_proposal(
        agent="scalper",
        symbol=symbol,
        timeframe="M5",
        direction="long",
        entry=100.0,
        stop_loss=95.0,
        take_profit=115.0,
        confidence=0.8,
        quality_score=80.0,
        features=AgentFeatures(atr=1.2, ema_trend=1.0, structure="BOS"),
        bar_timestamp=datetime(2026, 1, 5, 8, minute),
        context={"source": "test"},
    )


def _verdict(proposal, *, probability: float = 0.8) -> JevVerdict:
    return JevVerdict(
        proposal_id=proposal.proposal_id,
        source="deterministic",
        probability=probability,
        confidence=0.7,
        recommendation="approve",
        size_multiplier=1.0,
    )


def test_init_db_creates_agent_tables_and_indices() -> None:
    init_db()
    with get_db() as db:
        tables = {
            row[0]
            for row in db.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table'"
            ).fetchall()
        }
        indexes = {
            row[0]
            for row in db.execute(
                "SELECT name FROM sqlite_master WHERE type = 'index'"
            ).fetchall()
        }

    assert {
        "agent_proposals",
        "agent_decisions",
        "agent_performance_daily",
        "account_equity_snapshots",
    }.issubset(tables)
    assert {
        "idx_agent_proposals_symbol_created",
        "idx_agent_proposals_agent_created",
        "idx_agent_proposals_status",
        "idx_agent_decisions_symbol_created",
        "idx_agent_performance_agent_day",
        "idx_equity_account_time",
    }.issubset(indexes)


def test_agent_proposal_create_read_unique_and_filter() -> None:
    proposal = _proposal()
    verdict = _verdict(proposal)

    create_agent_proposal(proposal, verdict)
    stored = get_agent_proposal(proposal.proposal_id)

    assert stored is not None
    assert stored["proposal_id"] == proposal.proposal_id
    assert stored["symbol"] == "XAUUSD"
    assert stored["agent"] == "scalper"
    assert stored["status"] == "proposed"
    assert stored["jev_probability"] == 0.8
    assert stored["features"]["atr"] == 1.2
    assert stored["context"] == {"source": "test"}

    create_agent_proposal(
        proposal,
        verdict,
        status="rejected",
        rejection_reason="jev_rejected",
    )
    updated = get_agent_proposal(proposal.proposal_id)
    assert updated is not None
    assert updated["status"] == "rejected"
    assert updated["rejection_reason"] == "jev_rejected"

    with get_db() as db:
        count = db.execute(
            "SELECT COUNT(*) AS count FROM agent_proposals WHERE proposal_id = ?",
            (proposal.proposal_id,),
        ).fetchone()["count"]
    assert count == 1

    other = _proposal(symbol="EURUSD", minute=1)
    create_agent_proposal(other, _verdict(other))
    assert len(list_agent_proposals(symbol="XAUUSD")) == 1
    assert len(list_agent_proposals(agent="scalper")) == 2
    assert len(list_agent_proposals(symbol="XAUUSD", agent="scalper")) == 1

    update_agent_proposal_status(proposal.proposal_id, "executed")
    executed = get_agent_proposal(proposal.proposal_id)
    assert executed is not None
    assert executed["status"] == "executed"


def test_agent_decision_persists_selection_rejections_and_risk() -> None:
    selected = _proposal(minute=0)
    rejected = _proposal(symbol="EURUSD", minute=1)

    decision = OrchestratorDecision(
        decision_id="dec_test",
        symbol="XAUUSD",
        selected=selected,
        rejected=[
            {
                "proposal_id": rejected.proposal_id,
                "agent": rejected.agent,
                "reasons": ["lower_priority"],
            }
        ],
        priority="scalper:M5",
        reasons=["eligible=1", "priority=scalper:M5"],
    )
    risk = GlobalRiskDecision(
        approved=True,
        size_multiplier=0.5,
        reasons=["reduce"],
        details={"action": "reduce"},
    )

    decision_id = create_agent_decision(decision, risk, execution_intent_id=42)
    assert decision_id > 0

    rows = list_agent_decisions(symbol="XAUUSD")
    assert len(rows) == 1
    row = rows[0]
    assert row["selected_proposal_id"] == selected.proposal_id
    assert row["action"] == "reduce"
    assert row["size_multiplier"] == 0.5
    assert row["execution_intent_id"] == 42
    assert row["reasons"]["priority"] == "scalper:M5"
    assert row["reasons"]["rejected"][0]["proposal_id"] == rejected.proposal_id
    assert row["risk"]["details"]["action"] == "reduce"


def test_equity_snapshots_and_high_water_mark() -> None:
    start = datetime(2026, 1, 5, 8, 0)
    record_equity_snapshot(101, 100_000.0, balance=100_000.0, recorded_at=start)
    record_equity_snapshot(
        101,
        110_000.0,
        balance=110_000.0,
        recorded_at=start + timedelta(minutes=5),
    )
    record_equity_snapshot(
        101,
        90_000.0,
        balance=90_000.0,
        recorded_at=start + timedelta(minutes=10),
    )

    assert get_high_water_mark(101) == 110_000.0
    assert get_high_water_mark(999) is None
    rows = list_equity_snapshots(101)
    assert [row["equity"] for row in rows] == [90_000.0, 110_000.0, 100_000.0]

    try:
        record_equity_snapshot(101, 0.0)
    except ValueError:
        pass
    else:
        raise AssertionError("non-positive equity should be rejected")


def test_agent_performance_upsert_and_read() -> None:
    day = datetime.now(UTC).date().isoformat()
    upsert_agent_performance(
        day,
        "scalper",
        {
            "trades": 3,
            "wins": 2,
            "losses": 1,
            "win_rate": 2 / 3,
            "gross_profit_r": 3.0,
            "gross_loss_r": 1.0,
            "expectancy_r": 2 / 3,
            "profit_factor": 3.0,
            "max_drawdown_r": 0.5,
            "avg_hold_minutes": 45.0,
            "slippage_bps": 1.5,
            "brier_score": 0.12,
        },
    )
    rows = get_agent_performance(agent="scalper")
    assert len(rows) == 1
    assert rows[0]["day"] == day
    assert rows[0]["trades"] == 3
    assert rows[0]["profit_factor"] == 3.0

    upsert_agent_performance(
        day,
        "scalper",
        {
            "trades": 4,
            "wins": 3,
            "losses": 1,
            "win_rate": 0.75,
            "gross_profit_r": 4.0,
            "gross_loss_r": 1.0,
            "expectancy_r": 0.75,
            "profit_factor": 4.0,
            "max_drawdown_r": 0.25,
            "avg_hold_minutes": 30.0,
            "slippage_bps": 2.0,
            "brier_score": None,
        },
    )
    rows = get_agent_performance(agent="scalper")
    assert len(rows) == 1
    assert rows[0]["trades"] == 4
    assert rows[0]["win_rate"] == 0.75
    assert rows[0]["brier_score"] is None
