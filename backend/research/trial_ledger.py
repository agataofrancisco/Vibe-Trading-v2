"""Append-only trial ledger and the single evaluation entry point.

Why: a search that tries many variants and reports the best one inflates the
result. The Deflated Sharpe Ratio corrects for it, but only if the number of
trials is complete. Here completeness is structural: :func:`evaluate_candidate`
is the only path that returns strategy metrics, and it writes the trial to the
ledger *before* returning. If the ledger cannot be written, no metrics are
returned (fail closed).

Families group trials of one hypothesis:

* ``exploratory:<slug>`` — created on first use, never eligible for promotion;
* any other id — must be registered (pre-registered hypothesis) before use.

A family is ``frozen`` with its final candidate arms before the holdout is
touched; each arm may then be evaluated on the holdout once per cost scenario.
"""

from __future__ import annotations

import hashlib
import json
import os
import subprocess
from dataclasses import asdict, dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any, Callable, Mapping, Sequence

import pandas as pd

from backend.core.clock import Clock, resolve_clock
from backend.core.market_data_gateway import FutureDataAccessError

ROOT = Path(__file__).resolve().parents[2]
DEFAULT_LEDGER_DIR = ROOT / "docs" / "research" / "ledger"
WINDOW_ROLES = ("design", "validation", "holdout")
ORIGINS = ("script", "studio", "optimizer", "llm_loop", "evaluator", "manual")
EXPLORATORY_PREFIX = "exploratory:"


class LedgerUnavailableError(RuntimeError):
    """The ledger could not be written; the evaluation is refused (fail closed)."""


class HoldoutViolationError(RuntimeError):
    """The holdout window was requested outside the single-use rules."""


class FamilyStateError(RuntimeError):
    """Unknown family, invalid transition or forbidden operation for its state."""


def canonical_hash(value: Any) -> str:
    payload = json.dumps(value, sort_keys=True, default=str, separators=(",", ":"))
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def data_fingerprint(data: Mapping[str, Mapping[str, pd.DataFrame]]) -> str:
    parts = []
    for symbol in sorted(data):
        for tf in sorted(data[symbol]):
            df = data[symbol][tf]
            digest = hashlib.sha256(pd.util.hash_pandas_object(df, index=True).values.tobytes()).hexdigest()
            parts.append(f"{symbol}:{tf}:{digest[:16]}")
    return hashlib.sha256("|".join(parts).encode("utf-8")).hexdigest()[:24]


@dataclass(frozen=True)
class Candidate:
    """What is being evaluated: a canonical, hashable configuration."""

    name: str
    config: Mapping[str, Any]

    @property
    def candidate_hash(self) -> str:
        return canonical_hash({"name": self.name, "config": self.config})[:24]


@dataclass(frozen=True)
class TrialWindow:
    role: str
    start: datetime | None = None
    end: datetime | None = None

    def __post_init__(self) -> None:
        if self.role not in WINDOW_ROLES:
            raise ValueError(f"window role must be one of {WINDOW_ROLES}, got {self.role!r}")


@dataclass
class TrialOutcome:
    """What a run returns: metrics plus per-trade net returns (R) and close times."""

    metrics: dict[str, Any]
    trade_returns: list[float] = field(default_factory=list)
    trade_closed_at: list[datetime | None] = field(default_factory=list)


@dataclass
class TrialRecord:
    trial_id: str
    family_id: str
    candidate_name: str
    candidate_hash: str
    candidate_config: dict[str, Any]
    scenario: str
    data_hash: str
    window: dict[str, Any]
    origin: str
    commit: str
    worktree_dirty: bool
    created_at: str
    status: str  # "ok" | "invalid_leakage" | "error"
    metrics: dict[str, Any] = field(default_factory=dict)
    trade_returns: list[float] = field(default_factory=list)
    daily_returns: dict[str, float] = field(default_factory=dict)
    error: str | None = None

    @property
    def counts(self) -> bool:
        """Only completed evaluations count toward the search size."""
        return self.status == "ok"


