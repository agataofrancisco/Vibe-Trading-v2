from __future__ import annotations

from typing import Dict, Literal, Optional

from pydantic import BaseModel, Field


class AgentEnableRequest(BaseModel):
    enabled: bool


class AgentRunOnceRequest(BaseModel):
    symbol: str = Field(..., min_length=1)
    execute: bool = False


class AgentConfigUpdate(BaseModel):
    multi_agent_enabled: Optional[bool] = None
    jev_mode: Optional[Literal["deterministic", "hybrid", "llm"]] = None
    jev_min_probability: Optional[float] = Field(default=None, ge=0.0, le=1.0)
    max_drawdown_from_hwm_pct: Optional[float] = Field(default=None, gt=0.0, le=100.0)
    max_total_exposure_pct: Optional[float] = Field(default=None, gt=0.0, le=100.0)
    max_correlated_exposure_pct: Optional[float] = Field(default=None, gt=0.0, le=100.0)
    max_spread_bps: Optional[float] = Field(default=None, ge=0.0)
    flatten_on_kill_switch: Optional[bool] = None
    agent_enabled: Optional[Dict[str, bool]] = None
    agent_min_quality: Optional[Dict[str, float]] = None
    agent_min_confidence: Optional[Dict[str, float]] = None
    agent_risk_budget_pct: Optional[Dict[str, float]] = None
    agent_daily_risk_budget_pct: Optional[Dict[str, float]] = None
    agent_max_trades_per_day: Optional[Dict[str, int]] = None
    agent_max_concurrent: Optional[Dict[str, int]] = None
    agent_max_consecutive_losses: Optional[Dict[str, int]] = None
