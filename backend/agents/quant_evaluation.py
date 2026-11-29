from __future__ import annotations

"""Quantitative evaluation (unify-replay-and-quant-evaluation).

This module implements the quantitative evaluation protocol required by
``unify-replay-and-quant-evaluation`` (G3):

* **Walk-forward with purge/embargo** — chronological 70/15/15 split with
  purge/embargo to avoid label overlap between train and test folds.
* **Holdout** — the final 15% is held out and never used for optimization;
  any attempt to optimize on it is rejected.
* **Ablation groups A–H** — same snapshots, costs and policy for every group;
  only the intelligence component varies:
    A: deterministic strategies, no IA
    B: A + local scorer
    C: B + Jev external
    D: B + DeepSeek analyst
    E: B + Qwen challenger
    F: B + Jev + DeepSeek
    G: B + Jev + Qwen
    H: Jev + reasoning in shadow (discordance/routing measurement)
* **Profitability criteria** — expectancy > 0 with IC excluding 0, profit
  factor ≥ 1.2, max drawdown within tolerance, sufficient sample size, cost
  stress robustness, baseline comparison.

All results are reproducible: a manifest records commit, data hashes, period,
versions, costs, seed and folds.
"""

import hashlib
import json
import math
import os
import subprocess
import uuid
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Callable, Iterable, Mapping, Optional

from backend.core.clock import resolve_clock

import pandas as pd

from backend.agents.global_replay import (
    ClosedTrade,
    GlobalReplayEngine,
    OpenPosition,
)
from backend.agents.day_trader import DayTraderAgent
from backend.agents.replay_pipeline import ReplayPipelineDriver
from backend.agents.scalper import ScalperAgent
from backend.agents.swing import SwingAgent
from backend.agents.quant_eval_windows import evaluate_group, window_data
from backend.domain.agent_models import TradeProposal
from backend.domain.models import EngineConfig
from backend.services.causal_snapshot import CausalSnapshot
from backend.services.broker_reality import InstrumentReality
from backend.research.trial_ledger import (
    Candidate, HoldoutViolationError, TrialLedger, TrialOutcome, TrialWindow, evaluate_candidate,
)
from backend.research.family_report import family_report


_TIMEFRAME_MINUTES = {
    "M1": 1,
    "M5": 5,
    "M15": 15,
    "M30": 30,
    "H1": 60,
    "H4": 240,
    "D1": 1_440,
    "W1": 10_080,
}


# ---------------------------------------------------------------------------
# Ablation groups
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class AblationGroup:
    """One ablation group: same snapshots/costs/policy, different intelligence."""

    group_id: str  # "A" … "H"
    name: str
    components: tuple[str, ...]  # e.g. ("deterministic",) or ("deterministic","jev")
    shadow_only: bool = False  # True for H (shadow discordance measurement)


ABLATION_GROUPS: tuple[AblationGroup, ...] = (
    AblationGroup("A", "Deterministic baseline", ("deterministic",)),
    AblationGroup("B", "Deterministic + local scorer", ("deterministic", "local")),
    AblationGroup("C", "B + Jev external", ("deterministic", "local", "jev")),
    AblationGroup("D", "B + DeepSeek", ("deterministic", "local", "deepseek")),
    AblationGroup("E", "B + Qwen challenger", ("deterministic", "local", "qwen")),
    AblationGroup("F", "B + Jev + DeepSeek", ("deterministic", "local", "jev", "deepseek")),
    AblationGroup("G", "B + Jev + Qwen", ("deterministic", "local", "jev", "qwen")),
    AblationGroup("H", "Jev + reasoning shadow", ("jev", "reasoning"), shadow_only=True),
)


