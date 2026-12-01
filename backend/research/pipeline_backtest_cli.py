"""CLI helpers for ``scripts/backtest_multi_agent_pipeline.py``.

Kept in the backend package so the parser, the model-client tracing and the
paired-arm summary are importable and testable without a cTrader session.
"""

from __future__ import annotations

import argparse
from dataclasses import replace
from pathlib import Path
from typing import Any

from backend.agents.veto_policy import VETO_POLICIES


def build_parser(description: str | None = None) -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=description)
    add = parser.add_argument
    add("--symbols", default="XAUUSD,EURUSD,GBPUSD",
        help="Comma-separated symbols (default: XAUUSD,EURUSD,GBPUSD).")
    add("--agents", default="day_trader,swing",
        help="Comma-separated agents (default: day_trader,swing).")
    add("--primary", default=None,
        help="Primary clock timeframe (default: finest enabled agent timeframe).")
    add("--step", type=int, default=None,
        help="Evaluation cadence in primary bars (default: per-timeframe plan).")
    add("--folds", type=int, default=3, help="Forward test folds.")
    add("--bars", type=int, default=None,
        help="Base bars for M1..H4 (default: per-timeframe plan).")
    add("--data-dir", type=Path, default=None,
        help="Use cached <SYMBOL>_<TIMEFRAME>.csv files instead of fetching cTrader history.")
    add("--jev-mode", default="deterministic", choices=("deterministic", "hybrid", "llm"),
        help="Jev mode (default: deterministic, no network/cost).")
    add("--analyst", action="store_true",
        help="Enable the advisory DeepSeek analyst in hybrid mode.")
    add("--jev-min-probability", type=float, default=None,
        help="Jev probability threshold (default: uses config default 0.40 cold-start).")
    add("--jev-veto-policy", default="absolute", choices=VETO_POLICIES,
        help="absolute: any Jev reject vetoes; confidence_gated: only reject_p>=0.70 vetoes.")
    add("--model-min-quality", type=float, default=None,
        help="Override Jev/analyst prefilter for proposals without a setup gate (0..100).")
    add("--spread-bps", type=float, default=None,
        help="Override the spread assumption for every symbol.")
    add("--commission-bps", type=float, default=None,
        help="Override the per-side commission assumption for every symbol.")
    add("--slippage-bps", type=float, default=None,
        help="Override the per-side slippage assumption for every symbol.")
    add("--enforce-kill-switch", action="store_true",
        help="Apply the real 8%% drawdown / 2%% daily-loss kill switch.")
    add("--loss-streak-limit", type=int, default=None,
        help="Override agent_max_consecutive_losses for the selected agents. "
             "Use 0 to disable the hard loss-streak pause (operator-review proxy).")
    add("--starting-equity", type=float, default=100_000.0,
        help="Starting equity for currency PnL (default: 100000).")
    add("--broker-reality", action="store_true",
        help="Require verified cTrader volume limits, valuation and account leverage.")
    add("--output", type=Path, default=Path("docs/research/multi_agent_pipeline_walk_forward.json"),
        help="JSON output path. Use '-' to skip writing.")
    add("--family", default=None,
        help="Trial-ledger family (default: exploratory:pipeline:<agents>:<primary>).")
    add("--day-trader-pattern", choices=("triangle", "hammer", "triple_top"), default=None,
        help="Isolate one confirmed day-trader pattern for causal comparison.")
    add("--max-cost-r", type=float, default=None,
        help="Skip isolated setups whose round-trip cost exceeds this many R (triangle-costgate-v1: 0.10).")
    add("--keep-position-caps", action="store_true",
        help="Keep production position caps and loss-streak pause (default: research run without them).")
    return parser


UNCAPPED = 10_000


