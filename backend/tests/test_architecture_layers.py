"""Layer contracts (architecture-fitness-gates).

The decision logic must stay testable and replayable: domain models, strategies,
pure features and the time/data core never reach for I/O, broker SDKs or the
HTTP layer. Checked by AST over every import (including imports inside
functions). Known exceptions are listed with their reason; the lists only shrink.
"""

from __future__ import annotations

import ast
from functools import lru_cache
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]

IO_LAYERS = ("backend.adapters", "backend.storage", "backend.api", "backend.services", "backend.ctrader_client")
NETWORK_LIBS = ("requests", "httpx", "aiohttp", "psycopg2", "urllib3", "websockets", "socket")
BROKER_SDKS = ("ctrader_open_api", "alpaca", "alpaca_trade_api", "twisted")

PURE_MODULES = (
    "backend.domain",
    "backend.core",
    "backend.strategies",
    "backend.agents.features",
    "backend.smc_features",
    "backend.research.statistics",
)
# Agent decision modules: no I/O layers. The shell modules below orchestrate I/O
# around the decision path and are the only agents allowed to touch it.
AGENT_SHELL_EXCEPTIONS = {
    "backend.agents.runtime": "live cycle: reserves risk and persists proposals",
    "backend.agents.snapshot": "fetches market data for the live snapshot",
    "backend.agents.global_replay": "uses CausalSnapshot data classes from services",
    "backend.agents.quant_evaluation": "reads broker reality and causal snapshot for statistical evaluation",
    "backend.agents.replay_pipeline": "reads broker reality and setup lifecycle for replay simulation",
}
# Broker SDKs live behind the broker boundary (and the process bootstrap).
BROKER_SDK_ALLOWED = {
    "backend.ctrader_client": "cTrader Open API transport",
    "backend.fetch_ctrader_history": "offline history download tool",
    "backend.app": "Twisted reactor bootstrap",
    "backend.prestart": "Twisted reactor bootstrap",
}
API_IMPORTERS_ALLOWED = ("backend.api", "backend.app", "backend.app_bootstrap", "backend.crypto.api")


@lru_cache(maxsize=1)
def module_imports() -> dict[str, frozenset[str]]:
    result: dict[str, frozenset[str]] = {}
    for path in sorted((ROOT / "backend").rglob("*.py")):
        rel = path.relative_to(ROOT).as_posix()
        if rel.startswith("backend/tests/"):
            continue
        module = rel[:-3].replace("/", ".").removesuffix(".__init__")
        found: set[str] = set()
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if isinstance(node, ast.Import):
                found.update(alias.name for alias in node.names)
            elif isinstance(node, ast.ImportFrom) and node.module and node.level == 0:
                found.add(node.module)
        result[module] = frozenset(found)
    return result


def _matches(name: str, prefixes) -> bool:
    return any(name == p or name.startswith(p + ".") for p in prefixes)


def _violations(selector, forbidden) -> dict[str, list[str]]:
    out = {}
    for module, imports in module_imports().items():
        if selector(module):
            bad = sorted(i for i in imports if forbidden(i))
            if bad:
                out[module] = bad
    return out


def test_pure_modules_do_not_touch_io_network_or_brokers():
    bad = _violations(
        lambda m: _matches(m, PURE_MODULES),
        lambda i: _matches(i, IO_LAYERS + ("backend.agents.runtime", "backend.agents.snapshot"))
        or i.split(".")[0] in NETWORK_LIBS + BROKER_SDKS,
    )
    assert not bad, (
        "Pure modules (domain, core, strategies, features, statistics) must not import I/O. "
        f"Pass the data in instead: {bad}"
    )


def test_domain_depends_only_on_domain_config_core():
    bad = _violations(
        lambda m: _matches(m, ("backend.domain",)),
        lambda i: i.startswith("backend.") and not _matches(i, ("backend.domain", "backend.config", "backend.core")),
    )
    assert not bad, f"backend.domain may only import backend.domain/config/core: {bad}"


def test_agent_decision_modules_stay_off_io():
    bad = _violations(
        lambda m: _matches(m, ("backend.agents",)) and m not in AGENT_SHELL_EXCEPTIONS,
        lambda i: _matches(i, IO_LAYERS),
    )
    assert not bad, (
        "Agent decision logic must not import services/storage/adapters/api. Move the I/O to the "
        f"caller (runtime/engine) and pass values in: {bad}"
    )


def test_shell_exception_list_only_shrinks():
    stale = sorted(
        m for m in AGENT_SHELL_EXCEPTIONS
        if not any(_matches(i, IO_LAYERS) for i in module_imports().get(m, frozenset()))
    )
    assert not stale, f"These agents no longer import I/O; remove them from AGENT_SHELL_EXCEPTIONS: {stale}"


def test_broker_sdks_stay_behind_the_broker_boundary():
    bad = _violations(
        lambda m: m not in BROKER_SDK_ALLOWED and not _matches(m, ("backend.adapters",)),
        lambda i: i.split(".")[0] in BROKER_SDKS,
    )
    assert not bad, f"Broker SDKs may only be imported by backend/adapters and the broker transport: {bad}"


def test_nothing_below_the_api_imports_the_api():
    bad = _violations(
        lambda m: not _matches(m, API_IMPORTERS_ALLOWED),
        lambda i: _matches(i, ("backend.api",)),
    )
    assert not bad, f"Only the HTTP layer and the app bootstrap may import backend.api: {bad}"
