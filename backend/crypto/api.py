"""Feature-gated research endpoints. No execution or account endpoints."""
from __future__ import annotations

import os
import time

from fastapi import APIRouter, Depends, HTTPException

from backend.api.auth import authenticate_request
from backend.crypto.providers import (
    SPOT_SYMBOLS,
    ProviderError,
    ScanCache,
    binance_candles,
    gmgn_trending,
)
from backend.crypto.strategies import momentum_snapshot

router = APIRouter(
    prefix="/api/v1/crypto", tags=["crypto"],
    dependencies=[Depends(authenticate_request)],
)
spot_cache = ScanCache()
gmgn_cache = ScanCache()


def enabled() -> bool:
    return os.getenv("CRYPTO_ENABLED", "").strip().lower() in {"1", "true", "yes"}


def require_enabled() -> None:
    if not enabled():
        raise HTTPException(status_code=403, detail="crypto_disabled")


@router.get("/status")
def status():
    return {
        "enabled": enabled(),
        "mode": "RESEARCH",
        "execution_enabled": False,
        "gmgn_key_configured": bool(os.getenv("GMGN_API_KEY", "").strip()),
    }


def spot_scan():
    rows = []
    for symbol in SPOT_SYMBOLS:
        try:
            bars = binance_candles(symbol)
            row = momentum_snapshot(bars, int(time.time() * 1000))
        except ProviderError as exc:
            row = {"signal": "observe", "reason": str(exc), "price": None}
        rows.append({"instrument": "binance:" + symbol, "symbol": symbol, **row})
    return rows


@router.get("/scan/{market}")
def scan(market: str, _: None = Depends(require_enabled)):
    if market == "spot":
        rows, error, fetched = spot_cache.get(spot_scan)
    elif market == "onchain":
        rows, error, fetched = gmgn_cache.get(gmgn_trending)
    else:
        raise HTTPException(status_code=404, detail="unknown_crypto_market")
    return {"market": market, "mode": "RESEARCH", "rows": rows,
            "error": error, "fetched_at_ms": fetched, "execution_enabled": False}
