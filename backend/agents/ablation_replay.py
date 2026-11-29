"""Ablation arms A–H replayed through the real agent pipeline (single-replay-kernel).

Every arm runs the same agents, snapshots, costs and risk policy through
:func:`backend.agents.agent_replay.run_agent_replay`; only the intelligence
layer changes:

* ``A`` — agents only: the Jev probability gate is opened (thresholds 0), so the
  orchestrator and Risk Gate decide on agent quality/confidence alone;
* ``B`` — agents + the local deterministic Jev scorer (production thresholds);
* ``C``–``H`` — need external models (Jev LLM, DeepSeek, Qwen, reasoning). Without
  a configured client for every one of them the arm is **BLOCKED**: it is not
  replayed and never reported as if it had run.
"""

from __future__ import annotations

from typing import Any, Iterable, Mapping

import pandas as pd

from backend.agents.agent_replay import closed_trade_dicts, run_agent_replay
from backend.agents.base import BaseAgent
from backend.agents.replay_state import CostModel
from backend.domain.models import EngineConfig

EXTERNAL_COMPONENTS = ("jev", "deepseek", "qwen", "reasoning")


def blocked_reason(components: Iterable[str], ai_clients: Mapping[str, Any] | None) -> str | None:
    missing = [c for c in components if c in EXTERNAL_COMPONENTS and not (ai_clients or {}).get(c)]
    if missing:
        return f"no client configured for {', '.join(missing)} (record cassettes or pass ai_clients)"
    return None


def group_config(base: EngineConfig, components: Iterable[str]) -> EngineConfig:
    components = tuple(components)
    if "local" not in components and "jev" not in components:
        # Arm A: no scorer gate at all.
        return base.model_copy(update={"jev_min_probability": 0.0, "jev_learning_min_probability": 0.0})
    return base


def run_group_replay(
    data: Mapping[str, Mapping[str, pd.DataFrame]],
    *,
    components: Iterable[str],
    config: EngineConfig,
    agents: Iterable[BaseAgent],
    cost_model: CostModel | None,
    starting_equity: float,
    primary_timeframe: str | None,
    warmup_bars: int,
    lookback: int,
    ai_clients: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Replay one runnable arm; returns ``{"metrics", "closed_trades"}``."""
    components = tuple(components)
    clients = ai_clients or {}
    external = any(c in EXTERNAL_COMPONENTS for c in components)
    result = run_agent_replay(
        data,
        config=group_config(config, components),
        agents=list(agents),
        cost_model=cost_model,
        starting_equity=starting_equity,
        primary_timeframe=primary_timeframe,
        jev_mode="hybrid" if external else "deterministic",
        jev_client=clients.get("jev"),
        analyst_client=clients.get("deepseek") or clients.get("qwen"),
        lookback=lookback,
        warmup_bars=warmup_bars,
    )
    return {"metrics": dict(result.metrics), "closed_trades": closed_trade_dicts(result)}