def _git_state() -> tuple[str, bool]:
    try:
        commit = subprocess.run(
            ["git", "rev-parse", "HEAD"], cwd=ROOT, capture_output=True, text=True, timeout=10, check=False
        ).stdout.strip()
        dirty = bool(
            subprocess.run(
                ["git", "status", "--porcelain", "--untracked-files=no"],
                cwd=ROOT,
                capture_output=True,
                text=True,
                timeout=10,
                check=False,
            ).stdout.strip()
        )
        return commit or "unknown", dirty
    except (OSError, subprocess.SubprocessError):
        return "unknown", True


def daily_returns(returns: Sequence[float], closed_at: Sequence[datetime | None]) -> dict[str, float]:
    """Sum of trade returns per UTC calendar day of the close."""
    out: dict[str, float] = {}
    for value, when in zip(returns, closed_at):
        if when is None:
            continue
        day = pd.Timestamp(when).date().isoformat()
        out[day] = out.get(day, 0.0) + float(value)
    return dict(sorted(out.items()))


class TrialLedger:
    """JSONL store: ``trials.jsonl`` (one line per trial) and ``families.jsonl`` (events)."""

    def __init__(self, directory: str | Path | None = None) -> None:
        env = os.environ.get("TRIAL_LEDGER_DIR")
        self.directory = Path(directory or env or DEFAULT_LEDGER_DIR)
        self.trials_path = self.directory / "trials.jsonl"
        self.families_path = self.directory / "families.jsonl"

    # ------------------------------------------------------------------ storage
    def _append(self, path: Path, row: Mapping[str, Any]) -> None:
        try:
            self.directory.mkdir(parents=True, exist_ok=True)
            with path.open("a", encoding="utf-8") as handle:
                handle.write(json.dumps(row, sort_keys=True, default=str) + "\n")
                handle.flush()
                os.fsync(handle.fileno())
        except OSError as exc:
            raise LedgerUnavailableError(f"cannot write trial ledger at {path}: {exc}") from exc

    @staticmethod
    def _read(path: Path) -> list[dict[str, Any]]:
        if not path.is_file():
            return []
        rows = []
        for line in path.read_text(encoding="utf-8").splitlines():
            if line.strip():
                rows.append(json.loads(line))
        return rows

    def trials(self, family_id: str | None = None) -> list[TrialRecord]:
        rows = [TrialRecord(**row) for row in self._read(self.trials_path)]
        return [r for r in rows if family_id is None or r.family_id == family_id]

    # ------------------------------------------------------------------ families
    def family_state(self, family_id: str) -> dict[str, Any]:
        state: dict[str, Any] = {
            "family_id": family_id,
            "registered": family_id.startswith(EXPLORATORY_PREFIX),
            "preregistered": False,
            "hypothesis": None,
            "frozen": False,
            "arms": [],
            "invalidated": None,
        }
        for event in self._read(self.families_path):
            if event.get("family_id") != family_id:
                continue
            kind = event.get("event")
            if kind == "register":
                state.update(registered=True, preregistered=True, hypothesis=event.get("hypothesis"))
            elif kind == "freeze":
                state.update(frozen=True, arms=list(event.get("arms", [])))
            elif kind == "invalidate":
                state["invalidated"] = event.get("reason")
        return state

    def register_family(self, family_id: str, hypothesis: str, *, clock: Clock | None = None) -> None:
        if family_id.startswith(EXPLORATORY_PREFIX):
            raise FamilyStateError("exploratory families are implicit and cannot be pre-registered")
        if self.family_state(family_id)["preregistered"]:
            raise FamilyStateError(f"family {family_id!r} is already registered")
        if self.trials(family_id):
            raise FamilyStateError(f"family {family_id!r} already has trials; pre-registration must come first")
        self._append(
            self.families_path,
            {"event": "register", "family_id": family_id, "hypothesis": hypothesis, "at": _now(clock)},
        )

    def freeze_family(self, family_id: str, arms: Sequence[str], *, clock: Clock | None = None) -> None:
        state = self.family_state(family_id)
        if not state["registered"]:
            raise FamilyStateError(f"family {family_id!r} is not registered")
        if state["frozen"]:
            raise FamilyStateError(f"family {family_id!r} is already frozen with arms {state['arms']}")
        if not arms:
            raise FamilyStateError("a frozen family needs at least one arm")
        self._append(
            self.families_path,
            {"event": "freeze", "family_id": family_id, "arms": sorted(set(arms)), "at": _now(clock)},
        )

    def invalidate_family(self, family_id: str, reason: str, *, clock: Clock | None = None) -> None:
        self._append(
            self.families_path, {"event": "invalidate", "family_id": family_id, "reason": reason, "at": _now(clock)}
        )


