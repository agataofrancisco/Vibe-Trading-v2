"""
Backtest execution script using the quant evaluation module.
Generates synthetic OHLCV data and runs walk-forward backtest with ablation groups A-H.
"""

from datetime import UTC, datetime, timedelta

import calendar  # noqa: F401  # Import stdlib calendar before pandas to avoid backend/calendar.py shadowing
import numpy as np
import pandas as pd

from backend.agents.global_replay import GlobalReplayEngine
from backend.agents.quant_evaluation import (
    AblationGroup,
    QuantEvaluator,
    WalkForwardConfig,
)
from backend.domain.models import EngineConfig


def _make_df(n: int = 500, start: str = "2026-01-05 09:00:00", tf_minutes: int = 15) -> pd.DataFrame:
    """Build synthetic OHLCV data with a slight upward trend + noise."""
    rng = np.random.default_rng(42)
    idx = pd.date_range(start=start, periods=n, freq=f"{tf_minutes}min", tz="UTC")
    trend = np.linspace(100, 110, n)
    noise = rng.normal(0, 0.5, n)
    close = trend + noise
    return pd.DataFrame(
        {
            "open": close - 0.05,
            "high": close + 0.10,
            "low": close - 0.10,
            "close": close,
            "volume": [1000.0] * n,
        },
        index=idx,
    )


def _make_cost_model():
    class CostModel:
        spread_bps = 1.0
        commission_bps = 0.1
        slippage_bps = 0.1

        @property
        def total_bps(self) -> float:
            return self.spread_bps + 2 * self.commission_bps + 2 * self.slippage_bps

        def cost_r(self, entry: float, risk_distance: float) -> float:
            if risk_distance <= 0:
                return 0.0
            return (abs(entry) * self.total_bps / 10_000.0) / risk_distance

        def to_dict(self):
            return {
                "spread_bps": self.spread_bps,
                "commission_bps": self.commission_bps,
                "slippage_bps": self.slippage_bps,
                "total_bps": self.total_bps,
            }

    return CostModel()


