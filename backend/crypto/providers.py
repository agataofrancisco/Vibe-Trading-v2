"""Public Binance and read-only GMGN adapters; no order endpoints."""
from __future__ import annotations

import csv
import hashlib
import io
import json
import os
import re
import shutil
import subprocess
import tempfile
import time
import uuid
from decimal import Decimal, InvalidOperation
from functools import lru_cache
from pathlib import Path
from threading import Condition, Thread
from typing import Any

import httpx

SPOT_SYMBOLS = ("BTCUSDT", "ETHUSDT", "SOLUSDT")
BINANCE_BASE = "https://data-api.binance.vision"
SOL_ADDRESS = re.compile(r"^[1-9A-HJ-NP-Za-km-z]{32,44}$")
GMGN_COMMAND = ("market", "trending", "--chain", "sol", "--interval", "1h", "--limit", "10", "--raw")
GMGN_MAX_OUTPUT_BYTES = 1_000_000
GMGN_CLI_VERSION = "1.7.2"


class ProviderError(Exception):
    """Safe, credential-free provider failure."""

    def __init__(self, code: str, *, retry_after_seconds: float | None = None) -> None:
        super().__init__(code)
        self.retry_after_seconds = max(0.0, retry_after_seconds or 0.0)


def _provider_retry_after(response: httpx.Response) -> float | None:
    value = response.headers.get("Retry-After")
    if not value:
        return None
    try:
        return min(86_400.0, max(0.0, float(value)))
    except ValueError:
        return None


def number(value: Any) -> Decimal | None:
    try:
        result = Decimal(str(value))
    except (InvalidOperation, ValueError, TypeError):
        return None
    return result if result.is_finite() else None


def boolean(value: Any) -> bool | None:
    if isinstance(value, bool):
        return value
    if value in (1, "1", "true", "True"):
        return True
    if value in (0, "0", "false", "False"):
        return False
    return None


def parse_closed_klines(
    payload: Any, now_ms: int, *, interval_ms: int = 3_600_000,
    allow_gaps: bool = False, skip_partial: bool = False,
) -> list[dict[str, Any]]:
    if not isinstance(payload, list):
        raise ProviderError("binance_invalid_response")
    bars = []
    previous = None
    for row in payload:
        if not isinstance(row, list) or len(row) < 7:
            raise ProviderError("binance_invalid_candle")
        try:
            opened, closed = int(row[0]), int(row[6])
        except (ValueError, TypeError, OverflowError) as exc:
            raise ProviderError("binance_invalid_timestamp") from exc
        if closed >= now_ms:
            continue
        if closed - opened != interval_ms - 1:
            if skip_partial and 0 <= closed - opened < interval_ms - 1:
                continue
            raise ProviderError("binance_gap_or_unordered_candles")
        if previous is not None and (
            opened < previous + interval_ms
            or (opened != previous + interval_ms and not allow_gaps)
        ):
            raise ProviderError("binance_gap_or_unordered_candles")
        prices = [number(row[i]) for i in (1, 2, 3, 4)]
        volume = number(row[5])
        if any(p is None or p <= 0 for p in prices) or volume is None or volume < 0:
            raise ProviderError("binance_invalid_ohlcv")
        o, h, low, c = prices
        if not low <= min(o, c) <= max(o, c) <= h:
            raise ProviderError("binance_invalid_ohlc")
        bars.append({
            "open_ms": opened, "available_ms": closed + 1,
            "open": o, "high": h, "low": low, "close": c, "volume": volume,
        })
        previous = opened
    return bars


def binance_candles(symbol: str) -> list[dict[str, Any]]:
    if symbol not in SPOT_SYMBOLS:
        raise ProviderError("unsupported_spot_symbol")
    try:
        with httpx.Client(timeout=8, follow_redirects=False, trust_env=False) as client:
            response = client.get(
                BINANCE_BASE + "/api/v3/klines",
                params={"symbol": symbol, "interval": "1h", "limit": 32},
            )
            if response.status_code in (418, 429):
                raise ProviderError("binance_rate_limited", retry_after_seconds=_provider_retry_after(response))
            response.raise_for_status()
            data = response.json()
    except (httpx.HTTPError, ValueError) as exc:
        raise ProviderError("binance_unavailable") from exc
    return parse_closed_klines(data, int(time.time() * 1000))


