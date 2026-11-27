from __future__ import annotations

"""Operational health and observability (harden-operator-controls-and-observability).

Exposes liveness/readiness/recovery-only/new-entry-ready health states by layer,
plus actionable metrics. Health is never reported as healthy when a dependency
is unknown - it reports UNKNOWN instead.
"""

import os
import threading
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any, Callable

from backend.config import SETTINGS


# ---------------------------------------------------------------------------
# Health states
# ---------------------------------------------------------------------------

HEALTH_LIVENESS = "liveness"
HEALTH_READINESS = "readiness"
HEALTH_RECOVERY_ONLY = "recovery_only"
HEALTH_NEW_ENTRY_READY = "new_entry_ready"
HEALTH_UNKNOWN = "UNKNOWN"
HEALTH_HEALTHY = "healthy"
HEALTH_UNHEALTHY = "unhealthy"
HEALTH_DEGRADED = "degraded"


# ---------------------------------------------------------------------------
# Component health
# ---------------------------------------------------------------------------


@dataclass
class ComponentHealth:
    name: str
    status: str  # healthy | unhealthy | degraded | unknown
    detail: str = ""
    last_checked: str = field(
        default_factory=lambda: datetime.now(UTC).replace(tzinfo=None).isoformat()
    )


@dataclass
class SystemHealth:
    liveness: str
    readiness: str
    recovery_only: str
    new_entry_ready: str
    components: list[ComponentHealth] = field(default_factory=list)
    timestamp: str = field(
        default_factory=lambda: datetime.now(UTC).replace(tzinfo=None).isoformat()
    )


# ---------------------------------------------------------------------------
# Health check registry
# ---------------------------------------------------------------------------

HealthCheck = Callable[[], ComponentHealth]


class HealthRegistry:
    """Registry of component health checks with freshness tracking."""

    def __init__(self) -> None:
        self._checks: dict[str, HealthCheck] = {}
        self._lock = threading.Lock()
        self._last_results: dict[str, ComponentHealth] = {}
        self._stale_after_sec = 60.0

    def register(self, name: str, check: HealthCheck) -> None:
        with self._lock:
            self._checks[name] = check

    def unregister(self, name: str) -> None:
        with self._lock:
            self._checks.pop(name, None)
            self._last_results.pop(name, None)

    def check_all(self) -> dict[str, ComponentHealth]:
        results: dict[str, ComponentHealth] = {}
        now = datetime.now(UTC).replace(tzinfo=None)
        with self._lock:
            checks = dict(self._checks)
        for name, check in checks.items():
            try:
                result = check()
                # Stamp freshness
                result.last_checked = now.isoformat()
                results[name] = result
                self._last_results[name] = result
            except Exception as exc:  # pragma: no cover - defensive
                results[name] = ComponentHealth(
                    name=name,
                    status=HEALTH_UNKNOWN,
                    detail=f"check raised: {exc}",
                    last_checked=now.isoformat(),
                )
                self._last_results[name] = results[name]
        return results

    def snapshot(self) -> dict[str, ComponentHealth]:
        """Return last known results (may be stale)."""
        with self._lock:
            return dict(self._last_results)

    def is_fresh(self, name: str, max_age_sec: float | None = None) -> bool:
        max_age = max_age_sec if max_age_sec is not None else self._stale_after_sec
        with self._lock:
            result = self._last_results.get(name)
        if result is None:
            return False
        try:
            checked = datetime.fromisoformat(result.last_checked)
        except (ValueError, TypeError):
            return False
        age = (datetime.now(UTC).replace(tzinfo=None) - checked).total_seconds()
        return age <= max_age


# Singleton registry
health_registry = HealthRegistry()


# ---------------------------------------------------------------------------
# System health composition
# ---------------------------------------------------------------------------


def _worst(statuses: list[str]) -> str:
    """Return the worst health status among a list."""
    order = {
        HEALTH_UNKNOWN: 0,
        HEALTH_UNHEALTHY: 1,
        HEALTH_DEGRADED: 2,
        HEALTH_HEALTHY: 3,
    }
    worst = HEALTH_HEALTHY
    for s in statuses:
        if order.get(s, 0) < order.get(worst, 3):
            worst = s
    return worst


