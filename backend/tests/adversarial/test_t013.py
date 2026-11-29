"""T013: Account change during inference invalidates the candidate."""

from __future__ import annotations

from backend.domain.models import BrokerStatus, StrategyAnalysis
from backend.services.execution_engine import ctrader_dispatch_binding_error


def _analysis(account_id: int | None = 101, account_type: str | None = "demo") -> StrategyAnalysis:
    return StrategyAnalysis(
        symbol="EURUSD",
        timeframe="M5",
        strategy="multi_agent",
        signal="long",
        context={"ctrader_binding": {"account_id": account_id, "account_type": account_type, "venue": "ctrader"}},
    )


def _broker(**updates) -> BrokerStatus:
    values = {
        "connected": True,
        "socket_connected": True,
        "account_authorized": True,
        "symbols_loaded": 1,
        "open_positions": 0,
        "pending_orders": 0,
        "ready": True,
        "broker_mode": "demo",
        "account_id": 101,
        "account_type": "demo",
        "active_host_type": "demo",
        "account_verified": True,
        "execution_ready": True,
    }
    values.update(updates)
    return BrokerStatus(**values)


def test_t013_account_changed_invalidates_candidate() -> None:
    assert ctrader_dispatch_binding_error(_analysis(), _broker(account_id=202)) == "ACCOUNT_CHANGED"


def test_t013_environment_changed_invalidates_candidate() -> None:
    assert (
        ctrader_dispatch_binding_error(
            _analysis(),
            _broker(account_type="live", active_host_type="live"),
        )
        == "ENVIRONMENT_CHANGED"
    )


def test_t013_unknown_or_switching_binding_fails_closed() -> None:
    assert ctrader_dispatch_binding_error(_analysis(None, None), _broker()) == "ACCOUNT_BINDING_UNKNOWN"
    assert (
        ctrader_dispatch_binding_error(_analysis(), _broker(account_switch_in_progress=True))
        == "ACCOUNT_SWITCH_IN_PROGRESS"
    )
    assert (
        ctrader_dispatch_binding_error(_analysis(), _broker(account_authorized=False))
        == "ACCOUNT_BINDING_UNVERIFIED"
    )


def test_t013_identical_verified_binding_is_dispatchable() -> None:
    assert ctrader_dispatch_binding_error(_analysis(), _broker()) is None
