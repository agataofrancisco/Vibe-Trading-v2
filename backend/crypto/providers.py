"""Public Binance and read-only GMGN adapters; no order endpoints."""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import time
from decimal import Decimal, InvalidOperation
from threading import Condition, Thread
from typing import Any

import httpx

SPOT_SYMBOLS = ("BTCUSDT", "ETHUSDT", "SOLUSDT")
BINANCE_BASE = "https://data-api.binance.vision"
SOL_ADDRESS = re.compile(r"^[1-9A-HJ-NP-Za-km-z]{32,44}$")
GMGN_COMMAND = ("market", "trending", "--chain", "sol", "--interval", "1h", "--limit", "10", "--raw")
GMGN_MAX_OUTPUT_BYTES = 1_000_000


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
            try:
                value = (fetch(), None, int(time.time() * 1000))
            except ProviderError as exc:
                value = ([], str(exc), int(time.time() * 1000))
            with self.condition:
                self.value = value
                self.expires = time.monotonic() + self.ttl
                return value
        finally:
            with self.condition:
                self.fetching = False
                self.condition.notify_all()