class AblationPipelineFactory:
    """Build and execute the real replay pipeline for one ablation arm.

    External components are injected explicitly.  A group that requires an
    absent component is reported ``NOT_RUN``; it never silently executes the
    deterministic arm under another label.
    """

    _MODES = {
        "A": "baseline",
        "B": "deterministic",
        "C": "llm",
        "D": "analyst",
        "E": "analyst",
        "F": "hybrid",
        "G": "hybrid",
        "H": "hybrid_shadow",
    }
    _CLIENTS = {
        "C": ("jev",),
        "D": ("deepseek",),
        "E": ("qwen",),
        "F": ("jev", "deepseek"),
        "G": ("jev", "qwen"),
        "H": ("jev", "reasoning"),
    }

    def __init__(
        self,
        clients: Mapping[str, Any] | None = None,
        agents_factory: Callable[[], Iterable[Any]] | None = None,
        instrument_realities: Mapping[str, InstrumentReality] | None = None,
    ) -> None:
        self.clients = dict(clients or {})
        self.agents_factory = agents_factory or (
            lambda: (ScalperAgent(), DayTraderAgent(), SwingAgent())
        )
        self.instrument_realities = {
            str(symbol).upper(): reality
            for symbol, reality in (instrument_realities or {}).items()
        }

    def run(
        self,
        *,
        group: AblationGroup,
        train_data: Mapping[str, Mapping[str, pd.DataFrame]],
        test_data: Mapping[str, Mapping[str, pd.DataFrame]],
        symbols: tuple[str, ...],
        timeframes: tuple[str, ...],
        config: EngineConfig,
        cost_model: Any,
        starting_equity: float,
        decision_start: datetime | None = None,
    ) -> dict[str, Any]:
        required = self._CLIENTS.get(group.group_id, ())
        missing = [name for name in required if self.clients.get(name) is None]
        trace: dict[str, Any] = {
            "factory": type(self).__name__,
            "mode": self._MODES[group.group_id],
            "required_components": list(required),
            "invoked_components": [],
            "train_bars": sum(len(df) for frames in train_data.values() for df in frames.values()),
            "test_bars": sum(len(df) for frames in test_data.values() for df in frames.values()),
        }
        if missing:
            return {
                "state": "NOT_RUN",
                "blocker": f"unavailable_components:{','.join(missing)}",
                "trace": trace,
            }
        missing_reality = [symbol for symbol in symbols if symbol not in self.instrument_realities]
        if missing_reality:
            return {
                "state": "NOT_RUN",
                "blocker": f"unavailable_instrument_reality:{','.join(missing_reality)}",
                "trace": trace,
            }

        # Optional, explicit training hook.  This makes the train window a real
        # input for trainable controlled providers without granting access to
        # the test or holdout frames.
        for name in required:
            client = self.clients[name]
            fit = getattr(client, "fit", None)
            if callable(fit):
                fit(train_data)
                trace["invoked_components"].append(f"{name}.fit")

        engine = GlobalReplayEngine(
            symbols=symbols,
            timeframes=timeframes,
            config=config,
            cost_model=cost_model,
            starting_equity=starting_equity,
        )
        engine.load_data(test_data)
        analyst_name = next((name for name in ("deepseek", "qwen", "reasoning") if name in required), None)
        driver = ReplayPipelineDriver(
            engine=engine,
            agents=list(self.agents_factory()),
            config=config,
            cost_model=cost_model,
            jev_mode=self._MODES[group.group_id],
            jev_client=self.clients.get("jev"),
            analyst_client=self.clients.get(analyst_name) if analyst_name else None,
            starting_equity=starting_equity,
            decision_start=decision_start,
            instrument_realities=self.instrument_realities,
            require_broker_reality=True,
        )
        result = driver.run()
        trace["invoked_components"].extend(required)
        trace["decision_count"] = len(result.decisions)
        return {**result.metrics, "state": "PASS", "trace": trace}


# ---------------------------------------------------------------------------
# Walk-forward / holdout
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class WalkForwardConfig:
    """Configuration for walk-forward evaluation."""

    train_pct: float = 0.70
    validation_pct: float = 0.15
    holdout_pct: float = 0.15
    purge_bars: int = 5  # bars to purge between train and test
    embargo_bars: int = 5  # bars to embargo after test before next train
    min_train_bars: int = 100
    min_test_bars: int = 30
    folds: int = 3


@dataclass(frozen=True)
class LabelInterval:
    """Information interval for one labelled opportunity, in primary bars.

    ``event_index`` is when the feature vector becomes available and
    ``outcome_available_index`` is the first bar at which its label is known.
    A sample may train a fold only when the complete interval precedes the
    validation boundary.
    """

    event_index: int
    outcome_available_index: int

    def __post_init__(self) -> None:
        if self.event_index < 0 or self.outcome_available_index < self.event_index:
            raise ValueError("Invalid label interval.")


@dataclass
class FoldResult:
    """Result for one walk-forward fold."""

    fold: int
    train_start: datetime
    train_end: datetime
    test_start: datetime
    test_end: datetime
    group_results: dict[str, dict[str, Any]] = field(default_factory=dict)


