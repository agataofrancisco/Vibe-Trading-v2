"""Download cTrader historical trendbars and cache them as CSV.

Read-only: this module never sends an order. It authenticates with the
credentials already configured for the project (Windows Credential Manager or
``backend/.env``) and writes one CSV per symbol/timeframe under
``data/ctrader_history``.

Usage (from the repository root):

    python -m backend.fetch_ctrader_history --symbols XAUUSD,EURUSD,GBPUSD \
        --timeframes M15,H1,H4 --days 60

The CSVs are consumed by :mod:`backend.run_backtest_real`.
"""

from __future__ import annotations

import argparse
import csv
import json
import os
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Iterable

from dotenv import find_dotenv, load_dotenv

# ``backend/calendar.py`` shadows the stdlib module when the CWD is ``backend``.
# Loading it as ``backend.calendar`` keeps the stdlib name free.
load_dotenv(find_dotenv() or "backend/.env")

from ctrader_open_api import Client, EndPoints, Protobuf, TcpProtocol
from ctrader_open_api.messages.OpenApiMessages_pb2 import (
    ProtoOAAccountAuthReq,
    ProtoOAApplicationAuthReq,
    ProtoOAGetTrendbarsReq,
    ProtoOASymbolByIdReq,
    ProtoOASymbolsListReq,
)
from ctrader_open_api.messages.OpenApiModelMessages_pb2 import ProtoOATrendbarPeriod
from twisted.internet import reactor
from twisted.internet.defer import inlineCallbacks

from backend.security.credential_store import get_ctrader_secret
from backend.core.clock import resolve_clock

PRICE_SCALE = 100_000.0
DEFAULT_OUTPUT_DIR = Path("data/ctrader_history")

# Conservative request windows. The server rejects ranges that are too wide for
# a given period; a failed request is split in half and retried, so these are
# only an optimisation.
CHUNK_DAYS: dict[str, int] = {
    "M1": 1,
    "M2": 3,
    "M3": 3,
    "M4": 3,
    "M5": 5,
    "M10": 7,
    "M15": 7,
    "M30": 7,
    "H1": 30,
    "H4": 90,
    "H12": 180,
    "D1": 365,
    "W1": 3650,
    "MN1": 3650,
}

PERIODS: dict[str, int] = {
    "M1": ProtoOATrendbarPeriod.M1,
    "M2": ProtoOATrendbarPeriod.M2,
    "M3": ProtoOATrendbarPeriod.M3,
    "M4": ProtoOATrendbarPeriod.M4,
    "M5": ProtoOATrendbarPeriod.M5,
    "M10": ProtoOATrendbarPeriod.M10,
    "M15": ProtoOATrendbarPeriod.M15,
    "M30": ProtoOATrendbarPeriod.M30,
    "H1": ProtoOATrendbarPeriod.H1,
    "H4": ProtoOATrendbarPeriod.H4,
    "H12": ProtoOATrendbarPeriod.H12,
    "D1": ProtoOATrendbarPeriod.D1,
    "W1": ProtoOATrendbarPeriod.W1,
    "MN1": ProtoOATrendbarPeriod.MN1,
}


class CTraderError(RuntimeError):
    """Raised when the broker returns an error envelope or a timeout."""


def _credential(name: str) -> str:
    value = get_ctrader_secret(name) or os.getenv(name)
    if not value:
        raise SystemExit(
            f"Credential {name} is not configured. Run "
            "`python scripts/manage_ctrader_credentials.py set` or set it in backend/.env."
        )
    return value


def _error_text(payload) -> str:
    return (
        f"{getattr(payload, 'errorCode', 'ERR')} "
        f"{getattr(payload, 'description', '').strip()}"
    ).strip()


def _extract(response):
    payload = Protobuf.extract(response)
    if payload.__class__.__name__ == "ProtoOAErrorRes":
        raise CTraderError(_error_text(payload))
    return payload


def _trendbar_rows(trendbars: Iterable, digits: int) -> list[dict[str, object]]:
    rows: list[dict[str, object]] = []
    for tb in trendbars:
        low = round(float(tb.low) / PRICE_SCALE, digits)
        open_price = round(float(tb.low + tb.deltaOpen) / PRICE_SCALE, digits)
        high = round(float(tb.low + tb.deltaHigh) / PRICE_SCALE, digits)
        close = round(float(tb.low + tb.deltaClose) / PRICE_SCALE, digits)
        opened_at = datetime.fromtimestamp(
            int(tb.utcTimestampInMinutes) * 60, tz=timezone.utc
        )
        rows.append(
            {
                "timestamp": opened_at.isoformat(),
                "open": open_price,
                "high": high,
                "low": low,
                "close": close,
                "volume": int(getattr(tb, "volume", 0) or 0),
            }
        )
    return rows