def _now(clock: Clock | None) -> str:
    return resolve_clock(clock).now().isoformat()


def _check_holdout(ledger: TrialLedger, family_id: str, candidate_hash: str, scenario: str) -> None:
    state = ledger.family_state(family_id)
    if state["invalidated"]:
        raise HoldoutViolationError(f"family {family_id!r} is invalidated: {state['invalidated']}")
    if not state["frozen"]:
        raise HoldoutViolationError(f"family {family_id!r} must be frozen before the holdout is evaluated")
    if candidate_hash not in state["arms"]:
        raise HoldoutViolationError(
            f"candidate {candidate_hash} is not a frozen arm of {family_id!r}; new candidates after the "
            "freeze would turn the holdout into another search"
        )
    for trial in ledger.trials(family_id):
        if (
            trial.window.get("role") == "holdout"
            and trial.candidate_hash == candidate_hash
            and trial.scenario == scenario
            and trial.status == "ok"
        ):
            raise HoldoutViolationError(
                f"candidate {candidate_hash} was already evaluated on the holdout ({scenario}); it is single-use"
            )


def evaluate_candidate(
    *,
    candidate: Candidate,
    family_id: str,
    window: TrialWindow,
    data: Mapping[str, Mapping[str, pd.DataFrame]],
    run: Callable[[Mapping[str, Mapping[str, pd.DataFrame]]], TrialOutcome],
    ledger: TrialLedger,
    origin: str = "script",
    scenario: str = "base",
    clock: Clock | None = None,
) -> TrialRecord:
    """Run one evaluation and record it. The only path that returns strategy metrics."""
    if origin not in ORIGINS:
        raise ValueError(f"origin must be one of {ORIGINS}")
    state = ledger.family_state(family_id)
    if not state["registered"]:
        raise FamilyStateError(
            f"family {family_id!r} is not registered; register the hypothesis first or use "
            f"'{EXPLORATORY_PREFIX}<slug>'"
        )
    if window.role == "holdout":
        _check_holdout(ledger, family_id, candidate.candidate_hash, scenario)

    commit, dirty = _git_state()
    data_hash = data_fingerprint(data)
    base = {
        "family_id": family_id,
        "candidate_name": candidate.name,
        "candidate_hash": candidate.candidate_hash,
        "candidate_config": json.loads(json.dumps(candidate.config, default=str)),
        "scenario": scenario,
        "data_hash": data_hash,
        "window": {
            "role": window.role,
            "start": window.start.isoformat() if window.start else None,
            "end": window.end.isoformat() if window.end else None,
        },
        "origin": origin,
        "commit": commit,
        "worktree_dirty": dirty,
        "created_at": _now(clock),
    }

    def _record(status: str, **extra: Any) -> TrialRecord:
        trial_id = "TR-" + canonical_hash({**base, "status": status, **extra})[:12]
        record = TrialRecord(trial_id=trial_id, status=status, **base, **extra)
        ledger._append(ledger.trials_path, asdict(record))
        return record

    try:
        outcome = run(data)
    except FutureDataAccessError as exc:
        _record("invalid_leakage", error=str(exc))
        raise
    except Exception as exc:
        _record("error", error=f"{type(exc).__name__}: {exc}")
        raise

    returns = [float(r) for r in outcome.trade_returns]
    return _record(
        "ok",
        metrics=json.loads(json.dumps(outcome.metrics, default=str)),
        trade_returns=returns,
        daily_returns=daily_returns(returns, outcome.trade_closed_at),
    )


__all__ = [
    "Candidate",
    "FamilyStateError",
    "HoldoutViolationError",
    "LedgerUnavailableError",
    "TrialLedger",
    "TrialOutcome",
    "TrialRecord",
    "TrialWindow",
    "canonical_hash",
    "data_fingerprint",
    "evaluate_candidate",
]
