"""Capture cTrader Demo contract metadata for the FX discovery manifest.

Read-only: this requests account/symbol metadata only and never submits an
order.  Costs are intentionally not inferred from the contract response.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import tempfile
from datetime import UTC, datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


def _fetch_ticks(ctd, symbol_id: int, quote_type: str, start: datetime, end: datetime) -> list[tuple[int, float]]:
    """Fetch one quote side from cTrader's read-only historical tick endpoint."""
    import threading

    from ctrader_open_api.messages.OpenApiMessages_pb2 import ProtoOAGetTickDataReq
    from ctrader_open_api.messages.OpenApiModelMessages_pb2 import ProtoOAQuoteType

    event = threading.Event()
    result: list[tuple[int, float]] = []
    error: list[str] = []
    request = ProtoOAGetTickDataReq(
        ctidTraderAccountId=ctd.ACCOUNT_ID,
        symbolId=symbol_id,
        type=getattr(ProtoOAQuoteType, quote_type),
        fromTimestamp=int(start.timestamp() * 1000),
        toTimestamp=int(end.timestamp() * 1000),
    )

    def ok(response) -> None:
        payload = ctd.Protobuf.extract(response)
        if payload.__class__.__name__ == "ProtoOAErrorRes":
            error.append(f"{getattr(payload, 'errorCode', 'ERR')} {getattr(payload, 'description', '')}".strip())
        else:
            timestamp = 0
            tick = 0
            for index, item in enumerate(payload.tickData):
                if index == 0:
                    timestamp = int(item.timestamp)
                    tick = int(item.tick)
                else:
                    timestamp += int(item.timestamp)
                    tick += int(item.tick)
                result.append((timestamp, tick / 100_000.0))
        event.set()

    def failed(failure) -> None:
        error.append(str(failure))
        event.set()

    ctd.client.send(request, responseTimeoutInSeconds=30).addCallbacks(ok, failed)
    if not event.wait(35):
        raise TimeoutError(f"historical {quote_type} ticks timeout for symbol_id={symbol_id}")
    if error:
        raise RuntimeError(error[0])
    return result


