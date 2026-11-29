from __future__ import annotations

import pytest
from pydantic import ValidationError

from backend.domain.models import EngineConfig


def test_multi_agent_defaults_are_safe(monkeypatch) -> None:
    monkeypatch.delenv("AGENT_JEV_MODE", raising=False)
    config = EngineConfig()
    assert config.multi_agent_enabled is False
    assert config.jev_mode == "deterministic"
    assert config.agent_enabled == {"scalper": True, "day_trader": True, "swing": True}
    assert config.agent_min_quality["scalper"] == 65.0
    assert config.agent_min_confidence["swing"] == 0.50
    assert config.agent_risk_budget_pct["swing"] == 1.5
    assert config.agent_max_trades_per_day["day_trader"] == 5
    assert config.agent_max_concurrent["scalper"] == 1
    assert config.max_drawdown_from_hwm_pct == 8.0
    assert config.max_total_exposure_pct == 30.0
    assert config.max_correlated_exposure_pct == 15.0
    assert config.max_spread_bps == 8.0
    assert config.flatten_on_kill_switch is False
    assert "USD" in config.correlation_groups


def test_legacy_config_loads_with_multi_agent_defaults() -> None:
    config = EngineConfig.model_validate({"enabled": True, "watchlist": []})
    assert config.enabled is True
    assert config.multi_agent_enabled is False
    assert config.agent_symbols


def test_jev_mode_reads_environment_default(monkeypatch) -> None:
    monkeypatch.setenv("AGENT_JEV_MODE", "hybrid")
    assert EngineConfig().jev_mode == "hybrid"

    monkeypatch.setenv("AGENT_JEV_MODE", "not-a-mode")
    assert EngineConfig().jev_mode == "deterministic"


def test_multi_agent_config_round_trips() -> None:
    config = EngineConfig(
        multi_agent_enabled=True,
        jev_mode="hybrid",
        jev_min_probability=0.6,
        agent_enabled={"scalper": False, "day_trader": True, "swing": True},
    )
    restored = EngineConfig.model_validate(config.model_dump())
    assert restored.multi_agent_enabled is True
    assert restored.jev_mode == "hybrid"
    assert restored.jev_min_probability == 0.6
    assert restored.agent_enabled["scalper"] is False


@pytest.mark.parametrize(
    "field,value",
    [
        ("jev_min_probability", -0.1),
        ("jev_min_probability", 1.1),
        ("max_drawdown_from_hwm_pct", 0),
        ("max_total_exposure_pct", 101),
        ("max_correlated_exposure_pct", 0),
        ("max_spread_bps", -1),
    ],
)
def test_multi_agent_config_rejects_invalid_limits(field: str, value: float) -> None:
    with pytest.raises(ValidationError):
        EngineConfig(**{field: value})
