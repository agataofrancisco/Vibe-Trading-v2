from __future__ import annotations

"""Health and observability API endpoints (harden-operator-controls-and-observability)."""

from fastapi import APIRouter, Depends

from backend.api.auth import (
    AuthIdentity,
    require_mutation,
    require_role,
)
from backend.api.health import (
    HEALTH_HEALTHY,
    HEALTH_UNKNOWN,
    build_system_health,
    health_registry,
    metrics_registry,
)

router = APIRouter(prefix="/health", tags=["health"])


@router.get("")
async def system_health(identity: AuthIdentity = Depends(require_role("viewer"))) -> dict:
    """Return aggregate system health.

    Never reports UNKNOWN metrics as healthy. Liveness is separate from
    readiness; new_entry_ready is UNKNOWN when any critical component is
    unhealthy or unknown.
    """
    health = build_system_health()
    return {
        "liveness": health.liveness,
        "readiness": health.readiness,
        "recovery_only": health.recovery_only,
        "new_entry_ready": health.new_entry_ready,
        "components": [
            {
                "name": c.name,
                "status": c.status,
                "detail": c.detail,
                "last_checked": c.last_checked,
            }
            for c in health.components
        ],
        "timestamp": health.timestamp,
    }


@router.get("/components/{name}")
async def component_health(
    name: str, identity: AuthIdentity = Depends(require_role("viewer"))
) -> dict:
    """Return health for a single component."""
    result = health_registry.check_all().get(name)
    if result is None:
        # Also check snapshot for stale results
        result = health_registry.snapshot().get(name)
    if result is None:
        from fastapi import HTTPException

        raise HTTPException(status_code=404, detail=f"Component {name} not found")
    return {
        "name": result.name,
        "status": result.status,
        "detail": result.detail,
        "last_checked": result.last_checked,
    }


@router.get("/metrics")
async def system_metrics(identity: AuthIdentity = Depends(require_role("viewer"))) -> dict:
    """Return current metrics snapshot."""
    return metrics_registry.snapshot()


@router.get("/ready")
async def readiness() -> dict:
    """Lightweight readiness check (no auth, for load balancers).

    Returns 200 when readiness is healthy, 503 otherwise.
    """
    from fastapi import HTTPException

    health = build_system_health()
    if health.readiness == HEALTH_HEALTHY:
        return {"status": "ready"}
    raise HTTPException(
        status_code=503,
        detail={
            "status": "not_ready",
            "readiness": health.readiness,
            "new_entry_ready": health.new_entry_ready,
        },
    )


@router.get("/live")
async def liveness() -> dict:
    """Lightweight liveness check (no auth, for load balancers).

    Returns 200 when the process is alive.
    """
    from fastapi import HTTPException

    health = build_system_health()
    if health.liveness == HEALTH_HEALTHY:
        return {"status": "alive"}
    raise HTTPException(status_code=503, detail={"status": "not_alive"})


# Register default metrics
metrics_registry.gauge("uptime_seconds", 0.0, labels={"component": "runtime"})


__all__ = ["router"]
