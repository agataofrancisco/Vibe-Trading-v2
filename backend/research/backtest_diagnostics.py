"""Human-readable replay diagnostics with realized and open P&L kept separate."""

from __future__ import annotations

from collections import Counter
from typing import Any, Mapping


def trace_agents(agents: list[Any], proposal_counts: dict[str, int]) -> list[Any]:
    """Count submitted proposals without changing agent decisions."""
    for agent in agents:
        original = agent.propose
        key = agent.key

        def traced(context: Any, original: Any = original, key: str = key) -> Any:
            proposal = original(context)
            if proposal is not None:
                proposal_counts[key] = proposal_counts.get(key, 0) + 1
            return proposal

        agent.propose = traced
    return agents


def summarize_replay(result: Any, proposal_counts: Mapping[str, int]) -> dict[str, Any]:
    closed = [trade for trade in result.trades if trade.closed_at is not None]
    selected = Counter(row["agent"] for row in result.decisions)
    risk_rejected = Counter(row["agent"] for row in result.decisions if not row["approved"])
    closed_by_agent = Counter(trade.agent for trade in closed)
    open_by_agent = Counter(row["agent"] for row in result.unresolved)
    rejection_reasons = Counter(
        reason for row in result.decisions if not row["approved"] for reason in row["reasons"]
    )
    cancelled_reasons = Counter(row["reason"] for row in result.cancelled_intents)
    agents = set(result.agents) | set(proposal_counts) | set(selected)
    return {
        "by_agent": {
            agent: {
                "proposals": proposal_counts.get(agent, 0),
                "selected": selected[agent],
                "risk_rejected": risk_rejected[agent],
                "closed_trades": closed_by_agent[agent],
                "open_at_end": open_by_agent[agent],
            }
            for agent in sorted(agents)
        },
        "risk_rejection_reasons": dict(rejection_reasons.most_common()),
        "cancelled_intent_reasons": dict(cancelled_reasons.most_common()),
        "unresolved_positions": result.unresolved,
    }


def summary_table(payload: Mapping[str, Any]) -> str:
    lines = [
        "cTrader historical replay; costs are modelled, not broker executions",
        "symbol   closed  net_R   realized_equity  open_MTM  marked_equity  risk_rej  unresolved",
        "-------  ------  ------  ---------------  --------  -------------  --------  ----------",
    ]
    for symbol, result in payload["results"].items():
        if "error" in result:
            lines.append(f"{symbol:<7}  ERROR: {result['error']}")
            continue
        metrics = result["metrics"]
        lines.append(
            f"{symbol:<7}  {metrics['trades']:>6}  {metrics['net_r_total']:>6.2f}  "
            f"{result['realized_equity']:>15.2f}  {metrics['mtm_pnl_currency']:>8.2f}  "
            f"{result['ending_equity']:>13.2f}  {result['stats']['risk_rejected']:>8}  "
            f"{result['stats']['unresolved']:>10}"
        )
    if payload.get("errors"):
        lines.append("Fetch/run errors:")
        lines.extend(f"  {key}: {error}" for key, error in payload["errors"].items())
    return "\n".join(lines)


def agent_table(result: Mapping[str, Any]) -> str:
    by_agent = result.get("diagnostics", {}).get("by_agent", {})
    return "\n".join(
        f"  {agent}: proposals={row['proposals']} selected={row['selected']} "
        f"risk_rejected={row['risk_rejected']} closed={row['closed_trades']} "
        f"open={row['open_at_end']}"
        for agent, row in by_agent.items()
    )