@inlineCallbacks
def _fetch_chunk(
    client: Client,
    *,
    account_id: int,
    symbol_id: int,
    digits: int,
    period: str,
    from_ms: int,
    to_ms: int,
    depth: int = 0,
) -> list[dict[str, object]]:
    request = ProtoOAGetTrendbarsReq(
        ctidTraderAccountId=account_id,
        symbolId=symbol_id,
        period=PERIODS[period],
        fromTimestamp=from_ms,
        toTimestamp=to_ms,
    )
    try:
        response = yield client.send(request, responseTimeoutInSeconds=60)
        payload = _extract(response)
    except Exception as exc:  # noqa: BLE001 - broker errors and timeouts
        if depth >= 6 or (to_ms - from_ms) <= 3_600_000:
            print(f"    [warn] {period} chunk {from_ms}->{to_ms} failed: {exc}")
            return []
        middle = from_ms + (to_ms - from_ms) // 2
        left = yield _fetch_chunk(
            client,
            account_id=account_id,
            symbol_id=symbol_id,
            digits=digits,
            period=period,
            from_ms=from_ms,
            to_ms=middle,
            depth=depth + 1,
        )
        right = yield _fetch_chunk(
            client,
            account_id=account_id,
            symbol_id=symbol_id,
            digits=digits,
            period=period,
            from_ms=middle,
            to_ms=to_ms,
            depth=depth + 1,
        )
        return left + right

    return _trendbar_rows(getattr(payload, "trendbar", []), digits)


