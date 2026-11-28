from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from typing import Any, Mapping

from backend.core.clock import Clock, resolve_clock
from backend.agents.performance import AgentMetrics
from backend.domain.agent_models import (
    GlobalRiskDecision,
    JevVerdict,
    OrchestratorDecision,
    TradeProposal,
)
from backend.storage.db import get_db


def _utcnow() -> datetime:
    return resolve_clock(None).now()


def _iso(value: datetime | None) -> str:
    return (value or _utcnow()).isoformat()


def _json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, default=str)


def _decode_json(value: str | None, default: Any) -> Any:
    if not value:
        return default
    try:
        return json.loads(value)
    except Exception:
        return default


def _proposal_row(row: Any) -> dict[str, Any]:
    payload = dict(row)
    payload["features"] = _decode_json(payload.get("features_json"), {})
    payload["context"] = _decode_json(payload.get("context_json"), {})
    payload["verdict"] = _decode_json(payload.get("verdict_json"), None)
    return payload


def create_agent_proposal(
    proposal: TradeProposal,
    verdict: JevVerdict | None = None,
    *,
    status: str = "proposed",
    rejection_reason: str | None = None,
) -> None:
    created_at = _iso(proposal.created_at)
    features_json = _json(proposal.features.model_dump(mode="json"))
    context_json = _json(proposal.context)
    verdict_json = _json(verdict.model_dump(mode="json")) if verdict is not None else None
    with get_db() as db:
        db.execute(
            """
            INSERT INTO agent_proposals(
                proposal_id, created_at, symbol, agent, timeframe, direction,
                entry, stop_loss, take_profit, rr, confidence, quality_score,
                jev_probability, jev_confidence, jev_source, verdict_json,
                features_json, context_json, status, rejection_reason
            )
            VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(proposal_id) DO UPDATE SET
                status = CASE
                    WHEN agent_proposals.status IN ('executed', 'closed')
                    THEN agent_proposals.status
                    ELSE excluded.status
                END,
                rejection_reason = CASE
                    WHEN agent_proposals.status IN ('executed', 'closed')
                    THEN agent_proposals.rejection_reason
                    ELSE excluded.rejection_reason
                END,
                jev_probability = COALESCE(excluded.jev_probability, agent_proposals.jev_probability),
                jev_confidence = COALESCE(excluded.jev_confidence, agent_proposals.jev_confidence),
                jev_source = COALESCE(excluded.jev_source, agent_proposals.jev_source),
                verdict_json = COALESCE(excluded.verdict_json, agent_proposals.verdict_json)
            """,
            (
                proposal.proposal_id,
                created_at,
                proposal.symbol,
                proposal.agent,
                proposal.timeframe,
                proposal.direction,
                proposal.entry,
                proposal.stop_loss,
                proposal.take_profit,
                proposal.rr,
                proposal.confidence,
                proposal.quality_score,
                verdict.probability if verdict is not None else None,
                verdict.confidence if verdict is not None else None,
                verdict.source if verdict is not None else None,
                verdict_json,
                features_json,
                context_json,
                status,
                rejection_reason,
            ),
        )
        db.commit()


def get_agent_proposal(proposal_id: str) -> dict[str, Any] | None:
    with get_db() as db:
        row = db.execute(
            "SELECT * FROM agent_proposals WHERE proposal_id = ?",
            (proposal_id,),
        ).fetchone()
    return _proposal_row(row) if row is not None else None


def list_agent_proposals(
    *,
    symbol: str | None = None,
    agent: str | None = None,
    limit: int = 100,
) -> list[dict[str, Any]]:
    clauses: list[str] = []
    params: list[Any] = []
    if symbol:
        clauses.append("symbol = ?")
        params.append(symbol.strip().upper())
    if agent:
        clauses.append("agent = ?")
        params.append(agent.strip().lower())
    where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    capped = max(1, min(int(limit), 1000))
    params.append(capped)
    with get_db() as db:
        rows = db.execute(
            f"""
            SELECT * FROM agent_proposals
            {where}
            ORDER BY created_at DESC, id DESC
            LIMIT ?
            """,
            tuple(params),
        ).fetchall()
    return [_proposal_row(row) for row in rows]


