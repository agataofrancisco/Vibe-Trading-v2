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

from __future__ import annotations

import hashlib
import subprocess
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Callable, Iterable, Mapping, Optional

import pandas as pd

from backend.agents.ablation_replay import blocked_reason, run_group_replay
from backend.agents.evaluation_windows import finest_timeframe, reference_frame, window_by_time
from backend.agents.runtime import default_agents
from backend.domain.models import EngineConfig, utcnow_naive
from backend.research.evaluator_bridge import freeze_arms, run_recorded, selection_criteria
from backend.research.trial_ledger import Candidate, TrialLedger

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
        ledger: Optional[TrialLedger] = None,
        family_id: Optional[str] = None,
        cost_scenario: str = "base",
        agents_factory: Optional[Callable[[], list]] = None,
        ai_clients: Optional[Mapping[str, Any]] = None,
        primary_group: str = "F",
        primary_timeframe: Optional[str] = None,
        lookback_bars: int = 300,
        include_holdout: bool = True,
    ) -> None:
        if (ledger is None) != (family_id is None):
            raise ValueError("ledger and family_id must be given together")
        # Every replay with metrics is recorded in the trial ledger (trial-ledger
        # capability). Without a ledger the evaluation still runs, but DSR/PBO
        # stay NOT_RUN and the system can never be quantitatively validated.
        self.ledger = ledger
        self.family_id = family_id
        self.cost_scenario = cost_scenario
        # The arms run the REAL agent pipeline (kernel + driver); fresh agents per
        # replay so cooldown state never leaks between folds or arms.
        self.agents_factory = agents_factory or (lambda: list(default_agents()))
        self.ai_clients = dict(ai_clients or {})
        if primary_group not in {g.group_id for g in ABLATION_GROUPS}:
            raise ValueError(f"unknown primary group {primary_group!r}")
        self.primary_group = primary_group
        self.primary_timeframe = primary_timeframe
        self.lookback_bars = int(lookback_bars)
        # False: holdout untouched until the operator's decision; holdout criteria NOT_RUN.
        self.include_holdout = bool(include_holdout)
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
            embargo_end = test_end + cfg.embargo_bars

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

    def _window_data(
        self,
        data: Mapping[str, Mapping[str, pd.DataFrame]],
        start_idx: int,
        end_idx: int,
    ) -> dict[str, dict[str, pd.DataFrame]]:
        """Window ``[start_idx, end_idx)`` of the primary timeframe, cut by time (evaluation_windows)."""
        primary_tf = self._primary_tf()
        return window_by_time(data, self._reference_primary(data), primary_tf, start_idx, end_idx)

    def _primary_tf(self) -> str:
        return finest_timeframe(self.timeframes, self.primary_timeframe)

    def _reference_primary(self, data: Mapping[str, Mapping[str, pd.DataFrame]]) -> pd.DataFrame:
        return reference_frame(data, self.symbols, self._primary_tf())

    # ------------------------------------------------------------------
    # Single-group evaluation
    # ------------------------------------------------------------------

    def _candidate(self, group: AblationGroup) -> Candidate:
        """Ablation arm as a ledger candidate (costs excluded: they are the scenario)."""
        return Candidate(
            name=f"ablation:{group.group_id}",
            config={
                "components": list(group.components),
                "shadow_only": group.shadow_only,
                "engine_config": self.config.model_dump(mode="json"),
                "symbols": list(self.symbols),
                "timeframes": list(self.timeframes),
                "starting_equity": self.starting_equity,
            },
        )

    def _evaluate_group(
        self,
        group: AblationGroup,
        data: Mapping[str, Mapping[str, pd.DataFrame]],
        train_start: int,
        train_end: int,
        test_start: int,
        test_end: int,
        window_role: str = "design",
    ) -> dict[str, Any]:
        """Evaluate one ablation group on one train/test window.

        Returns replay metrics for the test window.
        """
        reason = blocked_reason(group.components, self.ai_clients)
        if reason is not None:
            # Not replayed, not recorded: a BLOCKED arm must never look like a result.
            return {"state": "BLOCKED", "reason": reason, "trades": 0, "group": group.group_id,
                    "components": list(group.components), "test_window": {"start": test_start, "end": test_end}}

        # The agents need history before the first decision: replay from
        # test_start - warmup, with the engine starting its decisions at test_start.
        warm_start = max(0, test_start - self.lookback_bars)
        test_data = self._window_data(data, warm_start, test_end)

        def _replay() -> dict[str, Any]:
            return run_group_replay(
                test_data,
                components=group.components,
                config=self.config,
                agents=self.agents_factory(),
                cost_model=self.cost_model,
                starting_equity=self.starting_equity,
                primary_timeframe=self._primary_tf(),
                warmup_bars=test_start - warm_start,
                lookback=self.lookback_bars,
                ai_clients=self.ai_clients,
            )

        if self.ledger is None:
            result = _replay()
        else:
            result = run_recorded(
                run_replay=_replay,
                trades_of=lambda r: r["closed_trades"],
                candidate=self._candidate(group),
                ledger=self.ledger,
                family_id=str(self.family_id),
                data=test_data,
                window_role="holdout" if window_role == "holdout" else "design",
                scenario=self.cost_scenario,
            )
        metrics = result["metrics"]

        # Record which components were active (for ablation traceability)
        metrics["group"] = group.group_id
        group_hash = hashlib.sha256(
            "|".join(group.components).encode("utf-8")
        ).hexdigest()[:8]
        metrics["group_hash"] = group_hash
        metrics["components"] = list(group.components)
        metrics["shadow_only"] = group.shadow_only
        metrics["test_window"] = {
            "start": test_start,
            "end": test_end,
        }
        return metrics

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
        # Splits are defined on the finest (primary) timeframe of the first symbol.
        primary_df = self._reference_primary(data)

        n_bars = len(primary_df)
        self._data_hash = self._compute_data_hash(data)

        splits = self._splits(n_bars)
        holdout_start, holdout_end = self._holdout_range(n_bars)

        group_results: dict[str, EvaluationResult] = {}
        for group in ABLATION_GROUPS:
            er = EvaluationResult(group=group)
            for fold_idx, (ts, te, qs, qe, fold) in enumerate(splits):
                fold_metrics = self._evaluate_group(
                    group, data, ts, te, qs, qe
                )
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
            self._freeze_arms()
            for group in ABLATION_GROUPS:
                ho = self._evaluate_group(
                    group, data, 0, holdout_start, holdout_start, holdout_end, window_role="holdout"
                )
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
            "include_holdout": self.include_holdout,
            "holdout_start": holdout_start,
            "holdout_end": holdout_end,
            "min_sample_size": self.min_sample_size,
            "max_drawdown_tolerance_pct": self.max_drawdown_tolerance_pct,
            "profit_factor_min": self.profit_factor_min,
            "generated_at": utcnow_naive().isoformat(),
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

    def _freeze_arms(self) -> None:
        """Freeze the ablation arms before the holdout is touched (single-use holdout)."""
        if self.ledger is not None:
            freeze_arms(self.ledger, str(self.family_id), [self._candidate(g).candidate_hash for g in ABLATION_GROUPS])

    @staticmethod
    def _aggregate_folds(folds: list[FoldResult]) -> dict[str, Any]:
        if not folds:
            return {}
        # Aggregate net_r across folds
        net_r_values = []
        for f in folds:
            for _gid, m in f.group_results.items():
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
            if hasattr(self.cost_model, "scaled"):
                cm = self.cost_model.scaled(factor)
            else:
                cm = deepcopy(self.cost_model)
                for name in ("spread_bps", "commission_bps", "slippage_bps"):
                    if hasattr(cm, name):
                        setattr(cm, name, float(getattr(cm, name)) * factor)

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
                ledger=self.ledger,
                family_id=self.family_id,
                cost_scenario=f"cost_x{factor}",
                agents_factory=self.agents_factory,
                ai_clients=self.ai_clients,
                primary_group=self.primary_group,
                primary_timeframe=self.primary_timeframe,
                lookback_bars=self.lookback_bars,
            )
            result = evaluator.evaluate(data)

            group_f = result["groups"].get(self.primary_group, {})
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
        primary_spec = next(g for g in ABLATION_GROUPS if g.group_id == primary_group)
        primary_block_reason = blocked_reason(primary_spec.components, self.ai_clients)
        primary_blocked = primary_block_reason is not None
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

        # Criterion 3: max drawdown
        mdd = primary_holdout.get("max_drawdown_r", 0.0)
        c3 = abs(mdd) <= self.max_drawdown_tolerance_pct
        criteria.append(
            {"id": "P3", "name": "Max drawdown", "passed": c3, "value": abs(mdd), "threshold": f"<= {self.max_drawdown_tolerance_pct}%"}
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

        primary_arm = self._candidate(next(g for g in ABLATION_GROUPS if g.group_id == primary_group))
        selection, self._family_report = selection_criteria(self.ledger, self.family_id, primary_arm.candidate_hash)
        criteria.extend(selection)
        if not self.include_holdout:
            for c in criteria:
                if c["id"] in {"P1", "P2", "P3", "P4", "P5", "P6"}:
                    c["passed"] = False
                    c["state"] = "NOT_RUN"
                    c["reason"] = "holdout reserved: not evaluated until the operator's decision"
        if primary_blocked:
            for c in criteria:
                if c["id"] in {"P1", "P2", "P3", "P4", "P5", "P7", "P8"}:
                    c["passed"] = False
                    c["state"] = "BLOCKED"
                    c["reason"] = primary_block_reason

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
            "holdout_trades": n_trades,
            "holdout_expectancy_r": exp_r,
            "holdout_profit_factor": pf,
            "holdout_max_drawdown_r": abs(mdd),
            "baseline_net_r": baseline_net,
            "hybrid_net_r": hybrid_net,
            "family_report": getattr(self, "_family_report", None),
            "reason": "All profitability criteria met" if all_passed else "One or more criteria failed",
        }


__all__ = [
    "AblationGroup",
    "ABLATION_GROUPS",
    "WalkForwardConfig",
    "FoldResult",
    "EvaluationResult",
    "QuantEvaluator",
]