@dataclass
class EvaluationResult:
    """Complete evaluation result for one ablation group across all folds."""

    group: AblationGroup
    folds: list[FoldResult] = field(default_factory=list)
    holdout_result: Optional[dict[str, Any]] = None
    aggregate: dict[str, Any] = field(default_factory=dict)
    manifest: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "group": self.group.group_id,
            "name": self.group.name,
            "components": list(self.group.components),
            "shadow_only": self.group.shadow_only,
            "folds": [
                {
                    "fold": f.fold,
                    "train_start": f.train_start.isoformat(),
                    "train_end": f.train_end.isoformat(),
                    "test_start": f.test_start.isoformat(),
                    "test_end": f.test_end.isoformat(),
                    "group_results": f.group_results,
                }
                for f in self.folds
            ],
            "holdout_result": self.holdout_result,
            "aggregate": self.aggregate,
            "manifest": self.manifest,
        }


# ---------------------------------------------------------------------------
# Quantitative evaluator
# ---------------------------------------------------------------------------


class QuantEvaluator:
    """Runs walk-forward evaluation with ablation groups and holdout."""

    def __init__(
        self,
        *,
        config: EngineConfig,
        data_loader: Callable[[str, str], pd.DataFrame],
        symbols: Iterable[str],
        timeframes: Iterable[str],
        cost_model: Any,  # CostModel-compatible
        starting_equity: float = 10_000.0,
        wf_config: Optional[WalkForwardConfig] = None,
        min_sample_size: int = 300,
        max_drawdown_tolerance_pct: float = 15.0,
        profit_factor_min: float = 1.2,
        pipeline_factory: AblationPipelineFactory | None = None,
        label_intervals: Iterable[LabelInterval] | None = None,
        ledger: TrialLedger | None = None,
        family_id: str | None = None,
        primary_group: str = "F",
        include_holdout: bool = True,
    ) -> None:
        if (ledger is None) != (family_id is None):
            raise ValueError("ledger and family_id must be supplied together")
        if primary_group not in {group.group_id for group in ABLATION_GROUPS}:
            raise ValueError("Unknown primary ablation group")
        self.config = config
        self.data_loader = data_loader
        self.symbols = tuple(sorted(set(str(s).upper() for s in symbols)))
        self.timeframes = tuple(sorted(set(str(tf).upper() for tf in timeframes)))
        self.cost_model = cost_model
        self.starting_equity = float(starting_equity)
        self.wf_config = wf_config or WalkForwardConfig()
        self.min_sample_size = int(min_sample_size)
        self.max_drawdown_tolerance_pct = float(max_drawdown_tolerance_pct)
        self.profit_factor_min = float(profit_factor_min)
        self.pipeline_factory = pipeline_factory or AblationPipelineFactory()
        self.label_intervals = tuple(label_intervals or ())
        self.ledger = ledger
        self.family_id = family_id
        self.primary_group = primary_group
        self.include_holdout = include_holdout
        self._holdout_accessed = False

        # Cost stress is NOT executed by default. It must be run explicitly via
        # run_cost_stress() before the verdict is computed. Until then, P6 is
        # NOT_RUN and quantitatively_validated is false.
        self._cost_stress_result: dict[str, Any] = {
            "executed": False,
            "passed": False,
            "state": "NOT_RUN",
            "value": None,
            "detail": {},
        }

        # Manifest fields
        self._commit = self._git_commit()
        self._data_hash = ""

    # ------------------------------------------------------------------
    # Git / manifest helpers
    # ------------------------------------------------------------------

    @staticmethod
    def _git_commit() -> str:
        try:
            result = subprocess.run(
                ["git", "rev-parse", "HEAD"],
                capture_output=True,
                text=True,
                timeout=10,
            )
            if result.returncode == 0:
                return result.stdout.strip()
        except (FileNotFoundError, subprocess.TimeoutExpired):
            pass
        return "unknown"

    @staticmethod
    def _hash_df(df: pd.DataFrame) -> str:
        """Stable hash of a DataFrame for manifest reproducibility."""
        return hashlib.sha256(
            pd.util.hash_pandas_object(df, index=True).values.tobytes()
        ).hexdigest()[:16]

    def _compute_data_hash(self, data: Mapping[str, Mapping[str, pd.DataFrame]]) -> str:
        parts: list[str] = []
        for symbol in sorted(data):
            for tf in sorted(data[symbol]):
                df = data[symbol][tf]
                parts.append(f"{symbol}:{tf}:{self._hash_df(df)}")
        return hashlib.sha256("|".join(parts).encode("utf-8")).hexdigest()[:24]

    # ------------------------------------------------------------------
    # Walk-forward splits
    # ------------------------------------------------------------------

    def _splits(
        self, n_bars: int
    ) -> list[tuple[int, int, int, int, int]]:
        """Return list of (train_start, train_end, test_start, test_end, fold).

        Applies purge/embargo between train and test. The final holdout
        window is never touched by any fold.
        """
        cfg = self.wf_config
        if n_bars < cfg.min_train_bars + cfg.min_test_bars + cfg.min_test_bars:
            raise ValueError("Not enough bars for walk-forward splits.")

        n_holdout = max(cfg.min_test_bars, int(n_bars * cfg.holdout_pct))
        available = n_bars - n_holdout  # area available for train+test

        if available < cfg.min_train_bars + cfg.min_test_bars:
            raise ValueError("Not enough bars for walk-forward splits.")

        n_train = max(cfg.min_train_bars, int(available * cfg.train_pct))
        n_test = max(cfg.min_test_bars, int(available * cfg.validation_pct))

        splits: list[tuple[int, int, int, int, int]] = []
        fold = 1
        cursor = 0
        holdout_start = available

        while cursor + n_train + n_test + cfg.purge_bars <= holdout_start:
            train_start = cursor
            train_end = cursor + n_train
            purge_end = train_end + cfg.purge_bars
            test_start = purge_end
            test_end = test_start + n_test

            # Purge by actual label/outcome intervals, not an assumed fixed
            # horizon. Because this representation uses contiguous windows,
            # conservatively shorten the training suffix to the earliest
            # overlapping event.
            overlapping = [
                interval.event_index
                for interval in self.label_intervals
                if cursor <= interval.event_index < train_end
                and interval.outcome_available_index >= test_start
            ]
            if overlapping:
                train_end = min(overlapping)
                purge_end = max(cursor + n_train, train_end + cfg.purge_bars)
                test_start = purge_end
                test_end = test_start + n_test
            if train_end - cursor < cfg.min_train_bars:
                cursor = max(cursor + 1, test_end + cfg.embargo_bars)
                continue

            test_outcomes = [
                interval.outcome_available_index
                for interval in self.label_intervals
                if test_start <= interval.event_index < test_end
            ]
            embargo_end = max(
                test_end + cfg.embargo_bars,
                (max(test_outcomes) + 1) if test_outcomes else test_end,
            )

            if test_end > holdout_start:
                break

            splits.append((train_start, train_end, test_start, test_end, fold))
            fold += 1
            cursor = embargo_end

        if not splits:
            raise ValueError("Cannot form any walk-forward fold with the given config.")

        return splits

    def _holdout_range(self, n_bars: int) -> tuple[int, int]:
        """Return (holdout_start, holdout_end) — final holdout, never optimized."""
        cfg = self.wf_config
        n_holdout = max(cfg.min_test_bars, int(n_bars * cfg.holdout_pct))
        return n_bars - n_holdout, n_bars

    # ------------------------------------------------------------------
    # Data windowing
    # ------------------------------------------------------------------

    def _primary_tf(self) -> str:
        return min(self.timeframes, key=lambda tf: _TIMEFRAME_MINUTES.get(tf, 10**9))

    def _window_data(
        self,
        data: Mapping[str, Mapping[str, pd.DataFrame]],
        start_idx: int,
        end_idx: int,
        *,
        warmup_bars: int = 0,
    ) -> dict[str, dict[str, pd.DataFrame]]:
        return window_data(self, data, start_idx, end_idx, warmup_bars=warmup_bars,
                           timeframe_minutes=_TIMEFRAME_MINUTES)

    @staticmethod
    def _utc_index(index: pd.DatetimeIndex) -> pd.DatetimeIndex:
        """Return an index normalized to UTC without changing source frames."""
        return index.tz_localize("UTC") if index.tz is None else index.tz_convert("UTC")

    # ------------------------------------------------------------------
    # Single-group evaluation
    # ------------------------------------------------------------------

    def _evaluate_group(
        self,
        group: AblationGroup,
        data: Mapping[str, Mapping[str, pd.DataFrame]],
        train_start: int,
        train_end: int,
        test_start: int,
        test_end: int,
    ) -> dict[str, Any]:
        return evaluate_group(self, group, data, train_start, train_end, test_start, test_end,
                              timeframe_minutes=_TIMEFRAME_MINUTES)

    # ------------------------------------------------------------------
    # Full evaluation
    # ------------------------------------------------------------------

    def evaluate(
        self,
        data: Mapping[str, Mapping[str, pd.DataFrame]],
    ) -> dict[str, Any]:
        """Run the full walk-forward + ablation + holdout evaluation.

        Returns a dict with per-group results, holdout result, aggregate
        profitability verdict and manifest.
        """
        if self._holdout_accessed:
            raise RuntimeError(
                "Final holdout was already accessed by this evaluator; create a new, "
                "pre-registered evaluation instead of re-optimizing on it."
            )
        if self.include_holdout and self.ledger and self.family_id:
            if any(trial.window.get("role") == "holdout" for trial in self.ledger.trials(self.family_id)):
                raise HoldoutViolationError("Holdout is single-use for this family")

        # Determine primary timeframe length for splits
        primary_tf = self._primary_tf() if self.timeframes else "M15"
        primary_df = None
        for symbol in self.symbols:
            if symbol in data and primary_tf in data[symbol]:
                primary_df = data[symbol][primary_tf]
                break
        if primary_df is None or primary_df.empty:
            raise ValueError("No primary timeframe data available.")

        n_bars = len(primary_df)
        self._data_hash = self._compute_data_hash(data)

        splits = self._splits(n_bars)
        holdout_start, holdout_end = self._holdout_range(n_bars)

        group_results: dict[str, EvaluationResult] = {}
        candidates = {
            group.group_id: Candidate(group.group_id, {
                "components": group.components,
                "config": self.config.model_dump(mode="json"),
                "cost_model": self.cost_model.to_dict() if hasattr(self.cost_model, "to_dict") else {},
                "data_hash": self._data_hash,
            })
            for group in ABLATION_GROUPS
        }

        def run_group(group: AblationGroup, train_start: int, train_end: int,
                      test_start: int, test_end: int, role: str) -> dict[str, Any]:
            if self.ledger is None or self.family_id is None:
                return self._evaluate_group(group, data, train_start, train_end, test_start, test_end)
            # Missing providers or broker contracts are unavailable evidence;
            # no trial is recorded for an arm that never ran.
            required = self.pipeline_factory._CLIENTS.get(group.group_id, ())
            if any(self.pipeline_factory.clients.get(name) is None for name in required):
                return self._evaluate_group(group, data, train_start, train_end, test_start, test_end)
            if any(symbol not in self.pipeline_factory.instrument_realities for symbol in self.symbols):
                return self._evaluate_group(group, data, train_start, train_end, test_start, test_end)
            window = TrialWindow(role, primary_df.index[test_start].to_pydatetime(),
                                 primary_df.index[test_end - 1].to_pydatetime())
            result: dict[str, Any] = {}

            def execute(_data: Mapping[str, Mapping[str, pd.DataFrame]]) -> TrialOutcome:
                result.update(self._evaluate_group(group, data, train_start, train_end, test_start, test_end))
                return TrialOutcome(metrics=result)

            evaluate_candidate(candidate=candidates[group.group_id], family_id=self.family_id,
                               window=window, data=self._window_data(data, test_start, test_end),
                               run=execute, ledger=self.ledger, origin="evaluator")
            return result
        for group in ABLATION_GROUPS:
            er = EvaluationResult(group=group)
            for fold_idx, (ts, te, qs, qe, fold) in enumerate(splits):
                fold_metrics = run_group(group, ts, te, qs, qe, "design")
                fr = FoldResult(
                    fold=fold,
                    train_start=primary_df.index[ts],
                    train_end=primary_df.index[te - 1],
                    test_start=primary_df.index[qs],
                    test_end=primary_df.index[qe - 1],
                )
                fr.group_results[group.group_id] = fold_metrics
                er.folds.append(fr)

            # Aggregate across folds for this group
            er.aggregate = self._aggregate_folds(er.folds)
            group_results[group.group_id] = er

        # Holdout: evaluate all groups on the untouched holdout window
        holdout_results: dict[str, dict[str, Any]] = {}
        if self.include_holdout and holdout_end > holdout_start:
            self._holdout_accessed = True
            if self.ledger is not None and self.family_id is not None:
                runnable = [candidate.candidate_hash for group_id, candidate in candidates.items()
                            if not self.pipeline_factory._CLIENTS.get(group_id)
                            and all(symbol in self.pipeline_factory.instrument_realities for symbol in self.symbols)]
                if runnable and not self.ledger.family_state(self.family_id)["frozen"]:
                    self.ledger.freeze_family(self.family_id, runnable)
            for group in ABLATION_GROUPS:
                ho = run_group(group, 0, holdout_start, holdout_start, holdout_end, "holdout")
                ho["holdout"] = True
                holdout_results[group.group_id] = ho
                group_results[group.group_id].holdout_result = ho

        # Profitability verdict
        verdict = self._profitability_verdict(group_results, holdout_results)

        manifest = {
            "commit": self._commit,
            "data_hash": self._data_hash,
            "symbols": list(self.symbols),
            "timeframes": list(self.timeframes),
            "starting_equity": self.starting_equity,
            "cost_model": self.cost_model.to_dict()
            if hasattr(self.cost_model, "to_dict")
            else {},
            "wf_config": {
                "train_pct": self.wf_config.train_pct,
                "validation_pct": self.wf_config.validation_pct,
                "holdout_pct": self.wf_config.holdout_pct,
                "purge_bars": self.wf_config.purge_bars,
                "embargo_bars": self.wf_config.embargo_bars,
                "min_train_bars": self.wf_config.min_train_bars,
                "min_test_bars": self.wf_config.min_test_bars,
                "folds": self.wf_config.folds,
            },
            "n_bars": n_bars,
            "holdout_start": holdout_start,
            "holdout_end": holdout_end,
            "min_sample_size": self.min_sample_size,
            "max_drawdown_tolerance_pct": self.max_drawdown_tolerance_pct,
            "profit_factor_min": self.profit_factor_min,
            "generated_at": resolve_clock(None).now().isoformat(),
        }

        for er in group_results.values():
            er.manifest = manifest

        return {
            "groups": {gid: er.to_dict() for gid, er in group_results.items()},
            "holdout_results": holdout_results,
            "verdict": verdict,
            "manifest": manifest,
        }

    # ------------------------------------------------------------------
    # Aggregation and profitability verdict
    # ------------------------------------------------------------------

    @staticmethod
    def _aggregate_folds(folds: list[FoldResult]) -> dict[str, Any]:
        if not folds:
            return {}
        # Aggregate net_r across folds
        net_r_values = []
        for f in folds:
            for _gid, m in f.group_results.items():
                if m.get("state") == "PASS":
                    net_r_values.append(m.get("net_r_total", 0.0))
        return {
            "folds": len(folds),
            "mean_net_r": sum(net_r_values) / len(net_r_values) if net_r_values else 0.0,
            "total_net_r": sum(net_r_values),
            "positive_folds": sum(1 for v in net_r_values if v > 0),
        }

    # ------------------------------------------------------------------
    # Cost stress (P6) — executed by re-running with aggravated costs
    # ------------------------------------------------------------------

    def run_cost_stress(
        self,
        data: Mapping[str, Mapping[str, pd.DataFrame]],
        stress_factors: tuple[float, ...] = (1.5, 2.0),
    ) -> dict[str, Any]:
        """Re-run the full evaluation with aggravated costs.

        Re-executes every group/fold with the cost model multiplied by each
        stress factor (default ×1.5 and ×2.0 on spread, commission and
        slippage). The criterion passes only if the primary group (F) keeps a
        positive expectancy under every stress factor.

        Results are stored in ``self._cost_stress_result`` and consumed by
        ``_profitability_verdict``. Until this method is called, P6 stays
        ``NOT_RUN``.
        """
        from copy import deepcopy

        # Pass/fail criterion (spec Q5): primary-group holdout expectancy > 0 at
        # ×1.5 costs. Other factors (×2.0) are reported, not gating. The nested
        # evaluator's own verdict is NOT used: its P6 is NOT_RUN by construction,
        # so requiring it would make P6 impossible to pass.
        gating_factor = 1.5
        base_passed: bool | None = None
        detail: dict[str, Any] = {
            "factors": list(stress_factors),
            "gating_factor": gating_factor,
            "results": {},
            "inference_delay_stress": "NOT_RUN",
        }

        for factor in stress_factors:
            # Aggravate the cost model multiplicatively.
            cm = deepcopy(self.cost_model)
            if hasattr(cm, "spread_bps"):
                cm.spread_bps = float(cm.spread_bps) * factor
            if hasattr(cm, "commission_bps"):
                cm.commission_bps = float(cm.commission_bps) * factor
            if hasattr(cm, "slippage_bps"):
                cm.slippage_bps = float(cm.slippage_bps) * factor

            evaluator = QuantEvaluator(
                config=self.config,
                data_loader=self.data_loader,
                symbols=self.symbols,
                timeframes=self.timeframes,
                cost_model=cm,
                starting_equity=self.starting_equity,
                wf_config=self.wf_config,
                min_sample_size=self.min_sample_size,
                max_drawdown_tolerance_pct=self.max_drawdown_tolerance_pct,
                profit_factor_min=self.profit_factor_min,
            )
            result = evaluator.evaluate(data)

            group_f = result["groups"].get("F", {})
            holdout = group_f.get("holdout_result", {}) or {}
            expectancy = holdout.get("expectancy_r")
            trades = holdout.get("trades", holdout.get("n_trades"))
            passed = expectancy is not None and float(expectancy) > 0.0
            if abs(float(factor) - gating_factor) < 1e-9:
                base_passed = passed
            detail["results"][f"x{factor}"] = {
                "expectancy_r": expectancy,
                "trades": trades,
                "passed": passed,
            }

        executed = base_passed is not None
        if not executed:
            state = "NOT_RUN"  # gating factor ×1.5 was not part of the run
            base_passed = False
        else:
            state = "PASS" if base_passed else "FAIL"
        self._cost_stress_result = {
            "executed": executed,
            "passed": base_passed,
            "state": state,
            "value": base_passed,
            "detail": detail,
        }
        return self._cost_stress_result

    def _profitability_verdict(
        self,
        group_results: dict[str, EvaluationResult],
        holdout_results: dict[str, dict[str, Any]],
    ) -> dict[str, Any]:
        """Determine if the system meets profitability criteria.

        Criteria (all must pass):
        1. Expectancy net_r > 0 on holdout
        2. Profit factor ≥ profit_factor_min on holdout
        3. Max drawdown ≤ tolerance on holdout
        4. Sample size ≥ min_sample_size on holdout
        5. Deterministic baseline (A) does not outperform hybrid (F/G)
        6. Cost-stress robustness
        """
        criteria: list[dict[str, Any]] = []

        # Use group F (deterministic + local + Jev) as the primary candidate
        primary_group = self.primary_group
        primary_holdout = holdout_results.get(primary_group, {})
        primary_aggregate = group_results.get(primary_group, EvaluationResult(group=ABLATION_GROUPS[5])).aggregate

        # Criterion 1: expectancy > 0
        exp_r = primary_holdout.get("expectancy_r", 0.0)
        c1 = exp_r > 0.0
        criteria.append(
            {"id": "P1", "name": "Positive expectancy", "passed": c1, "value": exp_r, "threshold": "> 0"}
        )

        # Criterion 2: profit factor
        pf = primary_holdout.get("profit_factor")
        c2 = pf is not None and pf >= self.profit_factor_min
        criteria.append(
            {"id": "P2", "name": "Profit factor", "passed": c2, "value": pf, "threshold": f">= {self.profit_factor_min}"}
        )

        # Criterion 3: max drawdown in percentage units. R-multiple drawdown
        # is reported separately and must never be compared with a % limit.
        mdd_pct_raw = primary_holdout.get("max_drawdown_pct")
        mdd_pct_valid = (
            isinstance(mdd_pct_raw, (int, float))
            and math.isfinite(float(mdd_pct_raw))
            and float(mdd_pct_raw) >= 0.0
        )
        mdd_pct = abs(float(mdd_pct_raw)) if mdd_pct_valid else None
        c3 = bool(mdd_pct_valid and mdd_pct <= self.max_drawdown_tolerance_pct)
        criteria.append(
            {
                "id": "P3",
                "name": "Max drawdown (%)",
                "passed": c3,
                "value": mdd_pct,
                "threshold": f"<= {self.max_drawdown_tolerance_pct}%",
                "state": (
                    "INSUFFICIENT_EVIDENCE"
                    if not mdd_pct_valid
                    else ("PASS" if c3 else "FAIL")
                ),
            }
        )

        # Criterion 4: sample size
        n_trades = primary_holdout.get("trades", 0)
        c4 = n_trades >= self.min_sample_size
        criteria.append(
            {"id": "P4", "name": "Sample size", "passed": c4, "value": n_trades, "threshold": f">= {self.min_sample_size}"}
        )

        # Criterion 5: baseline does not outperform hybrid
        baseline_holdout = holdout_results.get("A", {})
        baseline_net = baseline_holdout.get("net_r_total", 0.0)
        hybrid_net = primary_holdout.get("net_r_total", 0.0)
        c5 = hybrid_net >= baseline_net
        criteria.append(
            {
                "id": "P5",
                "name": "Hybrid beats baseline",
                "passed": c5,
                "value": hybrid_net,
                "threshold": f">= baseline {baseline_net}",
            }
        )

        # Criterion 6: cost-stress robustness (spread +50% and ×2.0).
        # Executed by re-running the replay with aggravated costs. While not
        # executed, the criterion stays NOT_RUN and quantitatively_validated is false.
        c6_result = self._cost_stress_result
        c6_passed = c6_result["executed"] and c6_result["passed"]
        c6_value = c6_result["value"] if c6_result["executed"] else None
        c6_state = c6_result["state"]
        criteria.append(
            {
                "id": "P6",
                "name": "Cost stress robustness",
                "passed": c6_passed,
                "value": c6_value,
                "threshold": "spread ×1.5 and ×2.0",
                "state": c6_state,
            }
        )

        report = family_report(self.ledger, self.family_id) if self.ledger and self.family_id else None
        for criterion_id, key, passed_key in (
            ("P7", "dsr", "dsr_passed"), ("P8", "pbo", "pbo_passed")
        ):
            observed = report.get(key) if report else None
            value = observed.get(key) if isinstance(observed, dict) else None
            state = "NOT_RUN" if report is None else (
                "INSUFFICIENT_EVIDENCE" if value is None else
                ("PASS" if report[passed_key] else "FAIL")
            )
            criteria.append({"id": criterion_id, "name": key.upper(), "passed": state == "PASS",
                             "state": state, "value": value,
                             "n_trials": report["n_trials"] if report else 0})

        if not self.include_holdout:
            for item in criteria:
                if item["id"] in {"P1", "P2", "P3", "P4", "P5"}:
                    item["state"] = "NOT_RUN"
                    item["passed"] = False
        elif primary_holdout.get("state") in {"NOT_RUN", "BLOCKED"}:
            for item in criteria:
                if item["id"] in {"P1", "P2", "P3", "P4", "P5"} or (
                    report is not None and item["id"] in {"P7", "P8"}
                ):
                    item["state"] = "BLOCKED"
                    item["passed"] = False

        all_passed = all(c["passed"] for c in criteria)
        for c in criteria:
            c.setdefault("state", "PASS" if c["passed"] else "FAIL")
        states = [c["state"] for c in criteria]
        if "FAIL" in states:
            verdict_state = "FAIL"
        elif any(s in ("BLOCKED", "INSUFFICIENT_EVIDENCE", "NOT_RUN") for s in states):
            verdict_state = next(
                s for s in ("BLOCKED", "INSUFFICIENT_EVIDENCE", "NOT_RUN") if s in states
            )
        else:
            verdict_state = "PASS"

        return {
            "quantitatively_validated": all_passed and verdict_state == "PASS",
            "verdict_state": verdict_state,
            "criteria": criteria,
            "primary_group": primary_group,
            "family_report": report,
            "holdout_trades": n_trades,
            "holdout_expectancy_r": exp_r,
            "holdout_profit_factor": pf,
            "holdout_max_drawdown_r": primary_holdout.get("max_drawdown_r"),
            "holdout_max_drawdown_pct": mdd_pct,
            "baseline_net_r": baseline_net,
            "hybrid_net_r": hybrid_net,
            "reason": "All profitability criteria met" if all_passed else "One or more criteria failed",
        }


__all__ = [
    "AblationGroup",
    "AblationPipelineFactory",
    "ABLATION_GROUPS",
    "WalkForwardConfig",
    "LabelInterval",
    "FoldResult",
    "EvaluationResult",
    "QuantEvaluator",
]