def update_agent_proposal_status(
    proposal_id: str,
    status: str,
    *,
    rejection_reason: str | None = None,
) -> None:
    with get_db() as db:
        db.execute(
            """
            UPDATE agent_proposals
            SET status = ?, rejection_reason = ?
            WHERE proposal_id = ?
            """,
            (status, rejection_reason, proposal_id),
        )
        db.commit()


def create_agent_decision(
    decision: OrchestratorDecision,
    risk: GlobalRiskDecision | None = None,
    *,
    execution_intent_id: int | None = None,
) -> int:
    action = "reject"
    size_multiplier = 1.0
    if risk is not None:
        action = str(risk.details.get("action") or ("approve" if risk.approved else "reject"))
        size_multiplier = float(risk.size_multiplier)
    elif decision.selected is not None:
        action = "select"

    reasons_json = _json(
        {
            "decision_id": decision.decision_id,
            "reasons": decision.reasons,
            "rejected": decision.rejected,
            "conflict": decision.conflict,
            "priority": decision.priority,
        }
    )
    risk_json = _json(risk.model_dump(mode="json") if risk is not None else {})
    with get_db() as db:
        cur = db.execute(
            """
            INSERT INTO agent_decisions(
                created_at, symbol, selected_proposal_id, action,
                size_multiplier, reasons_json, risk_json, execution_intent_id
            )
            VALUES(?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                _iso(decision.created_at),
                decision.symbol,
                decision.selected.proposal_id if decision.selected is not None else None,
                action,
                size_multiplier,
                reasons_json,
                risk_json,
                execution_intent_id,
            ),
        )
        db.commit()
        return int(cur.lastrowid)


def list_agent_decisions(
    *,
    symbol: str | None = None,
    limit: int = 100,
) -> list[dict[str, Any]]:
    params: list[Any] = []
    where = ""
    if symbol:
        where = "WHERE symbol = ?"
        params.append(symbol.strip().upper())
    capped = max(1, min(int(limit), 1000))
    params.append(capped)
    with get_db() as db:
        rows = db.execute(
            f"""
            SELECT * FROM agent_decisions
            {where}
            ORDER BY created_at DESC, id DESC
            LIMIT ?
            """,
            tuple(params),
        ).fetchall()
    payload: list[dict[str, Any]] = []
    for row in rows:
        item = dict(row)
        item["reasons"] = _decode_json(item.get("reasons_json"), {})
        item["risk"] = _decode_json(item.get("risk_json"), {})
        reasons = item["reasons"] if isinstance(item["reasons"], dict) else {}
        item["decision_id"] = reasons.get("decision_id")
        item["priority"] = reasons.get("priority")
        item["conflict"] = reasons.get("conflict")
        payload.append(item)
    return payload


def get_agent_daily_risk_used(
    *,
    recorded_at: datetime | None = None,
) -> dict[str, float]:
    """Return risk reserved by executed multi-agent entries on the UTC day.

    The value is the initial, stop-defined risk recorded at decision time.  It
    deliberately excludes selected proposals that never reached execution, so
    a broker rejection cannot consume the day's risk budget.
    """

    now = recorded_at or _utcnow()
    day_start = now.replace(hour=0, minute=0, second=0, microsecond=0).isoformat()
    with get_db() as db:
        rows = db.execute(
            """
            SELECT proposal.agent, decision.risk_json
            FROM agent_decisions AS decision
            JOIN agent_proposals AS proposal
              ON proposal.proposal_id = decision.selected_proposal_id
            WHERE proposal.status IN ('executed', 'closed')
              AND decision.created_at >= ?
            """,
            (day_start,),
        ).fetchall()

    used: dict[str, float] = {}
    for row in rows:
        risk = _decode_json(row["risk_json"], {})
        details = risk.get("details", {}) if isinstance(risk, dict) else {}
        try:
            amount = max(0.0, float(details.get("final_risk", 0.0)))
        except (TypeError, ValueError):
            amount = 0.0
        agent = str(row["agent"] or "").strip().lower()
        if agent:
            used[agent] = used.get(agent, 0.0) + amount
    return used


def record_equity_snapshot(
    account_id: int,
    equity: float,
    *,
    balance: float | None = None,
    recorded_at: datetime | None = None,
) -> int:
    if int(account_id) <= 0:
        raise ValueError("account_id must be positive.")
    if float(equity) <= 0:
        raise ValueError("equity must be positive.")
    with get_db() as db:
        cur = db.execute(
            """
            INSERT INTO account_equity_snapshots(account_id, equity, balance, recorded_at)
            VALUES(?, ?, ?, ?)
            """,
            (int(account_id), float(equity), balance, _iso(recorded_at)),
        )
        db.commit()
        return int(cur.lastrowid)


def list_equity_snapshots(
    account_id: int,
    *,
    limit: int = 100,
) -> list[dict[str, Any]]:
    capped = max(1, min(int(limit), 5000))
    with get_db() as db:
        rows = db.execute(
            """
            SELECT * FROM account_equity_snapshots
            WHERE account_id = ?
            ORDER BY recorded_at DESC, id DESC
            LIMIT ?
            """,
            (int(account_id), capped),
        ).fetchall()
    return [dict(row) for row in rows]


def get_high_water_mark(account_id: int) -> float | None:
    with get_db() as db:
        row = db.execute(
            "SELECT MAX(equity) AS hwm FROM account_equity_snapshots WHERE account_id = ?",
            (int(account_id),),
        ).fetchone()
    if row is None or row["hwm"] is None:
        return None
    return float(row["hwm"])


def upsert_agent_performance(
    day: str,
    agent: str,
    metrics: AgentMetrics | Mapping[str, Any],
) -> None:
    payload = metrics.to_dict() if isinstance(metrics, AgentMetrics) else dict(metrics)
    profit_factor = payload.get("profit_factor")
    with get_db() as db:
        db.execute(
            """
            INSERT INTO agent_performance_daily(
                day, agent, trades, wins, losses, win_rate,
                gross_profit_r, gross_loss_r, expectancy_r, profit_factor,
                max_drawdown_r, avg_hold_minutes, slippage_bps, brier_score,
                updated_at
            )
            VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(day, agent) DO UPDATE SET
                trades = excluded.trades,
                wins = excluded.wins,
                losses = excluded.losses,
                win_rate = excluded.win_rate,
                gross_profit_r = excluded.gross_profit_r,
                gross_loss_r = excluded.gross_loss_r,
                expectancy_r = excluded.expectancy_r,
                profit_factor = excluded.profit_factor,
                max_drawdown_r = excluded.max_drawdown_r,
                avg_hold_minutes = excluded.avg_hold_minutes,
                slippage_bps = excluded.slippage_bps,
                brier_score = excluded.brier_score,
                updated_at = excluded.updated_at
            """,
            (
                str(day),
                str(agent).strip().lower(),
                int(payload.get("trades", 0)),
                int(payload.get("wins", 0)),
                int(payload.get("losses", 0)),
                float(payload.get("win_rate", 0.0)),
                float(payload.get("gross_profit_r", 0.0)),
                float(payload.get("gross_loss_r", 0.0)),
                float(payload.get("expectancy_r", 0.0)),
                float(profit_factor) if profit_factor is not None else 0.0,
                float(payload.get("max_drawdown_r", 0.0)),
                float(payload.get("avg_hold_minutes", 0.0)),
                float(payload.get("slippage_bps", 0.0)),
                payload.get("brier_score"),
                _utcnow().isoformat(),
            ),
        )
        db.commit()


def get_agent_performance(
    *,
    agent: str | None = None,
    days: int = 30,
) -> list[dict[str, Any]]:
    since = (_utcnow().date() - timedelta(days=max(0, int(days)))).isoformat()
    params: list[Any] = [since]
    where = "WHERE day >= ?"
    if agent:
        where += " AND agent = ?"
        params.append(agent.strip().lower())
    with get_db() as db:
        rows = db.execute(
            f"""
            SELECT * FROM agent_performance_daily
            {where}
            ORDER BY day DESC, agent ASC
            """,
            tuple(params),
        ).fetchall()
    return [dict(row) for row in rows]
