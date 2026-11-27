"""Tests for health module (harden-operator-controls-and-observability)."""

from datetime import UTC, datetime

import pytest

from backend.api.health import (
    ComponentHealth,
    HealthRegistry,
    MetricPoint,
    MetricsRegistry,
    SystemHealth,
    build_system_health,
    health_registry,
    metrics_registry,
)


def test_component_health_creation():
    c = ComponentHealth(
        name="db",
        status="healthy",
        detail="ok",
        last_checked=datetime(2026, 11, 26, 10, 0, tzinfo=UTC),
    )
    assert c.name == "db"
    assert c.status == "healthy"


def test_system_health_creation():
    h = SystemHealth(
        liveness="healthy",
        readiness="healthy",
        recovery_only="healthy",
        new_entry_ready="healthy",
        components=[],
    )
    assert h.liveness == "healthy"
    assert h.new_entry_ready == "healthy"


def test_health_registry_register_and_check():
    registry = HealthRegistry()
    calls = []

    def check_a():
        return ComponentHealth(name="a", status="healthy", detail="ok")

    def check_b():
        return ComponentHealth(name="b", status="unhealthy", detail="down")

    registry.register("a", check_a)
    registry.register("b", check_b)

    results = registry.check_all()
    assert results["a"].status == "healthy"
    assert results["b"].status == "unhealthy"


def test_health_registry_is_false_when_missing():
    registry = HealthRegistry()
    assert registry.is_fresh("nonexistent") is False


def test_metrics_registry_gauge_and_counter():
    m = MetricsRegistry()
    m.gauge("test_gauge", 42.0, labels={"env": "test"})
    m.counter("test_counter", 5.0)
    m.counter("test_counter", 3.0)

    snap = m.snapshot()
    assert snap["gauges"]["test_gauge"] == 42.0
    assert snap["counters"]["test_counter"] == 8.0


def test_build_system_health():
    health = build_system_health()
    assert health.liveness is not None
    assert health.readiness is not None
    assert health.recovery_only is not None
    assert health.new_entry_ready is not None
    assert isinstance(health.components, list)
    assert health.timestamp is not None


def test_worst_status():
    from backend.api.health import _worst

    assert _worst(["healthy", "healthy"]) == "healthy"
    assert _worst(["healthy", "degraded"]) == "degraded"
    assert _worst(["healthy", "unhealthy"]) == "unhealthy"
    assert _worst(["healthy", "unknown"]) == "unknown"
