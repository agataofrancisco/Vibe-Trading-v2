from backend.app import app


def _flatten(routes):
    for route in routes:
        original_router = getattr(route, "original_router", None)
        if original_router is not None:
            # Recurse: routers can include sub-routers (e.g. the health router).
            yield from _flatten(original_router.routes)
        elif hasattr(route, "path"):
            yield route


def _concrete_routes():
    """Flatten FastAPI's lazy included-router wrappers (nested) across versions."""
    yield from _flatten(app.routes)


def test_legacy_routes_remain_mounted():
    mounted_paths = {route.path for route in _concrete_routes()}
    assert "/api/health" in mounted_paths
    assert "/api/llm_status" in mounted_paths


def test_legacy_routes_are_not_duplicated():
    route_counts = {}
    for route in _concrete_routes():
        methods = frozenset((route.methods or set()) - {"HEAD", "OPTIONS"})
        key = (route.path, methods)
        route_counts[key] = route_counts.get(key, 0) + 1

    singleton_routes = [
        ("/api/health", frozenset({"GET"})),
        ("/api/llm_status", frozenset({"GET"})),
    ]
    for route_key in singleton_routes:
        assert route_counts.get(route_key) == 1