def remove_position_caps(config: Any, agents: list[str]) -> dict[str, Any]:
    """Research profile: no position caps and no loss-streak pause.

    Removes the count caps (total, per symbol, per agent) and lifts the agent
    open-risk budget so it no longer acts as a hidden count cap.  Per-trade
    risk is pinned to the production per-trade value, and the % exposure
    limits (total and correlated) stay in force as the safety brake.
    Backtest/replay only: the live engine keeps its EngineConfig defaults.
    """

    trade_risk = dict(config.agent_trade_risk_pct or {})
    for agent in agents:
        trade_risk.setdefault(agent, float(config.agent_risk_budget_pct.get(agent, 0.0)))
    config.agent_trade_risk_pct = trade_risk
    config.max_open_positions = UNCAPPED
    config.max_positions_per_symbol = UNCAPPED
    config.agent_max_concurrent = {**config.agent_max_concurrent, **{a: UNCAPPED for a in agents}}
    config.agent_risk_budget_pct = {**config.agent_risk_budget_pct, **{a: 100.0 for a in agents}}
    # The loss-streak pause hides every proposal after N losses in a row, so the
    # research run would not measure them. 0 = off; --loss-streak-limit overrides.
    config.agent_max_consecutive_losses = {
        **config.agent_max_consecutive_losses, **{a: 0 for a in agents}
    }
    return {
        "position_caps": "removed",
        "loss_streak_pause": "off",
        "trade_risk_pct": {a: trade_risk[a] for a in agents},
        "max_total_exposure_pct": config.max_total_exposure_pct,
        "max_correlated_exposure_pct": config.max_correlated_exposure_pct,
    }


def build_model_clients(args: Any) -> tuple[Any, Any, dict[str, Any], str | None]:
    """Create traced Jev/DeepSeek clients; returns (jev, analyst, usage, error)."""

    usage: dict[str, Any] = {
        "jev": {"attempts": 0, "verdicts": 0, "fallback_reasons": {}},
        "deepseek": {"attempts": 0, "verdicts": 0, "fallback_reasons": {}},
    }

    def trace_client(client: Any, name: str) -> Any:
        evaluate = client.evaluate

        def traced_evaluate(*call_args: Any, **kwargs: Any) -> Any:
            usage[name]["attempts"] += 1
            verdict = evaluate(*call_args, **kwargs)
            if verdict is not None:
                usage[name]["verdicts"] += 1
            else:
                reason = str(getattr(client, "last_error", None) or "no_verdict")
                reasons = usage[name]["fallback_reasons"]
                reasons[reason] = reasons.get(reason, 0) + 1
            return verdict

        client.evaluate = traced_evaluate
        return client

    if args.jev_mode == "deterministic":
        return None, None, usage, None
    from backend.agents.jev_llm import JevClient, JevSettings

    jev_settings = JevSettings.from_env()
    if args.model_min_quality is not None:
        jev_settings = replace(jev_settings, min_quality=args.model_min_quality)
    jev_client = trace_client(JevClient(jev_settings), "jev")
    if not args.analyst:
        return jev_client, None, usage, None
    from backend.agents.llm_analyst import AnalystClient, AnalystSettings

    settings = AnalystSettings.from_env()
    if args.model_min_quality is not None:
        settings = replace(settings, min_quality=args.model_min_quality)
    if not settings.enabled:
        return jev_client, None, usage, "Analyst requested but disabled by environment."
    return jev_client, trace_client(AnalystClient(settings), "deepseek"), usage, None


def arms_table(result: dict[str, Any]) -> str:
    """Paired A/B/C counterfactual comparison over the same proposals."""

    arms = result.get("model_arms") or {}
    if not arms.get("proposals"):
        return ""
    rows = [f"{'arm':<28}{'trades':>7}{'net R':>9}{'exp R':>8}{'win%':>7}{'PF':>7}{'maxDD R':>9}"]
    for name in ("A_deterministic", "B_jev", "C_jev_deepseek", "jev_filtered_out"):
        for key in (name, f"{name}_no_overlap"):
            metrics = arms.get(key)
            if not metrics:
                continue
            win = "n/a" if metrics["win_rate"] is None else f"{metrics['win_rate'] * 100:.0f}"
            pf = "n/a" if metrics["profit_factor"] is None else f"{metrics['profit_factor']:.2f}"
            rows.append(
                f"{key:<28}{metrics['trades']:>7}{metrics['net_r']:>9.2f}"
                f"{metrics['expectancy_r']:>8.2f}{win:>7}{pf:>7}{metrics['max_drawdown_r']:>9.2f}"
            )
    stages = (result.get("metrics") or {}).get("decision_stages") or {}
    rows.append("stages: " + ", ".join(f"{k}={v}" for k, v in sorted(stages.items())))
    return "\n".join(rows)


__all__ = ["arms_table", "build_model_clients", "build_parser"]