def binance_historical_candles(
    symbol: str, start_ms: int, end_ms: int, *, interval: str = "1h",
    allow_gaps: bool = False, skip_partial: bool = False,
) -> tuple[list[dict[str, Any]], str]:
    """Fetch and cache closed Binance Spot candles for a bounded range."""
    if symbol not in SPOT_SYMBOLS:
        raise ProviderError("unsupported_spot_symbol")
    interval_ms = {"5m": 300_000, "1h": 3_600_000, "1d": 86_400_000}.get(interval)
    if interval_ms is None:
        raise ProviderError("unsupported_historical_interval")
    if start_ms < 0 or end_ms <= start_ms or end_ms > int(time.time() * 1000):
        raise ProviderError("invalid_historical_range")
    cache_dir = Path(os.getenv("CRYPTO_DATA_CACHE", "backend/data/crypto"))
    cache_path = cache_dir / f"binance_{symbol}_{interval}_{start_ms}_{end_ms}.csv"
    try:
        cache_dir.mkdir(parents=True, exist_ok=True)
        if cache_path.is_file():
            raw = cache_path.read_bytes()
        else:
            raw = None
    except OSError as exc:
        raise ProviderError("crypto_history_cache_unavailable") from exc
    if raw is None:
        rows: list[list[Any]] = []
        cursor = start_ms
        try:
            with httpx.Client(timeout=15, follow_redirects=False, trust_env=False) as client:
                while cursor <= end_ms:
                    response = client.get(
                        BINANCE_BASE + "/api/v3/klines",
                        params={"symbol": symbol, "interval": interval, "startTime": cursor,
                                "endTime": end_ms, "limit": 1000},
                    )
                    if response.status_code in (418, 429):
                        raise ProviderError("binance_rate_limited", retry_after_seconds=_provider_retry_after(response))
                    response.raise_for_status()
                    page = response.json()
                    if not isinstance(page, list):
                        raise ProviderError("binance_invalid_response")
                    if not page:
                        break
                    rows.extend(page)
                    cursor = int(page[-1][0]) + interval_ms
                    if len(rows) > 250_000:
                        raise ProviderError("historical_range_too_large")
        except (httpx.HTTPError, ValueError, TypeError, IndexError) as exc:
            raise ProviderError("binance_history_unavailable") from exc
        raw = ("\n".join(",".join(str(value) for value in row[:7]) for row in rows)).encode("utf-8")
        temp_path = cache_path.with_suffix(f".{uuid.uuid4().hex}.tmp")
        try:
            temp_path.write_bytes(raw)
            temp_path.replace(cache_path)
        except OSError as exc:
            temp_path.unlink(missing_ok=True)
            raise ProviderError("crypto_history_cache_unavailable") from exc
    digest = hashlib.sha256(raw).hexdigest()
    try:
        parsed = list(csv.reader(io.StringIO(raw.decode("utf-8"))))
        payload = [[int(row[0]), *row[1:6], int(row[6])] for row in parsed if len(row) == 7]
    except (ValueError, IndexError) as exc:
        raise ProviderError("binance_cached_history_invalid") from exc
    bars = parse_closed_klines(
        payload, int(time.time() * 1000), interval_ms=interval_ms,
        allow_gaps=allow_gaps, skip_partial=skip_partial,
    )
    bars = [bar for bar in bars if start_ms <= bar["open_ms"] <= end_ms]
    if len(bars) < 100:
        raise ProviderError("insufficient_historical_bars")
    return bars, digest