def run_backtest():
    print("=" * 60)
    print("BACKTEST EXECUTION - Global Replay + Quant Evaluation")
    print("=" * 60)

    config = EngineConfig(
        symbol="XAUUSD",
        timeframe="M15",
        risk_per_trade_pct=1.0,
        max_drawdown_from_hwm_pct=15.0,
        daily_loss_limit_pct=5.0,
        kill_switch=False,
        agent_enabled={"scalper": True, "day_trader": True, "swing": True},
        agent_min_quality={"scalper": 50.0, "day_trader": 50.0, "swing": 50.0},
        agent_min_confidence={"scalper": 0.50, "day_trader": 0.50, "swing": 0.50},
        agent_risk_budget_pct={"scalper": 1.0, "day_trader": 1.0, "swing": 1.0},
        agent_daily_risk_budget_pct={"scalper": 1.0, "day_trader": 1.0, "swing": 1.0},
        agent_max_trades_per_day={"scalper": 10, "day_trader": 5, "swing": 3},
        agent_max_concurrent={"scalper": 1, "day_trader": 1, "swing": 1},
        agent_max_consecutive_losses={"scalper": 5, "day_trader": 5, "swing": 5},
        max_open_positions=10,
        max_positions_per_symbol=1,
        max_total_exposure_pct=10.0,
        max_correlated_exposure_pct=5.0,
        correlation_groups={},
        jev_mode="deterministic",
        jev_min_probability=0.40,
        jev_learning_min_probability=0.40,
        jev_cold_start_enabled=True,
        spread_bps=1.0,
        commission_bps=0.1,
        slippage_bps=0.1,
        multi_agent_enabled=False,
    )

    # Build synthetic data for one symbol
    data = {
        "XAUUSD": {"M15": _make_df(n=500, start="2026-01-05 09:00:00")},
    }

    print(f"\nData loaded: XAUUSD M15, {len(data['XAUUSD']['M15'])} bars")
    print(f"Period: {data['XAUUSD']['M15'].index[0]} to {data['XAUUSD']['M15'].index[-1]}")
    print(f"Starting equity: ${config.jev_min_probability and 10_000:.2f}")
    print(f"Cost model: spread=1.0bps, commission=0.1bps, slippage=0.1bps")

    # Run global replay directly
    print("\n--- Running Global Replay Engine ---")
    engine = GlobalReplayEngine(
        symbols=["XAUUSD"],
        timeframes=["M15"],
        config=config,
        cost_model=_make_cost_model(),
        starting_equity=10_000.0,
        lookback_bars=100,
    )
    engine.load_data(data)
    result = engine.run()

    print(f"\nReplay Results:")
    print(f"  Events processed: {result['event_count']}")
    m = result['metrics']
    print(f"  Trades resolved: {m.get('trades', 0)}")
    print(f"  Wins: {m.get('wins', 0)}")
    print(f"  Losses: {m.get('losses', 0)}")
    print(f"  Win rate: {m.get('win_rate', 0) * 100:.1f}%")
    print(f"  Expectancy per trade: {m.get('expectancy_r', 0):.3f}R")
    print(f"  Net R total: {m.get('net_r_total', 0):.3f}R")
    print(f"  Gross R total: {m.get('gross_r_total', 0):.3f}R")
    print(f"  Cost R total: {m.get('cost_r_total', 0):.3f}R")
    print(f"  Profit factor: {m.get('profit_factor', 'N/A')}")
    print(f"  Max drawdown: {m.get('max_drawdown_r', 0):.2f}R")
    print(f"  Unresolved positions: {m.get('unresolved', 0)}")
    print(f"  Symbols traded: {m.get('symbols_traded', [])}")

    # Run full quant evaluation with ablation
    print("\n--- Running Quant Evaluation (Walk-Forward + Ablation A-H) ---")
    evaluator = QuantEvaluator(
        config=config,
        data_loader=lambda symbol, tf: data[symbol][tf],
        symbols=["XAUUSD"],
        timeframes=["M15"],
        cost_model=_make_cost_model(),
        starting_equity=10_000.0,
        wf_config=WalkForwardConfig(
            train_pct=0.70,
            validation_pct=0.15,
            holdout_pct=0.15,
            purge_bars=5,
            embargo_bars=5,
            min_train_bars=50,
            min_test_bars=20,
            folds=2,
        ),
        min_sample_size=50,
        max_drawdown_tolerance_pct=15.0,
        profit_factor_min=1.2,
    )

    eval_result = evaluator.evaluate(data)

    print(f"\nEvaluation Results by Group:")
    for group_id, group_result in eval_result["groups"].items():
        agg = group_result["aggregate"]
        print(f"  Group {group_id} ({group_result['name']}):")
        print(f"    Folds: {agg.get('folds', 0)}")
        print(f"  Holdout: {group_result.get('holdout_result', {})}")

    verdict = eval_result["verdict"]
    print(f"\n--- Profitability Verdict ---")
    print(f"  Quantitatively validated: {verdict['quantitatively_validated']}")
    print(f"  Reason: {verdict['reason']}")
    print(f"  Holdout trades: {verdict['holdout_trades']}")
    print(f"  Holdout expectancy: {verdict['holdout_expectancy_r']:.3f}R")
    print(f"  Holdout profit factor: {verdict['holdout_profit_factor']}")
    print(f"  Holdout max drawdown: {verdict['holdout_max_drawdown_r']:.2f}R")
    print(f"  Baseline net R: {verdict['baseline_net_r']:.3f}")
    print(f"  Hybrid net R: {verdict['hybrid_net_r']:.3f}")

    print(f"\n--- Criteria ---")
    for c in verdict["criteria"]:
        status = "PASS" if c["passed"] else "FAIL"
        print(f"  [{status}] {c['name']}: {c.get('value', 'N/A')} (threshold: {c['threshold']})")

    print(f"\nManifest:")
    m = eval_result["manifest"]
    print(f"  Commit: {m['commit']}")
    print(f"  Data hash: {m['data_hash']}")
    print(f"  Generated at: {m['generated_at']}")
    print(f"  Bars: {m['n_bars']}")

    print("\n" + "=" * 60)
    print("BACKTEST COMPLETE")
    print("=" * 60)

    return eval_result


if __name__ == "__main__":
    run_backtest()