@inlineCallbacks
def _download(
    *,
    symbols: list[str],
    timeframes: list[str],
    days: int,
    output_dir: Path,
) -> dict[str, object]:
    host_type = (os.getenv("CTRADER_HOST_TYPE") or "demo").strip().lower()
    if host_type not in {"demo", "live"}:
        raise SystemExit(f"Unsupported CTRADER_HOST_TYPE={host_type!r}")
    host = (
        EndPoints.PROTOBUF_LIVE_HOST
        if host_type == "live"
        else EndPoints.PROTOBUF_DEMO_HOST
    )

    client_id = _credential("CTRADER_CLIENT_ID")
    client_secret = _credential("CTRADER_CLIENT_SECRET")
    access_token = _credential("CTRADER_ACCESS_TOKEN")
    account_id = int(os.getenv("CTRADER_ACCOUNT_ID") or "0")
    if account_id <= 0:
        raise SystemExit("CTRADER_ACCOUNT_ID is not configured.")

    client = Client(host, EndPoints.PROTOBUF_PORT, TcpProtocol)
    client.startService()

    summary: dict[str, object] = {
        "host": host_type,
        "account_id": account_id,
        "downloaded_at": resolve_clock(None).now().replace(tzinfo=timezone.utc).isoformat(),
        "files": {},
    }

    try:
        yield client.send(
            ProtoOAApplicationAuthReq(
                clientId=client_id, clientSecret=client_secret
            ),
            responseTimeoutInSeconds=30,
        )
        print(f"[auth] application authorized on {host_type} host")

        yield client.send(
            ProtoOAAccountAuthReq(
                ctidTraderAccountId=account_id, accessToken=access_token
            ),
            responseTimeoutInSeconds=30,
        )
        print(f"[auth] account {account_id} authorized")

        symbols_payload = _extract(
            (
                yield client.send(
                    ProtoOASymbolsListReq(
                        ctidTraderAccountId=account_id,
                        includeArchivedSymbols=False,
                    ),
                    responseTimeoutInSeconds=30,
                )
            )
        )
        by_name = {
            str(s.symbolName).upper(): int(s.symbolId)
            for s in getattr(symbols_payload, "symbol", [])
        }
        print(f"[symbols] {len(by_name)} symbols available")

        wanted: dict[str, int] = {}
        for name in symbols:
            symbol_id = by_name.get(name.upper())
            if symbol_id is None:
                print(f"[warn] symbol {name} not offered by this broker; skipping")
                continue
            wanted[name.upper()] = symbol_id

        if not wanted:
            raise SystemExit("None of the requested symbols are available.")

        details_payload = _extract(
            (
                yield client.send(
                    ProtoOASymbolByIdReq(
                        ctidTraderAccountId=account_id,
                        symbolId=list(wanted.values()),
                    ),
                    responseTimeoutInSeconds=30,
                )
            )
        )
        digits_by_id = {
            int(s.symbolId): int(getattr(s, "digits", 5))
            for s in getattr(details_payload, "symbol", [])
        }

        to_dt = resolve_clock(None).now().replace(tzinfo=timezone.utc)
        from_dt = to_dt - timedelta(days=days)
        to_ms = int(to_dt.timestamp() * 1000)
        from_ms = int(from_dt.timestamp() * 1000)

        output_dir.mkdir(parents=True, exist_ok=True)

        for symbol, symbol_id in wanted.items():
            digits = digits_by_id.get(symbol_id, 5)
            for timeframe in timeframes:
                tf = timeframe.upper()
                if tf not in PERIODS:
                    raise SystemExit(f"Unsupported timeframe {timeframe!r}")

                chunk_days = CHUNK_DAYS[tf]
                rows: list[dict[str, object]] = []
                cursor = from_ms
                step_ms = chunk_days * 24 * 60 * 60 * 1000

                print(f"[download] {symbol} {tf} ({chunk_days}d chunks) ...")
                while cursor < to_ms:
                    end = min(cursor + step_ms, to_ms)
                    chunk = yield _fetch_chunk(
                        client,
                        account_id=account_id,
                        symbol_id=symbol_id,
                        digits=digits,
                        period=tf,
                        from_ms=cursor,
                        to_ms=end,
                    )
                    rows.extend(chunk)
                    cursor = end

                # Chunk boundaries can overlap; keep one bar per timestamp.
                unique = {str(row["timestamp"]): row for row in rows}
                ordered = sorted(unique.values(), key=lambda row: row["timestamp"])
                if not ordered:
                    print(f"  [warn] no bars returned for {symbol} {tf}")
                    continue

                path = output_dir / f"{symbol}_{tf}.csv"
                with path.open("w", newline="", encoding="utf-8") as handle:
                    writer = csv.DictWriter(
                        handle,
                        fieldnames=["timestamp", "open", "high", "low", "close", "volume"],
                    )
                    writer.writeheader()
                    writer.writerows(ordered)

                summary["files"][f"{symbol}_{tf}"] = {
                    "path": str(path),
                    "symbol": symbol,
                    "symbol_id": symbol_id,
                    "digits": digits,
                    "timeframe": tf,
                    "bars": len(ordered),
                    "from": ordered[0]["timestamp"],
                    "to": ordered[-1]["timestamp"],
                }
                print(
                    f"  [ok] {symbol} {tf}: {len(ordered)} bars "
                    f"{ordered[0]['timestamp']} -> {ordered[-1]['timestamp']}"
                )

        manifest_path = output_dir / "manifest.json"
        if manifest_path.exists():
            try:
                previous = json.loads(manifest_path.read_text(encoding="utf-8"))
                merged = dict(previous)
                merged.update(summary)
                merged["files"] = {
                    **previous.get("files", {}),
                    **summary.get("files", {}),
                }
                summary = merged
            except (json.JSONDecodeError, OSError):
                pass
        manifest_path.write_text(
            json.dumps(summary, indent=2, ensure_ascii=False), encoding="utf-8"
        )
        print(f"[done] manifest written to {manifest_path}")
        return summary
    finally:
        try:
            client.stopService()
        except Exception:  # pragma: no cover - defensive shutdown
            pass


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--symbols",
        default="XAUUSD,EURUSD,GBPUSD",
        help="Comma-separated cTrader symbol names",
    )
    parser.add_argument(
        "--timeframes",
        default="M15,H1,H4",
        help="Comma-separated timeframes (M1..MN1)",
    )
    parser.add_argument("--days", type=int, default=60, help="Days of history")
    parser.add_argument(
        "--output-dir",
        default=str(DEFAULT_OUTPUT_DIR),
        help="Destination directory for the CSV cache",
    )
    args = parser.parse_args(argv)

    symbols = [s.strip().upper() for s in args.symbols.split(",") if s.strip()]
    timeframes = [t.strip().upper() for t in args.timeframes.split(",") if t.strip()]

    outcome: dict[str, object] = {}

    def _finished(result):
        outcome.update(result)
        reactor.stop()

    def _failed(failure):
        print(f"[error] {failure.getErrorMessage()}", file=sys.stderr)
        reactor.stop()

    deferred = _download(
        symbols=symbols,
        timeframes=timeframes,
        days=args.days,
        output_dir=Path(args.output_dir),
    )
    deferred.addCallbacks(_finished, _failed)
    reactor.run()

    return 0 if outcome.get("files") else 1


if __name__ == "__main__":
    raise SystemExit(main())
