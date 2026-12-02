"""Pure cTrader contract helpers shared by transport and broker adapters."""

from __future__ import annotations

import os
import random
import threading
import time
from collections.abc import Callable
from decimal import Decimal


PRICE_FACTOR = 100_000
READ_MAX_RETRIES = 3
READ_BACKOFF_SECONDS = (0.25, 0.5, 1.0)


class HistoricalRows(list):
    """List-compatible historical response with explicit completeness state."""

    def __init__(self, rows=(), *, complete: bool = True, has_more: bool = False, pages: int = 1):
        super().__init__(rows)
        self.complete = bool(complete)
        self.has_more = bool(has_more)
        self.pages = int(pages)


def decode_spot_price(raw) -> float | None:
    if raw in (None, 0):
        return None
    return float(raw) / PRICE_FACTOR


def decode_trendbar(tb) -> dict[str, object]:
    from datetime import datetime, timezone

    ts = datetime.fromtimestamp(tb.utcTimestampInMinutes * 60, timezone.utc)
    return {
        "time": ts.isoformat(),
        "open": (tb.low + tb.deltaOpen) / PRICE_FACTOR,
        "high": (tb.low + tb.deltaHigh) / PRICE_FACTOR,
        "low": tb.low / PRICE_FACTOR,
        "close": (tb.low + tb.deltaClose) / PRICE_FACTOR,
        "volume": tb.volume,
    }


def is_rate_limited_error(value) -> bool:
    text = str(value or "").upper()
    return any(token in text for token in ("429", "REQUEST_FREQUENCY_EXCEEDED", "TOO_MANY_REQUESTS", "RATE_LIMIT"))


def send_read_event(request, label: str, *, client, wait_for_deferred: Callable, protobuf, budget,
                    common_budget, timeout: float = 25.0, historical: bool = False):
    selected_budget = budget if historical else common_budget
    selected_budget.acquire()
    last_error = None
    try:
        for attempt in range(READ_MAX_RETRIES + 1):
            try:
                raw = wait_for_deferred(
                    client.send(request, responseTimeoutInSeconds=min(20, max(5, int(timeout - 5)))),
                    timeout=timeout,
                )
                if isinstance(raw, dict) and raw.get("status") == "failed":
                    error = raw.get("error") or "unknown error"
                    if not is_rate_limited_error(error) or attempt >= READ_MAX_RETRIES:
                        raise RuntimeError(f"{label} failed: {error}")
                    last_error = error
                else:
                    event = protobuf.extract(raw)
                    if getattr(event, "__class__", type("x", (), {})).__name__ == "ProtoOAErrorRes" or hasattr(event, "errorCode"):
                        error = f"{getattr(event, 'errorCode', 'ERR')} {getattr(event, 'description', '')}".strip()
                        if not is_rate_limited_error(error) or attempt >= READ_MAX_RETRIES:
                            raise RuntimeError(f"{label} failed: {error}")
                        last_error = error
                    else:
                        return event
            except RuntimeError as exc:
                if not is_rate_limited_error(exc) or attempt >= READ_MAX_RETRIES:
                    raise
                last_error = str(exc)
            except Exception as exc:
                if not is_rate_limited_error(exc) or attempt >= READ_MAX_RETRIES:
                    raise RuntimeError(f"{label} failed: {exc}") from exc
                last_error = str(exc)
            delay = READ_BACKOFF_SECONDS[min(attempt, len(READ_BACKOFF_SECONDS) - 1)]
            time.sleep(delay + random.uniform(0.0, 0.1))
        raise RuntimeError(f"{label} failed after retries: {last_error or 'unknown error'}")
    finally:
        selected_budget.release()


def history_timestamp(row, fields: tuple[str, ...], multiplier: int = 1) -> int | None:
    for field in fields:
        try:
            value = int(getattr(row, field, 0) or 0)
        except (TypeError, ValueError):
            continue
        if value > 0:
            return value * multiplier
    return None


