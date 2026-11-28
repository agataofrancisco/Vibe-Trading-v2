"""Public Binance and read-only GMGN adapters; no order endpoints."""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import time
from decimal import Decimal, InvalidOperation
from threading import Lock
from typing import Any

import httpx

SPOT_SYMBOLS = ("BTCUSDT", "ETHUSDT", "SOLUSDT")
BINANCE_BASE = "https://data-api.binance.vision"
SOL_ADDRESS = re.compile(r"^[1-9A-HJ-NP-Za-km-z]{32,44}$")
GMGN_COMMAND = ("market", "trending", "--chain", "sol", "--interval", "1h", "--limit", "10", "--raw")


class ProviderError(Exception):
    """Safe, credential-free provider failure."""


def number(value: Any) -> Decimal | None:
    try:
        result = Decimal(str(value))
    except (InvalidOperation, ValueError, TypeError):
        return None
    return result if result.is_finite() else None


def parse_closed_klines(payload: Any, now_ms: int) -> list[dict[str, Any]]:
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
        if closed - opened != 3_599_999 or (previous is not None and opened != previous + 3_600_000):
            raise ProviderError("binance_gap_or_unordered_candles")
        prices = [number(row[i]) for i in (1, 2, 3, 4)]
        volume = number(row[5])
        if any(p is None or p <= 0 for p in prices) or volume is None or volume < 0:
            raise ProviderError("binance_invalid_ohlcv")
        o, h, l, c = prices
        if not l <= min(o, c) <= max(o, c) <= h:
            raise ProviderError("binance_invalid_ohlc")
        bars.append({"open_ms": opened, "available_ms": closed + 1, "close": c})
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
                raise ProviderError("binance_rate_limited")
            response.raise_for_status()
            data = response.json()
    except (httpx.HTTPError, ValueError) as exc:
        raise ProviderError("binance_unavailable") from exc
    return parse_closed_klines(data, int(time.time() * 1000))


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
        rows.append({
            "instrument": "sol:" + address,
            "symbol": str(row.get("symbol") or "UNKNOWN")[:40],
            "price": str(price) if price is not None and price > 0 else None,
            "liquidity_usd": str(liquidity) if liquidity is not None and liquidity >= 0 else None,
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
    # Do not pass the parent process's broker or wallet credentials.
    allowed = {"PATH", "PATHEXT", "SYSTEMROOT", "WINDIR", "COMSPEC", "TEMP", "TMP",
               "HOME", "USERPROFILE", "APPDATA", "LOCALAPPDATA", "LANG", "LC_ALL"}
    env = {k: v for k, v in os.environ.items() if k.upper() in allowed}
    env["GMGN_API_KEY"] = key
    try:
        result = subprocess.run(
            [executable, *GMGN_COMMAND], env=env, capture_output=True, text=True,
            encoding="utf-8", errors="replace", timeout=20, check=False,
        )
        if result.returncode != 0 or len(result.stdout) > 1_000_000:
            raise ProviderError("gmgn_cli_failed")
        lines = [line for line in result.stdout.splitlines() if not line.startswith("[gmgn-cli]")]
        data = json.loads("\n".join(lines))
    except (OSError, subprocess.TimeoutExpired, ValueError) as exc:
        raise ProviderError("gmgn_unavailable") from exc
    return parse_gmgn_trending(data)


class ScanCache:
    """Bound concurrent scans and cache failures too; one instance per provider."""

    def __init__(self, ttl: int = 60):
        self.ttl = ttl
        self.lock = Lock()
        self.value = None
        self.expires = 0.0

    def get(self, fetch):
        with self.lock:
            if time.monotonic() >= self.expires:
                try:
                    self.value = (fetch(), None, int(time.time() * 1000))
                except ProviderError as exc:
                    self.value = ([], str(exc), int(time.time() * 1000))
                self.expires = time.monotonic() + self.ttl
            return self.value