def parse_binance_symbol_rules(payload: Any, symbol: str) -> dict[str, Decimal]:
    if not isinstance(payload, dict) or not isinstance(payload.get("symbols"), list):
        raise ProviderError("binance_exchange_info_invalid")
    match = next((row for row in payload["symbols"]
                  if isinstance(row, dict) and row.get("symbol") == symbol), None)
    if match is None or match.get("status") != "TRADING":
        raise ProviderError("binance_symbol_not_trading")
    filters = match.get("filters")
    if not isinstance(filters, list):
        raise ProviderError("binance_symbol_filters_missing")
    by_type = {row.get("filterType"): row for row in filters if isinstance(row, dict)}
    lot = by_type.get("MARKET_LOT_SIZE") or by_type.get("LOT_SIZE")
    if not lot or number(lot.get("stepSize")) in (None, Decimal(0)):
        lot = by_type.get("LOT_SIZE")
    notional_filter = by_type.get("NOTIONAL") or by_type.get("MIN_NOTIONAL")
    min_notional = number((notional_filter or {}).get("minNotional"))
    min_qty, step = number((lot or {}).get("minQty")), number((lot or {}).get("stepSize"))
    if min_qty is None or step is None or min_notional is None or min_notional < 0:
        raise ProviderError("binance_symbol_filters_invalid")
    return {"min_qty": min_qty, "step_size": step, "min_notional": min_notional}


@lru_cache(maxsize=3)
def binance_symbol_rules(symbol: str) -> dict[str, Decimal]:
    if symbol not in SPOT_SYMBOLS:
        raise ProviderError("unsupported_spot_symbol")
    try:
        with httpx.Client(timeout=8, follow_redirects=False, trust_env=False) as client:
            response = client.get(BINANCE_BASE + "/api/v3/exchangeInfo", params={"symbol": symbol})
            if response.status_code in (418, 429):
                raise ProviderError("binance_rate_limited", retry_after_seconds=_provider_retry_after(response))
            response.raise_for_status()
            payload = response.json()
    except (httpx.HTTPError, ValueError) as exc:
        raise ProviderError("binance_exchange_info_unavailable") from exc
    return parse_binance_symbol_rules(payload, symbol)


def binance_book_ticker(symbol: str) -> dict[str, Decimal]:
    if symbol not in SPOT_SYMBOLS:
        raise ProviderError("unsupported_spot_symbol")
    try:
        with httpx.Client(timeout=8, follow_redirects=False, trust_env=False) as client:
            response = client.get(BINANCE_BASE + "/api/v3/ticker/bookTicker", params={"symbol": symbol})
            if response.status_code in (418, 429):
                raise ProviderError("binance_rate_limited", retry_after_seconds=_provider_retry_after(response))
            response.raise_for_status()
            payload = response.json()
    except (httpx.HTTPError, ValueError) as exc:
        raise ProviderError("binance_quote_unavailable") from exc
    if not isinstance(payload, dict):
        raise ProviderError("binance_quote_invalid")
    bid, ask = number(payload.get("bidPrice")), number(payload.get("askPrice"))
    bid_qty, ask_qty = number(payload.get("bidQty")), number(payload.get("askQty"))
    if (bid is None or ask is None or bid <= 0 or ask < bid
            or bid_qty is None or ask_qty is None or bid_qty < 0 or ask_qty < 0):
        raise ProviderError("binance_quote_invalid")
    return {"bid": bid, "ask": ask, "bid_qty": bid_qty, "ask_qty": ask_qty,
            "fetched_ms": Decimal(int(time.time() * 1000))}