def collect_historical_pages(*, fetch_page, rows_attr: str, start_ms: int, end_ms: int,
                             timestamp_fields: tuple[str, ...], key_fields: tuple[str, ...],
                             label: str, max_pages: int = 128, timestamp_multiplier: int = 1) -> HistoricalRows:
    cursor_end = int(end_ms)
    collected = []
    seen: set[tuple[str, int] | tuple[str, str]] = set()
    pages = 0
    while True:
        event = fetch_page(int(start_ms), int(cursor_end))
        pages += 1
        page_rows = list(getattr(event, rows_attr, []) or [])
        for row in page_rows:
            identifier = None
            for field in key_fields:
                value = getattr(row, field, None)
                if value not in (None, "", 0, "0"):
                    identifier = (field, int(value) if str(value).isdigit() else str(value))
                    break
            if identifier is None:
                identifier = ("object", id(row))
            if identifier not in seen:
                seen.add(identifier)
                collected.append(row)
        if not bool(getattr(event, "hasMore", False)):
            return HistoricalRows(collected, complete=True, has_more=False, pages=pages)
        if pages >= max_pages:
            raise RuntimeError(f"{label} pagination exceeded {max_pages} pages")
        timestamps = [history_timestamp(row, timestamp_fields, timestamp_multiplier) for row in page_rows]
        timestamps = [value for value in timestamps if value is not None and start_ms <= value <= cursor_end]
        next_end = min(timestamps) - 1 if timestamps else cursor_end - max(1, (cursor_end - start_ms) // 2)
        if next_end >= cursor_end or next_end < start_ms:
            raise RuntimeError(f"{label} pagination made no progress (hasMore=true)")
        cursor_end = next_end


def fetch_paginated(*, request_factory, rows_attr: str, start_ms: int, end_ms: int,
                    timestamp_fields: tuple[str, ...], key_fields: tuple[str, ...],
                    label: str, send_page: Callable, max_pages: int = 128,
                    timestamp_multiplier: int = 1) -> HistoricalRows:
    return collect_historical_pages(
        fetch_page=lambda page_start, page_end: send_page(
            request_factory(page_start, page_end), label, historical=True,
        ),
        rows_attr=rows_attr,
        start_ms=start_ms,
        end_ms=end_ms,
        timestamp_fields=timestamp_fields,
        key_fields=key_fields,
        label=label,
        max_pages=max_pages,
        timestamp_multiplier=timestamp_multiplier,
    )


def fetch_with_fallback(*, request_factory, rows_attr: str, start_ms: int, end_ms: int,
                        fallback_start_ms: int, timestamp_fields: tuple[str, ...],
                        key_fields: tuple[str, ...], label: str, send_page: Callable,
                        timestamp_multiplier: int = 1) -> HistoricalRows:
    try:
        return fetch_paginated(
            request_factory=request_factory, rows_attr=rows_attr, start_ms=start_ms,
            end_ms=end_ms, timestamp_fields=timestamp_fields, key_fields=key_fields,
            label=label, send_page=send_page, timestamp_multiplier=timestamp_multiplier,
        )
    except RuntimeError as exc:
        return fetch_paginated(
            request_factory=request_factory, rows_attr=rows_attr, start_ms=fallback_start_ms,
            end_ms=end_ms, timestamp_fields=timestamp_fields, key_fields=key_fields,
            label=f"{label} fallback ({exc})", send_page=send_page,
            timestamp_multiplier=timestamp_multiplier,
        )


def conversion_rate_to_account(quote_currency: str | None, account_currency: str, *,
                               available_symbols: dict[str, int], fetch_bars: Callable,
                               cache: dict[tuple[str, str], tuple[float, float]], now: float) -> float | None:
    quote = str(quote_currency or "").strip().upper()
    account = str(account_currency or "").strip().upper()
    if not quote or not account:
        return None
    if quote == account:
        return 1.0
    key = (quote, account)
    cached = cache.get(key)
    if cached is not None and now - cached[1] < 60.0:
        return cached[0]
    for pair, invert in ((f"{quote}{account}", False), (f"{account}{quote}", True)):
        if pair not in available_symbols:
            continue
        try:
            rows = fetch_bars(pair, "M1", 1)
            close = float(rows[-1]["close"]) if rows else 0.0
            if close <= 0:
                continue
            rate = float((Decimal(1) / Decimal(str(close))) if invert else Decimal(str(close)))
            cache[key] = (rate, now)
            return rate
        except Exception:
            continue
    graph: dict[str, list[tuple[str, float]]] = {}
    for raw_name in available_symbols:
        name = str(raw_name).upper().replace("/", "")
        if len(name) < 6:
            continue
        base, quote_name = name[:3], name[3:6]
        try:
            rows = fetch_bars(name, "M1", 1)
            close = float(rows[-1]["close"]) if rows else 0.0
            if close <= 0:
                continue
            price = Decimal(str(close))
            graph.setdefault(base, []).append((quote_name, float(price)))
            graph.setdefault(quote_name, []).append((base, float(Decimal(1) / price)))
        except Exception:
            continue
    frontier = [(quote, 1.0, {quote})]
    while frontier:
        currency, accumulated, visited = frontier.pop(0)
        if currency == account:
            cache[key] = (accumulated, now)
            return accumulated
        if len(visited) >= 4:
            continue
        frontier.extend(
            (nxt, accumulated * edge, visited | {nxt})
            for nxt, edge in graph.get(currency, []) if nxt not in visited
        )
    return None


def reconcile_snapshot(*, client, request_factory: Callable, account_id: int,
                       parser: Callable, extractor: Callable, timeout: float = 10.0) -> dict[str, object]:
    event = threading.Event()
    positions, orders = [], []
    error = None

    def ok(response):
        nonlocal error
        obj = extractor(response)
        if getattr(obj, "__class__", type("x", (), {})).__name__ == "ProtoOAErrorRes" or hasattr(obj, "errorCode"):
            error = f"{getattr(obj, 'errorCode', 'ERR')} {getattr(obj, 'description', '')}".strip()
        elif getattr(obj, "ctidTraderAccountId", None) != account_id:
            error = "reconcile response account mismatch"
        else:
            positions.extend(parser(obj))
            orders.extend(getattr(obj, "order", []))
        event.set()

    def failed(failure):
        nonlocal error
        error = str(failure)
        event.set()

    deferred = client.send(request_factory(account_id), responseTimeoutInSeconds=10)
    deferred.addCallbacks(ok, failed)
    if not event.wait(timeout):
        error = "reconcile timeout"
    return {"positions": positions, "orders": orders, "error": error}


def expected_margin(*, symbol: str, volume_lots: float, symbol_id: int,
                    volume_to_units: Callable, request_factory: Callable,
                    send_event: Callable) -> dict[str, object]:
    volume = volume_to_units(symbol_id, float(volume_lots))
    event = send_event(request_factory(symbol_id, int(volume)), "cTrader expected margin")
    money_digits = int(getattr(event, "moneyDigits", 0) or 0)
    rows = list(getattr(event, "margin", []) or [])
    if not rows:
        raise RuntimeError(f"cTrader expected margin returned no result for {symbol}")
    row = rows[0]
    scale = float(10 ** max(0, money_digits))
    return {
        "symbol": symbol.upper(), "volume_lots": float(volume_lots), "volume_units": int(volume),
        "money_digits": money_digits,
        "buy_margin": float(getattr(row, "buyMargin", 0) or 0) / scale,
        "sell_margin": float(getattr(row, "sellMargin", 0) or 0) / scale,
    }


def pre_order_contract_gate(*, symbol: str, side: str, requested_lots: float,
                            strict_volume: Callable, protocol_to_lots: Callable,
                            coerce_volume: Callable, account_type: str | None,
                            production: bool, open_positions: Callable,
                            margin_reader: Callable, free_margin_reader: Callable) -> tuple[int, float, dict | None]:
    try:
        volume = strict_volume(requested_lots)
        normalized_lots = protocol_to_lots(volume)
    except ValueError:
        volume, normalized_lots = coerce_volume(requested_lots)
    if production and str(account_type or "").upper() not in {"HEDGED", "NETTED"}:
        raise RuntimeError("cTrader order blocked: broker accountType is not verified as HEDGED or NETTED.")
    if production and str(account_type).upper() == "NETTED":
        opposite = "sell" if side == "BUY" else "buy"
        if any(
            str(row.get("symbol_name") or "").upper() == symbol
            and str(row.get("direction") or "").lower() == opposite
            for row in open_positions()
        ):
            raise RuntimeError("cTrader order blocked: NETTED account has an opposite position; explicit netting policy is required.")
    expected = None
    if production and os.getenv("CTRADER_EXPECTED_MARGIN_GATE", "true").strip().lower() in {"1", "true", "yes"}:
        expected = margin_reader(float(normalized_lots))
        required = float(expected.get("buy_margin" if side == "BUY" else "sell_margin") or 0)
        if required <= 0:
            raise RuntimeError("cTrader order blocked: broker returned non-positive expected margin.")
        free = float(free_margin_reader())
        buffer_pct = max(0.0, float(os.getenv("CTRADER_MARGIN_BUFFER_PCT", "0.10")))
        if free < required * (1.0 + buffer_pct):
            raise RuntimeError("cTrader order blocked: free margin is below expected margin plus policy buffer.")
        expected["free_margin"], expected["buffer_pct"] = free, buffer_pct
    return int(volume), float(normalized_lots), expected
