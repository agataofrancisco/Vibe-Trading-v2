"""Versioned strategy playbook contracts (Wave 2.1).

Each strategy carries a `PlaybookContract` with ID, version, markets,
timeframes, sessions, warmup bars, versioned `StrategyParameterSet`, state
machine, causal trigger, entry/stop/target formulas, expiry, invalidation,
costs, reason codes and fixtures. A strategy without a contract must not enter
the runtime or the evidence replay (`PLAYBOOK_CONTRACT_MISSING`).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass(frozen=True)
class StrategyParameterSet:
    """Versioned parameters for a strategy, treated as a research hypothesis."""

    strategy_id: str
    version: str  # e.g. "1.0.0"
    params: dict[str, Any]
    rationale: str = "initial_hypothesis"
    registered_at: str = ""
    frozen_before_holdout: bool = False

    def with_version(self, version: str, **changes: Any) -> "StrategyParameterSet":
        """Create a new parameter set with a new version (no evidence inherited)."""
        new_params = dict(self.params)
        new_params.update(changes)
        return StrategyParameterSet(
            strategy_id=self.strategy_id,
            version=version,
            params=new_params,
            rationale="parameter_change",
            frozen_before_holdout=self.frozen_before_holdout,
        )


@dataclass(frozen=True)
class PlaybookContract:
    """Complete mathematical contract for one strategy version."""

    strategy_id: str
    version: str  # e.g. "ict_po3@1.0.0" -> stored as version "1.0.0"
    markets: list[str]
    timeframes: list[str]
    sessions: list[str]
    warmup_bars: int
    parameters: StrategyParameterSet
    state_machine: dict[str, Any]  # states + transitions
    trigger: str  # causal trigger description
    entry_formula: str
    stop_formula: str
    target_formula: str
    expiry_bars: int | None
    invalidation: list[str]
    cost_model: dict[str, Any]
    reason_codes: list[str]
    fixtures: dict[str, list[dict[str, Any]]]  # positive/negative/edge cases

    def requires_version(self) -> str:
        return f"{self.strategy_id}@{self.version}"


# ---------------------------------------------------------------------------
# Registry
# ---------------------------------------------------------------------------

_PLAYBOOKS: dict[str, PlaybookContract] = {}


def register_playbook(contract: PlaybookContract) -> None:
    _PLAYBOOKS[contract.strategy_id] = contract


def get_playbook(strategy_id: str) -> PlaybookContract | None:
    return _PLAYBOOKS.get(strategy_id)


def list_playbooks() -> list[PlaybookContract]:
    return list(_PLAYBOOKS.values())


def require_playbook(strategy_id: str) -> PlaybookContract:
    """Return the contract or raise if missing."""
    contract = _PLAYBOOKS.get(strategy_id)
    if contract is None:
        raise KeyError(f"PLAYBOOK_CONTRACT_MISSING: {strategy_id}")
    return contract


__all__ = [
    "StrategyParameterSet",
    "PlaybookContract",
    "register_playbook",
    "get_playbook",
    "list_playbooks",
    "require_playbook",
]