def build_system_health() -> SystemHealth:
    """Build the aggregate system health.

    Liveness: is the process alive?
    Readiness: can the process serve traffic?
    Recovery-only: are we in recovery mode (no new entries)?
    New-entry-ready: can we safely open new positions?
    """
    results = health_registry.check_all()
    component_statuses = [c.status for c in results.values()]

    # Liveness: process is running if we can answer
    liveness = HEALTH_HEALTHY

    # Readiness: all components healthy or degraded
    readiness = _worst(component_statuses) if component_statuses else HEALTH_UNKNOWN

    # Recovery-only: any critical component unhealthy
    critical_unhealthy = any(
        c.status == HEALTH_UNHEALTHY for c in results.values()
    )
    recovery_only = HEALTH_UNHEALTHY if critical_unhealthy else HEALTH_HEALTHY

    # New-entry-ready: readiness must be healthy AND no critical unhealthy
    if readiness == HEALTH_UNKNOWN or critical_unhealthy:
        new_entry_ready = HEALTH_UNKNOWN
    elif readiness == HEALTH_HEALTHY:
        new_entry_ready = HEALTH_HEALTHY
    else:
        new_entry_ready = HEALTH_DEGRADED

    return SystemHealth(
        liveness=liveness,
        readiness=readiness,
        recovery_only=recovery_only,
        new_entry_ready=new_entry_ready,
        components=list(results.values()),
    )


# ---------------------------------------------------------------------------
# Metrics registry
# ---------------------------------------------------------------------------


@dataclass
class MetricPoint:
    name: str
    value: float
    labels: dict[str, str] = field(default_factory=dict)
    timestamp: str = field(
        default_factory=lambda: datetime.now(UTC).replace(tzinfo=None).isoformat()
    )


class MetricsRegistry:
    """Simple in-memory metrics registry."""

    def __init__(self) -> None:
        self._gauges: dict[str, float] = {}
        self._counters: dict[str, float] = {}
        self._labels: dict[str, dict[str, str]] = {}
        self._lock = threading.Lock()

    def gauge(self, name: str, value: float, labels: dict[str, str] | None = None) -> None:
        with self._lock:
            self._gauges[name] = float(value)
            if labels:
                self._labels[name] = labels

    def counter(self, name: str, value: float = 1.0, labels: dict[str, str] | None = None) -> None:
        with self._lock:
            self._counters[name] = self._counters.get(name, 0.0) + float(value)
            if labels:
                self._labels[name] = labels

    def snapshot(self) -> dict[str, Any]:
        with self._lock:
            return {
                "gauges": dict(self._gauges),
                "counters": dict(self._counters),
                "labels": dict(self._labels),
            }


# Singleton metrics registry
metrics_registry = MetricsRegistry()


# ---------------------------------------------------------------------------
# Default health checks
# ---------------------------------------------------------------------------


def _check_config_loaded() -> ComponentHealth:
    try:
        from backend.config import SETTINGS  # noqa: F401
        return ComponentHealth(name="config", status=HEALTH_HEALTHY, detail="config loaded")
    except Exception as exc:  # pragma: no cover - defensive
        return ComponentHealth(name="config", status=HEALTH_UNHEALTHY, detail=str(exc))


def _check_database() -> ComponentHealth:
    try:
        from backend.storage.db import get_db

        with get_db() as conn:
            conn.execute("SELECT 1")
        return ComponentHealth(name="database", status=HEALTH_HEALTHY, detail="db reachable")
    except Exception as exc:  # pragma: no cover - defensive
        return ComponentHealth(name="database", status=HEALTH_UNKNOWN, detail=str(exc))


def _check_broker() -> ComponentHealth:
    try:
        from backend.services.broker import get_broker_status

        status = get_broker_status()
        if status.get("ok"):
            return ComponentHealth(name="broker", status=HEALTH_HEALTHY, detail="broker ok")
        return ComponentHealth(
            name="broker", status=HEALTH_DEGRADED, detail=str(status.get("reason"))
        )
    except Exception as exc:  # pragma: no cover - defensive
        return ComponentHealth(name="broker", status=HEALTH_UNKNOWN, detail=str(exc))


# Register default checks
health_registry.register("config", _check_config_loaded)
health_registry.register("database", _check_database)
health_registry.register("broker", _check_broker)


__all__ = [
    "HEALTH_LIVENESS",
    "HEALTH_READINESS",
    "HEALTH_RECOVERY_ONLY",
    "HEALTH_NEW_ENTRY_READY",
    "HEALTH_UNKNOWN",
    "HEALTH_HEALTHY",
    "HEALTH_UNHEALTHY",
    "HEALTH_DEGRADED",
    "ComponentHealth",
    "SystemHealth",
    "HealthRegistry",
    "MetricPoint",
    "MetricsRegistry",
    "health_registry",
    "metrics_registry",
    "build_system_health",
    "_check_config_loaded",
    "_check_database",
    "_check_broker",
]
