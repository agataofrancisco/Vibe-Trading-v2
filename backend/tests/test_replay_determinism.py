"""Same events + same config => byte-identical replay (injected-clock-causal-access).

Runs the REAL agents (scalper, day_trader, swing), Jev (deterministic), the
orchestrator and the Risk Gate through the global replay twice, with the wall
clock moving in between. Any hidden dependency on system time (or on unseeded
randomness) in the decision path shows up as a difference.
"""

from __future__ import annotations

import json
import time
from datetime import datetime

import numpy as np
import pandas as pd

from backend.agents.global_replay import GlobalReplayEngine
from backend.agents.replay_pipeline import ReplayPipelineDriver
from backend.agents.replay_state import CostModel
from backend.agents.runtime import default_agents
from backend.core.clock import ReplayClock
from backend.domain.models import EngineConfig


def _m1(n: int, seed: int) -> pd.DataFrame:
    rng = np.random.default_rng(seed)
    close = 2400 + np.cumsum(rng.normal(0, 0.6, n))
    open_ = np.concatenate([[close[0]], close[:-1]])
    high = np.maximum(open_, close) + rng.uniform(0.05, 0.8, n)
    low = np.minimum(open_, close) - rng.uniform(0.05, 0.8, n)
    index = pd.date_range(datetime(2026, 10, 26), periods=n, freq="1min")
    volume = rng.integers(50, 500, n).astype(float)
    return pd.DataFrame({"open": open_, "high": high, "low": low, "close": close, "volume": volume}, index=index)


def _resample(df: pd.DataFrame, rule: str) -> pd.DataFrame:
    spec = {"open": "first", "high": "max", "low": "min", "close": "last", "volume": "sum"}
    return df.resample(rule, label="left", closed="left").agg(spec).dropna()


def _data() -> dict[str, pd.DataFrame]:
    base = _m1(60 * 24 * 5, seed=5)
    rules = {"M5": "5min", "M15": "15min", "H1": "1h", "H4": "4h", "D1": "1D"}
    return {"M1": base, **{tf: _resample(base, rule) for tf, rule in rules.items()}}


def _run(data: dict[str, pd.DataFrame]) -> tuple[str, ReplayClock]:
    config = EngineConfig(kill_switch=False, multi_agent_enabled=True)
    engine = GlobalReplayEngine(
        symbols=("XAUUSD",), timeframes=tuple(data), config=config, cost_model=None, lookback_bars=300
    )
    engine.load_data({"XAUUSD": data})
    clock = ReplayClock()
    driver = ReplayPipelineDriver(
        engine=engine,
        agents=default_agents(),
        config=config,
        cost_model=CostModel(spread_bps=1.0),
        primary_timeframe="M15",
        lookback=300,
        clock=clock,
    )
    result = driver.run()
    payload = {
        "trades": [vars(t) for t in result.trades],
        "decisions": result.decisions,
        "cancelled": result.cancelled_intents,
        "metrics": result.metrics,
        "ending_equity": result.ending_equity,
    }
    return json.dumps(payload, default=str, sort_keys=True), clock


def test_replay_with_real_agents_is_deterministic():
    data = _data()
    first, clock = _run(data)
    time.sleep(0.05)  # the wall clock moves; the replay must not notice
    second, _ = _run(data)

    assert json.loads(first)["decisions"], "fixture should produce at least one decision"
    assert first == second
    # Replay time ends at the close of the last primary bar, not at wall-clock time.
    assert clock.now() == (data["M15"].index[-1] + pd.Timedelta(minutes=15)).to_pydatetime()


# Golden values of the single replay kernel on the fixture above (single-replay-kernel,
# "Golden parity before removal"). A change here is a behaviour change of the kernel:
# explain it in docs/production-readiness/replay-parity.md before updating the values.
GOLDEN_TRADES = [["prop_5ceff8d5b5b957957c257346", "2026-10-30T09:00:00", 2478.444771, "stop_loss", -1.222544]]


def test_kernel_golden_trades():
    from backend.agents.agent_replay import run_agent_replay

    result = run_agent_replay(
        {"XAUUSD": _data()},
        config=EngineConfig(kill_switch=False, multi_agent_enabled=True),
        agents=default_agents(),
        cost_model=CostModel(spread_bps=1.0),
        primary_timeframe="M15",
        lookback=300,
    )
    rows = [[t.proposal_id, t.opened_at.isoformat(), round(t.entry, 6), t.exit_reason, round(t.net_r, 6)]
            for t in result.trades]
    assert rows == GOLDEN_TRADES