def parse_gmgn_trending(payload: Any) -> list[dict[str, Any]]:
    if not isinstance(payload, dict) or payload.get("code") != 0:
        raise ProviderError("gmgn_invalid_response")
    data = payload.get("data")
    rank = data.get("rank") if isinstance(data, dict) else None
    if not isinstance(rank, list):
        raise ProviderError("gmgn_missing_rank")
    rows = []
    seen = set()
    for row in rank[:10]:
        if not isinstance(row, dict) or row.get("chain") not in ("sol", "solana"):
            continue
        address = row.get("address")
        if not isinstance(address, str) or not SOL_ADDRESS.fullmatch(address) or address in seen:
            continue
        seen.add(address)
        price, liquidity = number(row.get("price")), number(row.get("liquidity"))
        created = number(row.get("creation_timestamp", row.get("open_timestamp")))
        if created is not None:
            created = created * 1000 if created < Decimal("100000000000") else created
        buy_tax_raw, sell_tax_raw = row.get("buy_tax"), row.get("sell_tax")
        buy_tax = Decimal(0) if buy_tax_raw == "" else number(buy_tax_raw)
        sell_tax = Decimal(0) if sell_tax_raw == "" else number(sell_tax_raw)
        rows.append({
            "instrument": "sol:" + address,
            "chain": "sol",
            "symbol": str(row.get("symbol") or "UNKNOWN")[:40],
            "price": str(price) if price is not None and price > 0 else None,
            "liquidity_usd": str(liquidity) if liquidity is not None and liquidity >= 0 else None,
            "created_ms": int(created) if created is not None and created > 0 else None,
            "momentum_1h_pct": str(number(row.get("price_change_percent1h")))
                                if number(row.get("price_change_percent1h")) is not None else None,
            "is_honeypot": boolean(row.get("is_honeypot")),
            "is_open_source": boolean(row.get("is_open_source")),
            "buy_tax": str(buy_tax) if buy_tax is not None else None,
            "sell_tax": str(sell_tax) if sell_tax is not None else None,
            "top_10_holder_rate": (str(number(row.get("top_10_holder_rate")))
                                   if number(row.get("top_10_holder_rate")) is not None else None),
            "bundler_rate": str(number(row.get("bundler_rate")))
                            if number(row.get("bundler_rate")) is not None else None,
            "rug_ratio": str(number(row.get("rug_ratio")))
                         if number(row.get("rug_ratio")) is not None else None,
            "is_wash_trading": boolean(row.get("is_wash_trading")),
            "renounced_mint": boolean(row.get("renounced_mint")),
            "renounced_freeze_account": boolean(row.get("renounced_freeze_account")),
            "burn_status": str(row.get("burn_status") or "").strip().lower() or None,
            "signal": "observe",
            "reason": "security_and_exit_quote_not_verified",
        })
    return rows


def gmgn_trending() -> list[dict[str, Any]]:
    key = os.getenv("GMGN_API_KEY", "").strip()
    if not key:
        raise ProviderError("gmgn_api_key_missing")
    executable = shutil.which("gmgn-cli")
    if not executable:
        raise ProviderError("gmgn_cli_missing")
    # Do not pass the parent process's broker or wallet credentials or load
    # the user's global GMGN config, which could contain signing credentials.
    allowed = {"PATH", "PATHEXT", "SYSTEMROOT", "WINDIR", "COMSPEC", "TEMP", "TMP",
               "HOME", "USERPROFILE", "APPDATA", "LOCALAPPDATA", "LANG", "LC_ALL"}
    env = {k: v for k, v in os.environ.items() if k.upper() in allowed}
    env["GMGN_API_KEY"] = key
    try:
        with tempfile.TemporaryDirectory(prefix="tradeagent-gmgn-readonly-") as config_root:
            for name in ("HOME", "USERPROFILE", "APPDATA", "LOCALAPPDATA"):
                env[name] = config_root
            version = subprocess.run(
                [executable, "--version"], env=env, stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL, timeout=5, check=False,
            )
            if (version.returncode != 0
                    or version.stdout.decode("utf-8", errors="replace").strip() != GMGN_CLI_VERSION):
                raise ProviderError("gmgn_cli_version_unsupported")
            process = subprocess.Popen(
                [executable, *GMGN_COMMAND], env=env, stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL, close_fds=True,
            )
            output = bytearray()
            oversized = False

            def read_output() -> None:
                nonlocal oversized
                assert process.stdout is not None
                while chunk := process.stdout.read(64 * 1024):
                    remaining = GMGN_MAX_OUTPUT_BYTES - len(output)
                    if len(chunk) > remaining:
                        output.extend(chunk[:max(remaining, 0)])
                        oversized = True
                        process.kill()
                        return
                    output.extend(chunk)

            reader = Thread(target=read_output, daemon=True)
            reader.start()
            try:
                return_code = process.wait(timeout=20)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait()
                raise
            finally:
                reader.join(timeout=2)
                if process.stdout:
                    process.stdout.close()
        if oversized or return_code != 0:
            raise ProviderError("gmgn_cli_failed")
        stdout = output.decode("utf-8", errors="replace")
        lines = [line for line in stdout.splitlines() if not line.startswith("[gmgn-cli]")]
        data = json.loads("\n".join(lines))
    except (OSError, subprocess.TimeoutExpired, ValueError) as exc:
        raise ProviderError("gmgn_unavailable") from exc
    return parse_gmgn_trending(data)


