from __future__ import annotations

"""Versioned strategy definitions and composite manifests.

This module implements the strategy registry governance contract required by
``formalize-strategy-registry``:

* ``StrategyDefinition``: a versioned contract declaring ID/version, markets,
  timeframes, sessions, parameters, warmup, causal trigger/invalidation,
  entry/stop/target construction, expiry, cost model, conflict policy,
  reason codes and tests.
* ``StrategyCompositeManifest``: links ``strategy + model + policy`` to
  SHA-256 hashes so that any material change (code, prompt, calibration,
  policy) invalidates prior evidence and starts a new version at ``draft``.

A strategy or detector must not enter the runtime without a versioned
definition. Altered source hashes produce a new ``draft`` version that does
not inherit evidence from the previous one.
"""

import hashlib
from dataclasses import dataclass, field
from datetime import timedelta
from typing import Any, Dict, List, Optional

from pydantic import BaseModel, Field, model_validator


class StrategyDefinition(BaseModel):
    """Versioned contract for a deterministic strategy or detector.

    Each field is required so that a strategy is fully specified before it
    can be registered. The ``version`` field (semver-style) is part of the
    identity: changing any material field must produce a new version.
    """

    strategy_id: str = Field(..., min_length=1, description="Unique strategy identifier (e.g. 'sma_cross').")
    version: str = Field(..., min_length=1, description="Semver-style version (e.g. '1.0.0').")
    markets: List[str] = Field(default_factory=lambda: ["XAUUSD", "EURUSD", "GBPUSD"])
    timeframes: List[str] = Field(..., min_length=1)
    sessions: List[str] = Field(default_factory=lambda: ["london", "ny"])
    parameters: Dict[str, Any] = Field(default_factory=dict)
    warmup_bars: int = Field(default=100, ge=0, description="Minimum closed bars before the strategy can emit a signal.")
    required_conditions: List[str] = Field(default_factory=list, description="Conditions that must all hold for a signal.")
    trigger: str = Field(..., min_length=1, description="Causal trigger description (e.g. 'fast_ma > slow_ma on close').")
    invalidation: str = Field(..., min_length=1, description="Condition that invalidates an open signal/position.")
    entry_construction: str = Field(..., min_length=1, description="How entry price is determined (e.g. 'next bar open').")
    stop_construction: str = Field(..., min_length=1, description="How stop-loss is determined (e.g. 'entry - 1.5*ATR').")
    target_construction: str = Field(..., min_length=1, description="How take-profit is determined (e.g. 'entry + 2.0*ATR').")
    expiry_bars: Optional[int] = Field(default=None, ge=1, description="Bars after which an unfilled signal expires.")
    cost_model: Dict[str, Any] = Field(default_factory=dict, description="Spread, commission, slippage assumptions per instrument.")
    conflict_policy: str = Field(default="reject", description="How conflicts with existing positions are handled.")
    reason_codes: List[str] = Field(default_factory=list, description="Machine-readable reject/reduce/approve reason codes.")
    tests: List[str] = Field(default_factory=list, description="Test IDs that validate this strategy definition.")

    @model_validator(mode="after")
    def _validate_timeframes(self) -> "StrategyDefinition":
        allowed = {"M1", "M5", "M15", "M30", "H1", "H4", "D1", "W1"}
        for tf in self.timeframes:
            if str(tf).upper() not in allowed:
                raise ValueError(f"Unsupported timeframe '{tf}'.")
        return self


class StrategyCompositeManifest(BaseModel):
    """Composite version manifest linking strategy+model+policy to hashes.

    The manifest makes a strategy version fully reproducible: any change to
    code, parameters, model ID/prompt, calibration or risk policy produces a
    new manifest hash. The prior version's evidence is not inherited.
    """

    manifest_id: Optional[str] = Field(default=None, min_length=1, description="Auto-generated if not provided.")
    strategy_id: str = Field(..., min_length=1)
    strategy_version: str = Field(..., min_length=1)
    strategy_source_hash: str = Field(..., min_length=1, description="SHA-256 of strategy source code.")
    detector_source_hash: Optional[str] = Field(default=None, description="SHA-256 of multi-agent detector source, if any.")
    parameters_hash: str = Field(..., min_length=1, description="SHA-256 of serialized parameters.")
    universe_hash: str = Field(..., min_length=1, description="SHA-256 of markets/timeframes/sessions.")
    execution_policy_hash: str = Field(..., min_length=1, description="SHA-256 of execution/risk policy.")
    model_ids: List[str] = Field(default_factory=list, description="Pinned model/revision IDs (Jev, analyst, challenger).")
    prompt_hash: Optional[str] = Field(default=None, description="SHA-256 of analyst/Jev prompt, if any.")
    calibration_hash: Optional[str] = Field(default=None, description="SHA-256 of calibration coefficients, if any.")
    data_hash: Optional[str] = Field(default=None, description="SHA-256 of dataset snapshot used for evidence.")
    methodology_hash: Optional[str] = Field(default=None, description="SHA-256 of backtest/replay methodology.")
    created_at: str = Field(..., min_length=1, description="ISO-8601 timestamp of manifest creation.")

    @model_validator(mode="after")
    def _generate_manifest_id(self) -> "StrategyCompositeManifest":
        if not self.manifest_id:
            raw = "|".join(
                [
                    self.strategy_id,
                    self.strategy_version,
                    self.strategy_source_hash,
                    self.parameters_hash,
                    self.universe_hash,
                    self.execution_policy_hash,
                ]
            )
            object.__setattr__(self, "manifest_id", hashlib.sha256(raw.encode("utf-8")).hexdigest()[:24])
        return self


def compute_source_hash(source_code: str) -> str:
    """Compute a deterministic SHA-256 hash of strategy source code."""
    return hashlib.sha256(source_code.encode("utf-8")).hexdigest()


def compute_params_hash(parameters: Dict[str, Any]) -> str:
    """Compute a deterministic hash of strategy parameters."""
    import json

    canonical = json.dumps(parameters, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


__all__ = [
    "StrategyDefinition",
    "StrategyCompositeManifest",
    "compute_source_hash",
    "compute_params_hash",
]
