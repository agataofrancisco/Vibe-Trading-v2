"""Read-only cTrader history download into a versioned CSV cache.

Only market data is requested (trendbars).  Nothing here places, modifies or
closes orders.  Files are written as ``<SYMBOL>_<TF>.csv`` with the same
columns ``backend.run_backtest_real.load_frame`` reads, plus a manifest that
records the account host, window and bar counts so a backtest can cite the
exact dataset it used.
"""

from __future__ import annotations

import hashlib
import json
import os
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Iterable, Mapping

import pandas as pd
from backend.core.clock import resolve_clock


def connect_readonly(timeout_sec: float = 90.0) -> None:
    """Start the cTrader transport for market data and wait for symbols."""

    import backend.ctrader_client as ctd
    from backend.adapters.ctrader import adapter

    account_id = int((os.environ.get("CTRADER_ACCOUNT_ID") or "0").strip() or 0)
    host_type = (os.environ.get("CTRADER_HOST_TYPE") or "demo").strip().lower()
    if account_id <= 0:
        raise RuntimeError("CTRADER_ACCOUNT_ID must be a positive integer.")
    if host_type not in {"demo", "live"}:
        raise RuntimeError("CTRADER_HOST_TYPE must be 'demo' or 'live'.")
    print(f"Connecting to cTrader {host_type} account {account_id} (read-only market data)...", flush=True)
    adapter.start_transport(account_id=account_id, account_type=host_type)

    deadline = time.monotonic() + timeout_sec
    last_note = 0.0
    while time.monotonic() < deadline:
        if ctd.is_connected() and ctd.is_authorized() and ctd.symbol_name_to_id:
            print(f"Connected. {len(ctd.symbol_name_to_id)} symbols loaded.", flush=True)
            return
        auth_error = ctd.get_auth_error()
        if auth_error:
            raise RuntimeError(f"cTrader authorization failed: {auth_error}")
        now = time.monotonic()
        if now - last_note >= 5:
            last_note = now
            print(
                f"  waiting... connected={ctd.is_connected()} authorized={ctd.is_authorized()} "
                f"symbols={len(ctd.symbol_name_to_id or {})}",
                flush=True,
            )
        time.sleep(1.0)
    raise RuntimeError(
        "Timed out waiting for cTrader "
        f"(connected={ctd.is_connected()}, authorized={ctd.is_authorized()}, "
        f"symbols={len(ctd.symbol_name_to_id or {})})."
    )


def _to_csv_frame(frame: pd.DataFrame) -> pd.DataFrame:
    out = frame[["open", "high", "low", "close", "volume"]].copy()
    index = pd.DatetimeIndex(out.index)
    index = index.tz_localize("UTC") if index.tz is None else index.tz_convert("UTC")
    out.index = index
    out = out[~out.index.duplicated(keep="last")].sort_index()
    out.index.name = "timestamp"
    return out


def download_history(
    symbols: Iterable[str],
    plan: Mapping[str, int],
    out_dir: Path,
    *,
    pause_sec: float = 0.5,
) -> dict[str, Any]:
    """Fetch ``plan[timeframe]`` bars per symbol and write CSV + manifest."""

    import backend.ctrader_client as ctd
    from backend.adapters.ctrader import adapter

    out_dir.mkdir(parents=True, exist_ok=True)
    manifest_path = out_dir / "manifest.json"
    manifest: dict[str, Any] = (
        json.loads(manifest_path.read_text(encoding="utf-8")) if manifest_path.exists() else {"files": {}}
    )
    manifest.update(
        host=(os.environ.get("CTRADER_HOST_TYPE") or "demo").lower(),
        account_id=int(os.environ.get("CTRADER_ACCOUNT_ID") or 0),
        downloaded_at=resolve_clock(None).now().replace(tzinfo=UTC).isoformat(),
        read_only=True,
    )
    errors: dict[str, str] = {}
    for symbol in symbols:
        for timeframe, bars in plan.items():
            key = f"{symbol}_{timeframe}"
            try:
                frame, _ = adapter.get_bars(symbol, timeframe, int(bars))
                csv_frame = _to_csv_frame(frame)
                path = out_dir / f"{key}.csv"
                csv_frame.to_csv(path, date_format="%Y-%m-%dT%H:%M:%S+00:00")
                manifest["files"][key] = {
                    "path": str(path),
                    "symbol": symbol,
                    "symbol_id": (ctd.symbol_name_to_id or {}).get(symbol),
                    "timeframe": timeframe,
                    "requested_bars": int(bars),
                    "bars": len(csv_frame),
                    "complete": bool(getattr(frame, "attrs", {}).get("history_complete", True)),
                    "has_more": bool(getattr(frame, "attrs", {}).get("history_has_more", False)),
                    "from": csv_frame.index[0].isoformat(),
                    "to": csv_frame.index[-1].isoformat(),
                    "sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
                }
                first, last = csv_frame.index[0], csv_frame.index[-1]
                print(f"  {key:<12} {len(csv_frame):>6} bars  {first} .. {last}", flush=True)
            except Exception as exc:  # pragma: no cover - live environment
                errors[key] = str(exc)
                print(f"  {key:<12} FAILED: {exc}", flush=True)
            time.sleep(pause_sec)
    manifest["errors"] = errors
    manifest_path.write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    return manifest


__all__ = ["connect_readonly", "download_history"]