class ScanCache:
    """Bound concurrent scans and cache failures too; one instance per provider."""

    def __init__(self, ttl: int = 60):
        self.ttl = ttl
        self.condition = Condition()
        self.value = None
        self.expires = 0.0
        self.fetching = False
        self.last_attempt_ms: int | None = None
        self.last_success_ms: int | None = None
        self.last_error: str | None = None
        self.consecutive_failures = 0

    def get(self, fetch):
        with self.condition:
            while True:
                if self.value is not None and time.monotonic() < self.expires:
                    return self.value
                if not self.fetching:
                    self.fetching = True
                    break
                self.condition.wait()
        try:
            retry_after = 0.0
            attempted_ms = int(time.time() * 1000)
            try:
                value = (fetch(), None, attempted_ms)
            except ProviderError as exc:
                value = ([], str(exc), attempted_ms)
                retry_after = exc.retry_after_seconds
            with self.condition:
                self.value = value
                self.expires = time.monotonic() + max(self.ttl, retry_after)
                self.last_attempt_ms = attempted_ms
                self.last_error = value[1]
                if value[1] is None:
                    self.last_success_ms = attempted_ms
                    self.consecutive_failures = 0
                else:
                    self.consecutive_failures += 1
                return value
        finally:
            with self.condition:
                self.fetching = False
                self.condition.notify_all()

    def health(self, *, now_ms: int | None = None) -> dict[str, Any]:
        now = now_ms if now_ms is not None else int(time.time() * 1000)
        with self.condition:
            age_seconds = ((now - self.last_success_ms) / 1000
                           if self.last_success_ms is not None else None)
            row_errors = []
            stale_rows = []
            if self.value is not None and self.value[1] is None and isinstance(self.value[0], list):
                for row in self.value[0]:
                    if not isinstance(row, dict):
                        continue
                    reason = str(row.get("reason", ""))
                    if reason.startswith(("binance_", "gmgn_")) or reason in {
                        "no_closed_candles", "no_closed_bars"
                    }:
                        row_errors.append({"instrument": row.get("instrument"), "reason": reason})
                    elif reason == "stale_candle":
                        stale_rows.append({"instrument": row.get("instrument"), "reason": reason})
            if self.last_attempt_ms is None:
                state = "unknown"
            elif self.last_error or row_errors:
                state = "degraded"
            elif stale_rows or age_seconds is None or age_seconds > self.ttl:
                state = "stale"
            else:
                state = "healthy"
            return {
                "state": state, "last_attempt_ms": self.last_attempt_ms,
                "last_success_ms": self.last_success_ms, "success_age_seconds": age_seconds,
                "last_error": self.last_error, "consecutive_failures": self.consecutive_failures,
                "retry_after_seconds": max(0.0, self.expires - time.monotonic())
                if self.last_error else None,
                "row_errors": row_errors, "stale_rows": stale_rows,
            }
