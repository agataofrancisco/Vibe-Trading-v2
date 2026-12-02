"""Run an isolated, time-bounded Crypto Spot paper observation without the UI/API."""
from __future__ import annotations

import argparse
import json
import os
import signal
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path
from threading import Event
from typing import Any


def _utc_now() -> datetime:
    return datetime.now(UTC)


def _json_line(stream, row: dict[str, Any]) -> None:
    line = json.dumps(row, sort_keys=True, default=str)
    stream.write(line + "\n")
    stream.flush()
    print(line, flush=True)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run-id")
    parser.add_argument("--duration-hours", type=float, default=72)
    parser.add_argument("--interval-seconds", type=float, default=60)
    parser.add_argument("--database", required=True)
    parser.add_argument("--output", required=True)
    args = parser.parse_args()
    if args.duration_hours <= 0 or args.duration_hours > 168:
        parser.error("duration-hours must be in (0, 168]")
    if args.interval_seconds < 10:
        parser.error("interval-seconds must be at least 10")

    repo_root = Path(__file__).resolve().parents[1]
    sys.path.insert(0, str(repo_root))
    started = _utc_now()
    run_id = args.run_id or f"crypto-spot-forward-{started.strftime('%Y%m%d-%H%M%S')}"
    if not run_id.replace("-", "").replace("_", "").isalnum():
        parser.error("run-id may contain only letters, digits, dash and underscore")
    database_path = Path(args.database).resolve()
    output_path = Path(args.output).resolve()
    railway_volume = os.getenv("RAILWAY_VOLUME_MOUNT_PATH")
    if os.getenv("RAILWAY_ENVIRONMENT") and not railway_volume:
        parser.error("Railway worker requires a persistent volume mounted before startup")
    if railway_volume:
        volume_root = Path(railway_volume).resolve()
        if not database_path.is_relative_to(volume_root) or not output_path.is_relative_to(volume_root):
            parser.error("database and output must be stored inside RAILWAY_VOLUME_MOUNT_PATH")
    database_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.parent.mkdir(parents=True, exist_ok=True)

    # This runner is explicitly paper-only and does not load backend/.env.
    os.environ["CRYPTO_ENABLED"] = "true"
    os.environ["CRYPTO_BACKTEST_ENABLED"] = "false"
    os.environ.setdefault("CRYPTO_PAPER_KILL_SWITCH", "false")
    os.environ["CRYPTO_PAPER_DB"] = str(database_path)

    from backend.crypto.paper import CryptoPaperEngine
    from backend.crypto.providers import SPOT_SYMBOLS
    from backend.crypto.storage import CryptoPaperStore
    from backend.crypto.worker import CryptoPaperWorker

    experiment_id = f"forward-{run_id}"
    engine = CryptoPaperEngine(CryptoPaperStore(database_path))
    initial_cash = {1: 1, 5: 5, 10: 10}
    created_ms = int(_utc_now().timestamp() * 1000)
    wallets = []
    for symbol in SPOT_SYMBOLS:
        for amount in (1, 5, 10):
            wallet = engine.create_spot_wallet(symbol=symbol, initial_cash=initial_cash[amount],
                                               created_ms=created_ms, experiment_id=experiment_id)
            wallets.append(wallet["wallet_id"])

    stop_event = Event()
    signal.signal(signal.SIGTERM, lambda *_: stop_event.set())
    if hasattr(signal, "SIGBREAK"):
        signal.signal(signal.SIGBREAK, lambda *_: stop_event.set())

    worker = CryptoPaperWorker(engine, poll_interval_seconds=args.interval_seconds,
                               experiment_id=experiment_id)
    planned_end = started + timedelta(hours=args.duration_hours)
    manifest = {
        "schema_version": 1, "run_id": run_id, "experiment_id": experiment_id,
        "started_at_utc": started.isoformat(), "planned_end_at_utc": planned_end.isoformat(),
        "duration_hours": args.duration_hours, "poll_interval_seconds": args.interval_seconds,
        "symbols": list(SPOT_SYMBOLS), "starting_cash_usd": [1, 5, 10], "wallet_ids": wallets,
        "provider": "Binance public Spot market data", "credentials_used": False,
        "execution_enabled": False, "backtest_enabled": False,
        "database": str(database_path.relative_to(repo_root)) if database_path.is_relative_to(repo_root)
        else str(database_path),
        "limitations": [
            "Paper fills use public current BBO with visible-size checks; they are not exchange executions.",
            "No GMGN/on-chain market is included in this Spot observation.",
            "No profitability claim follows from a 72-hour forward sample.",
        ],
    }
    polls_written = 0
    with output_path.open("a", encoding="utf-8") as stream:
        _json_line(stream, {"event": "run_started", "manifest": manifest})
        worker.start()
        try:
            while not stop_event.is_set() and _utc_now() < planned_end:
                if stop_event.wait(min(args.interval_seconds, 30)):
                    break
                status = worker.status()
                now = _utc_now()
                actions = status.get("last_actions") or []
                counts: dict[str, int] = {}
                for wallet_row in actions:
                    for action in wallet_row.get("actions", []):
                        key = f"{action.get('action', 'unknown')}:{action.get('status', 'unknown')}"
                        counts[key] = counts.get(key, 0) + 1
                _json_line(stream, {
                    "event": "heartbeat", "at_utc": now.isoformat(),
                    "elapsed_seconds": round((now - started).total_seconds()),
                    "running": status["running"], "poll_count": status["poll_count"],
                    "last_poll_ms": status["last_poll_ms"], "last_error": status["last_error"],
                    "action_counts_last_poll": counts,
                })
                polls_written += 1
        finally:
            final_status = worker.stop(timeout_seconds=max(10, args.interval_seconds))
            _json_line(stream, {
                "event": "run_stopped", "at_utc": _utc_now().isoformat(),
                "reason": "planned_duration_complete" if _utc_now() >= planned_end else "stop_signal",
                "poll_count": final_status["poll_count"], "last_poll_ms": final_status["last_poll_ms"],
                "last_error": final_status["last_error"], "heartbeats_written": polls_written,
            })
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
