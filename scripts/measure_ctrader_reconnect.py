"""Measure one forced cTrader Demo transport reconnect without orders."""

from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path
from threading import Event

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


def measure(timeout_seconds: float = 60.0) -> dict[str, object]:
    from twisted.internet import reactor

    import backend.ctrader_client as ctd
    from scripts.backtest_multi_agent_ctrader import _connect

    _connect(timeout_sec=timeout_seconds)
    service = ctd.client
    first_connected_at = time.monotonic()
    dropped = Event()
    restart_error: list[str] = []

    def restart_service() -> None:
        try:
            ctd._stop_client_service(service)
            ctd._configure_client_callbacks(service)
            service.startService()
        except Exception as exc:  # pragma: no cover - depends on Twisted state
            restart_error.append(f"{type(exc).__name__}: {exc}")
        finally:
            dropped.set()

    reactor.callFromThread(restart_service)
    deadline = time.monotonic() + timeout_seconds
    disconnected_at: float | None = None
    reconnected_at: float | None = None
    while time.monotonic() < deadline:
        now = time.monotonic()
        if not ctd.is_connected() and disconnected_at is None:
            disconnected_at = now
        if disconnected_at is not None and ctd.is_connected() and ctd.is_authorized():
            reconnected_at = now
            break
        time.sleep(0.2)

    return {
        "research_only": True,
        "host_type": (ctd.HOST_TYPE or "demo").lower(),
        "account_id": int(ctd.ACCOUNT_ID or 0),
        "heartbeat_interval_seconds": ctd._TradeAgentTcpProtocol._HEARTBEAT_INTERVAL_SECONDS,
        "forced_disconnect_observed": disconnected_at is not None,
        "reconnected_and_authorized": reconnected_at is not None,
        "disconnect_to_authorized_seconds": (
            round(reconnected_at - disconnected_at, 3)
            if disconnected_at is not None and reconnected_at is not None
            else None
        ),
        "restart_error": restart_error[0] if restart_error else None,
        "orders_submitted": False,
        "measurement_seconds": round(time.monotonic() - first_connected_at, 3),
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--output",
        type=Path,
        default=Path("docs/research/ctrader_reconnect_20261202.json"),
    )
    parser.add_argument("--timeout", type=float, default=60.0)
    args = parser.parse_args()
    report = measure(args.timeout)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(report, indent=2))
    return 0 if report["reconnected_and_authorized"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