def _historical_spread(ctd, symbol_id: int, *, days: int) -> dict[str, object]:
    """Measure matched bid/ask spread samples without inferring missing ticks."""
    if days <= 0:
        return {"status": "NOT_REQUESTED"}
    end = datetime.now(UTC)
    start = end - timedelta(days=days)
    bid: dict[int, float] = {}
    ask: dict[int, float] = {}
    cursor = start
    try:
        while cursor < end:
            chunk_end = min(cursor + timedelta(days=7), end)
            for timestamp, price in _fetch_ticks(ctd, symbol_id, "BID", cursor, chunk_end):
                bid[timestamp] = price
            for timestamp, price in _fetch_ticks(ctd, symbol_id, "ASK", cursor, chunk_end):
                ask[timestamp] = price
            cursor = chunk_end
    except Exception as exc:
        return {"status": "UNAVAILABLE", "reason": f"{type(exc).__name__}: {exc}"}

    common = sorted(set(bid).intersection(ask))
    spreads = [ask[timestamp] - bid[timestamp] for timestamp in common if ask[timestamp] >= bid[timestamp]]
    if not spreads:
        return {
            "status": "NO_MATCHED_BID_ASK_TICKS",
            "requested_days": days,
            "bid_samples": len(bid),
            "ask_samples": len(ask),
            "matched_samples": 0,
        }
    spreads.sort()
    median = spreads[len(spreads) // 2]
    midpoint = (bid[common[len(common) // 2]] + ask[common[len(common) // 2]]) / 2.0
    return {
        "status": "OBSERVED",
        "requested_days": days,
        "bid_samples": len(bid),
        "ask_samples": len(ask),
        "matched_samples": len(spreads),
        "spread_price_median": median,
        "spread_price_p95": spreads[min(len(spreads) - 1, int(len(spreads) * 0.95))],
        "spread_bps_median": median / midpoint * 10_000.0 if midpoint else None,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--symbols", default="EURUSD,USDJPY,GBPUSD,USDCAD,AUDUSD,USDCHF")
    parser.add_argument(
        "--output", type=Path,
        default=ROOT / "docs" / "research" / "ctrader_forex_contract_snapshot.json",
    )
    parser.add_argument("--tick-days", type=int, default=30)
    args = parser.parse_args(argv)

    # Adapter import initializes the local schema. Keep this probe isolated
    # from the application DB and remove the temporary file after the process.
    tmp = tempfile.mkdtemp(prefix="forex-contract-probe-")
    os.environ["TRADEAGENT_DB_PATH"] = str(Path(tmp) / "probe.db")
    import backend.ctrader_client as ctd  # noqa: PLC0415
    from backend.adapters.ctrader import adapter  # noqa: PLC0415
    from scripts.backtest_multi_agent_ctrader import _connect  # noqa: PLC0415

    _connect(timeout_sec=45)
    rows: dict[str, object] = {}
    for symbol in (item.strip().upper() for item in args.symbols.split(",") if item.strip()):
        symbol_id = (ctd.symbol_name_to_id or {}).get(symbol)
        if symbol_id is None:
            rows[symbol] = {"status": "NOT_TESTABLE", "reason": "symbol_not_loaded"}
            continue
        limits = adapter.get_symbol_limits(symbol)
        rows[symbol] = {
            "status": "CONTRACT_VERIFIED",
            "symbol_id": symbol_id,
            "limits": limits.model_dump(),
            "quote_currency": adapter._quote_currency(symbol),
            "costs": {
                "spread": "HISTORICAL_TICK_SNAPSHOT_PENDING",
                "commission_raw": ctd.symbol_commission_map.get(symbol_id),
                "commission_type": ctd.symbol_commission_type_map.get(symbol_id),
                "swap_long_raw": ctd.symbol_swap_long_map.get(symbol_id),
                "swap_short_raw": ctd.symbol_swap_short_map.get(symbol_id),
                "swap_calculation_type": ctd.symbol_swap_calculation_type_map.get(symbol_id),
                "pnl_conversion_fee_rate_raw": ctd.symbol_pnl_conversion_fee_rate_map.get(symbol_id),
                "slippage": "NOT_OBSERVED",
            },
        }

    try:
        observed = adapter.get_account_trade_history(
            from_time=datetime.now(UTC) - timedelta(days=180),
            to_time=datetime.now(UTC),
        )
        observed_costs = {
            symbol: {
                "trades": sum(1 for row in observed if row.get("symbol") == symbol),
                "commission": sum(
                    float(row.get("commission") or 0.0) for row in observed if row.get("symbol") == symbol
                ),
                "swap": sum(
                    float(row.get("swap") or 0.0) for row in observed if row.get("symbol") == symbol
                ),
            }
            for symbol in rows
        }
    except Exception as exc:
        observed_costs = {"status": "UNAVAILABLE", "reason": f"{type(exc).__name__}: {exc}"}

    try:
        account_snapshot = ctd.get_account_snapshot()
    except Exception as exc:
        account_snapshot = {"status": "UNAVAILABLE", "reason": f"{type(exc).__name__}: {exc}"}

    try:
        quotes = ctd.get_spot_quotes(list(rows))
    except Exception as exc:
        quotes = {"status": "UNAVAILABLE", "reason": f"{type(exc).__name__}: {exc}"}
    try:
        margins = {symbol: ctd.get_expected_margin(symbol, 0.01) for symbol in rows}
    except Exception as exc:
        margins = {"status": "UNAVAILABLE", "reason": f"{type(exc).__name__}: {exc}"}

    for symbol, row in rows.items():
        quote = quotes.get(symbol) if isinstance(quotes, dict) else None
        if isinstance(quote, dict) and quote.get("bid") and quote.get("ask"):
            bid = float(quote["bid"])
            ask = float(quote["ask"])
            mid = (bid + ask) / 2.0
            row["current_quote"] = quote
            row["costs"]["current_spread_bps"] = (
                (ask - bid) / mid * 10_000.0 if ask > bid else None
            )
            row["costs"]["current_spread_status"] = (
                "OBSERVED" if ask > bid else "NOT_OBSERVABLE_BID_EQUALS_ASK"
            )
        row["margin_at_minimum_lot"] = margins.get(symbol) if isinstance(margins, dict) else None
        sid = row.get("symbol_id")
        row["historical_spread"] = (
            _historical_spread(ctd, int(sid), days=args.tick_days)
            if sid is not None
            else {"status": "NOT_TESTABLE", "reason": "symbol_not_loaded"}
        )
        if row["historical_spread"].get("status") == "OBSERVED":
            row["costs"]["spread"] = "OBSERVED_HISTORICAL_TICKS"

    report = {
        "research_only": True,
        "host_type": "demo",
        "account_id": int(os.environ.get("CTRADER_ACCOUNT_ID", "0")),
        "symbols": rows,
        "observed_trade_costs_last_180_days": observed_costs,
        "account_snapshot": account_snapshot,
        "current_quotes": quotes,
        "expected_margin_at_minimum_lot": margins,
        "cost_manifest_status": (
            "PARTIAL_HISTORICAL_SPREAD"
            if any(row.get("historical_spread", {}).get("status") == "OBSERVED" for row in rows.values())
            else "INCOMPLETE"
        ),
        "cost_manifest_reason": (
            "Historical bid/ask spread is observed from cTrader tick snapshots; "
            "contract commission and swap fields are available, but historical "
            "slippage remains unobserved and must be stressed separately."
        ),
        "orders_submitted": False,
    }
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, indent=2, default=str), encoding="utf-8")
    print(f"contract snapshot: {args.output}")
    print("cost manifest: INCOMPLETE; no net-PnL matrix is admissible")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
