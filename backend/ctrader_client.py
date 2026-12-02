# backend/ctrader_client.py
# ---------------------------------------------------------------------------
from ctrader_open_api import Client, Protobuf, TcpProtocol, EndPoints
from ctrader_open_api.messages.OpenApiMessages_pb2 import (
    ProtoOAApplicationAuthReq,
    ProtoOAAccountAuthReq,
    ProtoOAGetAccountListByAccessTokenReq,
    ProtoOATraderReq,
    ProtoOAAssetListReq,
    ProtoOAGetPositionUnrealizedPnLReq,
    ProtoOASymbolsListReq,
    ProtoOASymbolByIdReq,
    ProtoOAAssetClassListReq,
    ProtoOAReconcileReq,
    ProtoOAGetTrendbarsReq,
    ProtoOANewOrderReq,
    ProtoOAAmendOrderReq,
    ProtoOAAmendPositionSLTPReq,
    ProtoOAClosePositionReq,
    ProtoOADealListByPositionIdReq,
    ProtoOADealListReq,
    ProtoOAOrderListReq,
    ProtoOASubscribeSpotsReq,
    ProtoOAUnsubscribeSpotsReq,
    ProtoOAExpectedMarginReq,
)
from ctrader_open_api.messages.OpenApiModelMessages_pb2 import (
    ProtoOAOrderType,
    ProtoOATradeSide,
    ProtoOATrendbarPeriod,
)
from google.protobuf.json_format import MessageToDict
from twisted.application.internet import ClientService
from twisted.internet import reactor
import calendar
import json
import os
import threading
import time
from collections import deque
from datetime import datetime, timedelta, timezone
# Try to find a .env (root), otherwise fall back to backend/.env.
# On Windows, cTrader secrets are read from Windows Credential Manager first;
# environment variables remain a non-Windows/CI fallback.
from dotenv import load_dotenv, find_dotenv
from backend.security.credential_store import get_ctrader_secret
from backend.core.clock import resolve_clock, utc_timestamp
from backend.services.ctrader_contracts import (
    HistoricalRows,
    PRICE_FACTOR,
    collect_historical_pages,
    decode_spot_price,
    decode_trendbar,
    fetch_paginated,
    fetch_with_fallback,
    expected_margin as expected_margin_read,
    reconcile_snapshot,
    send_read_event,
)
dotenv_path = find_dotenv() or "backend/.env"
load_dotenv(dotenv_path)
# ── Credentials & client ───────────────────────────────────────────────────
CLIENT_ID     = get_ctrader_secret("CTRADER_CLIENT_ID")
CLIENT_SECRET = get_ctrader_secret("CTRADER_CLIENT_SECRET")
ACCESS_TOKEN  = get_ctrader_secret("CTRADER_ACCESS_TOKEN")
# Tolerate a missing/unset CTRADER_ACCOUNT_ID so the app can boot without
# cTrader credentials (e.g. Railway/Linux, non-Windows CI). 0 is the safe,
# non-executable placeholder documented in backend/.env.example; it never
# selects a live trading account and existing code already treats it as
# "no account configured".
_raw_account_id = (os.getenv("CTRADER_ACCOUNT_ID") or "0").strip()
try:
    ACCOUNT_ID = int(_raw_account_id)
except (TypeError, ValueError):
    ACCOUNT_ID = 0
HOST_TYPE     = (os.getenv("CTRADER_HOST_TYPE") or "demo").lower()
if HOST_TYPE not in {"demo", "live"}:
    HOST_TYPE = "demo"
class _TradeAgentTcpProtocol(TcpProtocol):
    """Isolate OpenApiPy transport state per connection.
    Upstream TcpProtocol keeps its outbound queue/task/timestamp as class
    attributes. With simultaneous Live + Demo clients that makes different
    sockets share the same send queue, so a Demo probe request can be emitted
    by the Live protocol. Shadow those fields on each protocol instance.
    """
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._send_queue = deque([])
        self._send_task = None
        self._lastSendMessageTime = None
        self._last_send_monotonic = None
    # Spotware's FAQ recommends an application heartbeat at least every 10s.
    # OpenApiPy 0.9.x hard-codes a 20s idle threshold, so keep the official
    # queue semantics but tighten the threshold locally.
    _HEARTBEAT_INTERVAL_SECONDS = 8.0
    def _sendStrings(self):
        size = len(self._send_queue)
        if size == 0:
            if (
                self._last_send_monotonic is None
                or time.perf_counter() - self._last_send_monotonic >= self._HEARTBEAT_INTERVAL_SECONDS
            ):
                self.heartbeat()
                self._last_send_monotonic = time.perf_counter()
            return
        for _ in range(min(size, self.factory.numberOfMessagesToSendPerSecond)):
            is_canceled, data = self._send_queue.popleft()
            if is_canceled is not None and is_canceled():
                continue
            self.sendString(data)
        self._lastSendMessageTime = None
        self._last_send_monotonic = time.perf_counter()
def _new_client(host_type: str):
    host = (
        EndPoints.PROTOBUF_LIVE_HOST
        if str(host_type).lower() == "live"
        else EndPoints.PROTOBUF_DEMO_HOST
    )
    return Client(host, EndPoints.PROTOBUF_PORT, _TradeAgentTcpProtocol)
client = _new_client(HOST_TYPE)
CLIENT_HOST_TYPE = HOST_TYPE
# ── symbol maps ────────────────────────────────────────────────────────────
symbol_map            : dict[int, str] = {}   # {id: name}
symbol_name_to_id     : dict[str, int] = {}   # {name.upper(): id}
symbol_digits_map     : dict[int, int] = {}   # {id: digits}
symbol_money_digits_map: dict[int, int] = {}  # {id: moneyDigits}
symbol_min_volume_map : dict[int, int] = {}   # {id: minimum volume in API units}
symbol_step_volume_map: dict[int, int] = {}   # {id: step volume in API units}
symbol_max_volume_map: dict[int, int] = {}   # {id: maximum volume in units}
symbol_lot_size_map: dict[int, float] = {}   # {id: one lot's underlying units}
symbol_base_asset_map: dict[int, int] = {}   # {id: base asset id}
symbol_quote_asset_map: dict[int, int] = {}  # {id: quote asset id}
symbol_swap_long_map: dict[int, float] = {}  # {id: broker raw swap-long value}
symbol_swap_short_map: dict[int, float] = {}  # {id: broker raw swap-short value}
symbol_commission_map: dict[int, int] = {}  # {id: broker raw symbol commission}
symbol_commission_type_map: dict[int, int] = {}  # {id: ProtoOACommissionType enum}
symbol_swap_calculation_type_map: dict[int, int] = {}  # {id: ProtoOASwapCalculationType enum}
symbol_pnl_conversion_fee_rate_map: dict[int, int] = {}  # {id: broker raw conversion fee rate}
symbol_min_verified: dict[int, bool] = {}     # {id: True if learned from broker error}
symbol_step_verified: dict[int, bool] = {}    # {id: True if learned from broker error}
SYMBOL_METADATA_READY: bool = False        # full contract metadata loaded for current session
# Optional fallback if cTrader rejects symbol list (e.g., invalid credentials or maintenance)
_fallback_symbols_cfg = os.getenv("CTRADER_FALLBACK_SYMBOLS", "XAUUSD,EURUSD,GBPUSD,US500").strip()
FALLBACK_SYMBOLS = [s.strip().upper() for s in _fallback_symbols_cfg.split(",") if s.strip()]
# connection state
CONNECTED = False
AUTHORIZED = False
AUTH_ERROR = None
LAST_AUTH_ATTEMPT_AT = None
ACCOUNT_IS_DEMO: bool | None = None
ACCOUNT_TYPE: str | None = None  # HEDGED or NETTED, as reported by ProtoOAAccountAuthRes
ACCOUNT_VERIFICATION_ERROR: str | None = None
AVAILABLE_ACCOUNTS: list[dict[str, object]] = []
_DEMO_DIRECTORY_PROBE_CLIENT = None
_demo_directory_probe_lock = threading.Lock()
ACTIVE_ACCOUNT_ID: int | None = None
ACTIVE_HOST_TYPE: str | None = None
ACCOUNT_SWITCH_IN_PROGRESS: bool = False
ACCOUNT_SWITCH_TARGET_ID: int | None = None
ACCOUNT_SWITCH_ERROR: str | None = None
_transport_lock = threading.Lock()
_asset_name_cache: dict[int, str] = {}
_asset_cache_account_id: int | None = None
_asset_cache_lock = threading.Lock()
_PRICE_FACTOR = PRICE_FACTOR
_PROTOCOL_VOLUME_SCALE = 100       # cTrader volume fields are cents of measurement units.
_AUTH_RESPONSE_TIMEOUT_SECONDS = 15   # Cross-host auth can exceed the library's 5s default.
_HISTORICAL_READ_BUDGET = threading.BoundedSemaphore(1)
_COMMON_READ_BUDGET = threading.BoundedSemaphore(4)
def _request_client_msg_id(stage: str, account_id: int | None = None) -> str:
    """Create a correlation id that is safe to expose in diagnostics."""
    account_part = str(int(account_id)) if account_id is not None else "none"
    return f"tradeagent:{stage}:{account_part}:{time.monotonic_ns()}"
# Track the last order's symbol so we can reconcile broker-side volume
# requirements if an immediate TRADING_BAD_VOLUME error arrives.
_LAST_ORDER_CTX: dict[str, int] = {"symbol_id": -1}
_SPOT_QUOTES: dict[int, dict[str, object]] = {}
_SPOT_QUOTES_EVENT = threading.Event()
def _normalize_host_type(value: str) -> str:
    host_type = str(value or "").strip().lower()
    if host_type not in {"demo", "live"}:
        raise ValueError("cTrader account type must be 'demo' or 'live'.")
    return host_type
def _account_id_int(value) -> int | None:
    try:
        account_id = int(value)
    except (TypeError, ValueError):
        return None
    return account_id if account_id > 0 else None

def _refresh_account_flags() -> None:
    desired = _account_id_int(ACCOUNT_ID)
    active = _account_id_int(ACTIVE_ACCOUNT_ID)
    for row in AVAILABLE_ACCOUNTS:
        row_id = _account_id_int(row.get("account_id"))
        row["selected"] = bool(desired is not None and row_id == desired)
        row["active"] = bool(active is not None and row_id == active)


def _is_current_session(source_client=None, expected_account_id: int | None = None) -> bool:
    if source_client is not None and source_client is not client:
        return False
    if expected_account_id is not None and _account_id_int(ACCOUNT_ID) != int(expected_account_id):
        return False
    return True


def _clear_symbol_metadata() -> None:
    global SYMBOL_METADATA_READY
    symbol_map.clear()
    symbol_name_to_id.clear()
    symbol_digits_map.clear()
    symbol_money_digits_map.clear()
    symbol_min_volume_map.clear()
    symbol_step_volume_map.clear()
    symbol_max_volume_map.clear()
    symbol_lot_size_map.clear()
    symbol_base_asset_map.clear()
    symbol_quote_asset_map.clear()
    symbol_swap_long_map.clear()
    symbol_swap_short_map.clear()
    symbol_commission_map.clear()
    symbol_commission_type_map.clear()
    symbol_swap_calculation_type_map.clear()
    symbol_pnl_conversion_fee_rate_map.clear()
    symbol_min_verified.clear()
    symbol_step_verified.clear()
    SYMBOL_METADATA_READY = False


def _px(x):
    """Pass-through float price (no integer scaling)."""
    try:
        return float(x) if x is not None else None
    except Exception:
        return None

def _px_sym(symbol_id: int | None, x):
    """Return an absolute trading price rounded to ProtoOASymbol.digits.

    ProtoOAPosition.moneyDigits applies only to monetary fields (swap,
    commission, margin, etc.) and must never be used as price precision.
    """
    if x is None:
        return None
    try:
        sid = int(symbol_id) if symbol_id is not None else None
        digits = int(symbol_digits_map.get(sid, 5)) if sid is not None else 5
    except Exception:
        digits = 5
    try:
        return round(float(x), digits)
    except Exception:
        return float(x)

def _decode_px(symbol_id: int | None, raw):
    """Decode an absolute cTrader price.

    ProtoOAPosition/ProtoOAOrder/ProtoOADeal prices are decimal doubles.
    ``moneyDigits`` applies only to monetary fields; using it as a price
    decoder silently corrupts instruments such as indices and metals.
    """
    if raw is None:
        return None
    try:
        v = float(raw)
    except Exception:
        return raw
    return v


def _price_factor_for_symbol(symbol_id: int | None) -> int:
    """Return price scaling factor: prefer moneyDigits if known; else digits; fallback 1e5."""
    try:
        if symbol_id is None:
            return _PRICE_FACTOR
        sid = int(symbol_id)
        if sid in symbol_money_digits_map:
            return 10 ** int(symbol_money_digits_map[sid])
        d = int(symbol_digits_map.get(sid, 5))
        return 10 ** d
    except Exception:
        return _PRICE_FACTOR


_decode_spot_price = decode_spot_price
_decode_trendbar = decode_trendbar


def _send_read_event(request, label: str, *, timeout: float = 25.0, historical: bool = False):
    return send_read_event(
        request, label, client=client, wait_for_deferred=wait_for_deferred,
        protobuf=Protobuf, budget=_HISTORICAL_READ_BUDGET,
        common_budget=_COMMON_READ_BUDGET, timeout=timeout, historical=historical,
    )


_collect_historical_pages = collect_historical_pages

def normalize_sltp_for_side(*, side: str, entry_price: float | None, sl: float | None, tp: float | None) -> tuple[float | None, float | None]:
    """Return (sl, tp) corrected for order side using entry_price as a hint.

    - For BUY: SL must be < entry, TP must be > entry.
    - For SELL: SL must be > entry, TP must be < entry.
    - If both are provided but obviously reversed relative to entry, swap them.
    - If a single value violates the rule, drop it (return None) to avoid broker rejection.
    """
    try:
        s = (side or "").upper()
        e = float(entry_price) if entry_price is not None else None
        sl_v = None if sl is None else float(sl)
        tp_v = None if tp is None else float(tp)
    except Exception:
        return sl, tp

    if e is None:
        # Without entry hint, cannot validate; return as-is
        return sl, tp

    if sl_v is not None and tp_v is not None:
        if s == "BUY" and (sl_v > e and tp_v < e):
            sl_v, tp_v = tp_v, sl_v
        elif s == "SELL" and (sl_v < e and tp_v > e):
            sl_v, tp_v = tp_v, sl_v

    # Drop invalid singles after potential swap
    if s == "BUY":
        if sl_v is not None and sl_v >= e:
            sl_v = None
        if tp_v is not None and tp_v <= e:
            tp_v = None
    elif s == "SELL":
        if sl_v is not None and sl_v <= e:
            sl_v = None
        if tp_v is not None and tp_v >= e:
            tp_v = None

    return sl_v, tp_v


def _protocol_volume_per_lot(symbol_id: int) -> float:
    """Return cTrader protocol-volume units for one lot of the symbol.

    Open API volume is expressed in cents of the symbol measurement unit.
    ProtoOASymbol.lotSize is also in cents, while symbol_lot_size_map stores
    the decoded measurement units per lot.
    """
    lot_size_units = symbol_lot_size_map.get(int(symbol_id))
    try:
        lot_size_units = float(lot_size_units)
    except (TypeError, ValueError):
        lot_size_units = 0.0
    if lot_size_units <= 0:
        raise ValueError(f"Broker lotSize metadata is unavailable for symbol_id={symbol_id}")
    return lot_size_units * _PROTOCOL_VOLUME_SCALE


def _lots_to_units(lots: float | int | None, symbol_id: int) -> int | None:
    """Convert lots to cTrader protocol volume (cents of measurement units)."""
    if lots is None:
        return None
    return int(round(float(lots) * _protocol_volume_per_lot(symbol_id)))


def protocol_volume_to_lots(symbol_id: int, volume: float | int | None) -> float | None:
    """Convert cTrader protocol volume back to lots using the symbol contract."""
    if volume is None:
        return None
    return float(volume) / _protocol_volume_per_lot(symbol_id)


def volume_lots_to_units(symbol_id: int, lots: float | int | None) -> int:
    """Convert a lot amount to cTrader protocol volume and validate broker limits."""
    try:
        lots_val = float(lots)
    except (TypeError, ValueError):
        raise ValueError("Lot size must be numeric") from None

    if lots_val <= 0:
        raise ValueError("Lot size must be greater than zero")

    api_volume = int(round(lots_val * _protocol_volume_per_lot(symbol_id)))

    min_api = symbol_min_volume_map.get(symbol_id)
    step_api = symbol_step_volume_map.get(symbol_id)
    max_api = symbol_max_volume_map.get(symbol_id)

    if min_api is not None and api_volume < min_api:
        minimum_lots = protocol_volume_to_lots(symbol_id, min_api)
        raise ValueError(f"Lot size too small; minimum is {minimum_lots:.4f} lots")

    if max_api is not None and api_volume > max_api:
        maximum_lots = protocol_volume_to_lots(symbol_id, max_api)
        raise ValueError(f"Lot size too large; maximum is {maximum_lots:.4f} lots")

    if step_api:
        base = int(min_api or 0)
        if (api_volume - base) % int(step_api):
            step_lots = protocol_volume_to_lots(symbol_id, step_api)
            raise ValueError(f"Lot size must align to step {step_lots:.4f} lots")

    print(
        f"[VOLUME] symbol_id={symbol_id} lots={lots_val} protocol_volume={api_volume} "
        f"min={min_api} step={step_api} max={max_api}"
    )
    return api_volume


def coerce_volume_lots_to_units(symbol_id: int, lots: float | int | None) -> tuple[int, float]:
    """Coerce lots to broker min/step/max and return (protocol_volume, lots)."""
    try:
        lots_val = float(lots)
    except (TypeError, ValueError):
        raise ValueError("Lot size must be numeric") from None

    if lots_val <= 0:
        raise ValueError("Lot size must be greater than zero")

    per_lot = _protocol_volume_per_lot(symbol_id)
    api_volume = int(round(lots_val * per_lot))
    min_api = symbol_min_volume_map.get(symbol_id)
    step_api = symbol_step_volume_map.get(symbol_id)
    max_api = symbol_max_volume_map.get(symbol_id)

    base_floor_api = max(1, int(round(0.01 * per_lot)))
    floor = int(min_api) if min_api is not None else base_floor_api
    api_volume = max(api_volume, floor, base_floor_api)

    if step_api and int(step_api) > 0:
        step = int(step_api)
        base = int(min_api or 0)
        rem = (api_volume - base) % step
        if rem:
            api_volume += step - rem

    if max_api is not None and api_volume > int(max_api):
        api_volume = int(max_api)
        if step_api and int(step_api) > 0:
            step = int(step_api)
            base = int(min_api or 0)
            rem = (api_volume - base) % step
            if rem:
                api_volume -= rem

    lots_final = api_volume / per_lot
    print(
        f"[VOLUME] COERCE symbol_id={symbol_id} requested_lots={lots_val} -> "
        f"lots={lots_final:.4f} protocol_volume={api_volume} min={min_api} step={step_api} max={max_api}"
    )
    return api_volume, lots_final

# ── helpers ────────────────────────────────────────────────────────────────
def pips_to_relative(pips: int, digits: int) -> int:
    """Convert pips → 1/100000 units (works for 2–5 digit symbols)."""
    return pips * 10 ** (6 - digits)

def on_error(failure, *, stage: str | None = None):
    global AUTH_ERROR, ACCOUNT_SWITCH_IN_PROGRESS, ACCOUNT_SWITCH_TARGET_ID, ACCOUNT_SWITCH_ERROR
    raw = str(failure)
    err_msg = f"{stage}: {raw}" if stage else raw
    AUTH_ERROR = err_msg
    if ACCOUNT_SWITCH_IN_PROGRESS:
        ACCOUNT_SWITCH_IN_PROGRESS = False
        ACCOUNT_SWITCH_TARGET_ID = None
        ACCOUNT_SWITCH_ERROR = err_msg
    print("[ERROR]", err_msg)


def _session_error(
    failure,
    source_client=None,
    expected_account_id: int | None = None,
    *,
    stage: str | None = None,
):
    """Ignore late failures emitted by a superseded client/account session."""
    if not _is_current_session(source_client, expected_account_id):
        return failure
    on_error(failure, stage=stage)
    return failure

# ── bootstrapping: symbols ─────────────────────────────────────────────────
def _install_fallback_symbols(reason: str | None = None):
    print(f"[WARN] Using fallback symbols ({reason or 'unknown error'})")
    _clear_symbol_metadata()

    for idx, name in enumerate(FALLBACK_SYMBOLS, start=1):
        symbol_map[idx] = name
        symbol_name_to_id[name] = idx
        symbol_digits_map[idx] = 5
        lot_size_units = 100_000.0 if name in ["EURUSD", "GBPUSD"] else 100.0
        symbol_lot_size_map[idx] = lot_size_units
        per_lot = lot_size_units * _PROTOCOL_VOLUME_SCALE
        symbol_min_volume_map[idx] = int(round(0.01 * per_lot))
        symbol_step_volume_map[idx] = int(round(0.01 * per_lot))
        symbol_max_volume_map[idx] = int(round(100.0 * per_lot))
        symbol_min_verified[idx] = False
        symbol_step_verified[idx] = False
    if symbol_map:
        print(f"[INFO] Loaded {len(symbol_map)} fallback symbols: {', '.join(symbol_map.values())}")

def symbols_response_cb(res, source_client=None, expected_account_id: int | None = None):
    if not _is_current_session(source_client, expected_account_id):
        return None
    active_client = source_client or client
    _clear_symbol_metadata()

    symbols = Protobuf.extract(res)
    # Some responses are error envelopes instead of the expected list
    if hasattr(symbols, "errorCode") or symbols.__class__.__name__ == "ProtoOAErrorRes":
        err = f"{getattr(symbols, 'errorCode', 'ERR')} {getattr(symbols, 'description', '').strip()}".strip()
        _install_fallback_symbols(err or "ProtoOAErrorRes")
        return

    loaded = 0
    for s in getattr(symbols, "symbol", []):
        digits = getattr(s, "digits", getattr(s, "pipPosition", 5))
        symbol_map[s.symbolId]                  = s.symbolName
        symbol_name_to_id[s.symbolName.upper()] = s.symbolId
        for field_name, target in (("baseAssetId", symbol_base_asset_map), ("quoteAssetId", symbol_quote_asset_map)):
            value = getattr(s, field_name, None)
            if value is not None and int(value or 0) > 0:
                target[int(s.symbolId)] = int(value)
        symbol_digits_map[s.symbolId]           = digits
        min_vol_raw = getattr(s, "minVolume", None) or getattr(s, "min_volume", None)
        step_vol_raw = getattr(s, "stepVolume", None) or getattr(s, "step_volume", None)
        max_vol_raw = getattr(s, "maxVolume", None) or getattr(s, "max_volume", None)
        # Open API already reports min/step/max volume in cents of the
        # symbol measurement unit. Preserve those protocol values exactly.
        min_api = int(min_vol_raw) if min_vol_raw is not None else 1
        step_api = int(step_vol_raw) if step_vol_raw is not None else min_api
        max_api = int(max_vol_raw) if max_vol_raw is not None else max(min_api, step_api)
        symbol_min_volume_map[s.symbolId] = min_api
        symbol_step_volume_map[s.symbolId] = step_api
        symbol_max_volume_map[s.symbolId] = max_api
        symbol_min_verified[s.symbolId] = False
        symbol_step_verified[s.symbolId] = False
        loaded += 1
    if loaded == 0:
        _install_fallback_symbols("empty symbol list")
    else:
        print(f"[DEBUG] Deep Discovery Loaded {loaded} symbols.")
        # The list response contains light symbols. Request full contracts so
        # sizing/P&L can use lotSize rather than assuming every instrument is FX.
        req = ProtoOASymbolByIdReq(
            ctidTraderAccountId=ACCOUNT_ID,
            symbolId=list(symbol_map.keys()),
        )
        active_client.send(req).addCallbacks(
            lambda response: symbol_details_response_cb(
                response,
                active_client,
                expected_account_id,
            ),
            lambda failure: _session_error(
                failure,
                active_client,
                expected_account_id,
            ),
        )
def symbol_details_response_cb(res, source_client=None, expected_account_id: int | None = None):
    global SYMBOL_METADATA_READY
    if not _is_current_session(source_client, expected_account_id):
        return None
    payload = Protobuf.extract(res)
    if hasattr(payload, "errorCode") or payload.__class__.__name__ == "ProtoOAErrorRes":
        SYMBOL_METADATA_READY = False
        err = f"{getattr(payload, 'errorCode', 'ERR')} {getattr(payload, 'description', '').strip()}".strip()
        print(f"[WARN] Full symbol contract metadata unavailable: {err or 'ProtoOAErrorRes'}")
        return
    detailed = 0
    for item in getattr(payload, "symbol", []):
        sid = int(item.symbolId)
        for field_name, target in (("baseAssetId", symbol_base_asset_map), ("quoteAssetId", symbol_quote_asset_map)):
            value = getattr(item, field_name, None)
            if value is not None and int(value or 0) > 0:
                target[sid] = int(value)
        digits = getattr(item, "digits", None)
        lot_size_raw = getattr(item, "lotSize", None)
        min_volume_raw = getattr(item, "minVolume", None)
        step_volume_raw = getattr(item, "stepVolume", None)
        max_volume_raw = getattr(item, "maxVolume", None)
        if digits is not None:
            symbol_digits_map[sid] = int(digits)
        # cTrader encodes lotSize in cents of an underlying unit.
        if lot_size_raw:
            symbol_lot_size_map[sid] = float(lot_size_raw) / 100.0
        # minVolume/stepVolume/maxVolume are already protocol volume (cents
        # of measurement units), so do not apply another scale factor.
        if min_volume_raw is not None:
            symbol_min_volume_map[sid] = int(min_volume_raw)
            symbol_min_verified[sid] = True
        if step_volume_raw is not None:
            symbol_step_volume_map[sid] = int(step_volume_raw)
            symbol_step_verified[sid] = True
        if max_volume_raw is not None:
            symbol_max_volume_map[sid] = int(max_volume_raw)
        for field_name, target in (
            ("swapLong", symbol_swap_long_map),
            ("swapShort", symbol_swap_short_map),
        ):
            value = getattr(item, field_name, None)
            if value is not None:
                target[sid] = float(value)
        commission_raw = getattr(item, "commission", None)
        if commission_raw is not None:
            symbol_commission_map[sid] = int(commission_raw)
        commission_type = getattr(item, "commissionType", None)
        if commission_type is not None:
            symbol_commission_type_map[sid] = int(commission_type)
        swap_calc_type = getattr(item, "swapCalculationType", None)
        if swap_calc_type is not None:
            symbol_swap_calculation_type_map[sid] = int(swap_calc_type)
        pnl_fee_rate = getattr(item, "pnlConversionFeeRate", None)
        if pnl_fee_rate is not None:
            symbol_pnl_conversion_fee_rate_map[sid] = int(pnl_fee_rate)
        if (
            lot_size_raw
            and min_volume_raw is not None
            and step_volume_raw is not None
            and max_volume_raw is not None
        ):
            detailed += 1
    expected = len(symbol_map)
    SYMBOL_METADATA_READY = expected > 0 and detailed == expected
    print(f"[DEBUG] Loaded complete contract metadata for {detailed}/{expected} symbols.")
def account_auth_cb(_, source_client=None, expected_account_id: int | None = None):
    global AUTHORIZED, AUTH_ERROR, ACTIVE_ACCOUNT_ID, ACTIVE_HOST_TYPE, ACCOUNT_TYPE
    global ACCOUNT_SWITCH_IN_PROGRESS, ACCOUNT_SWITCH_TARGET_ID, ACCOUNT_SWITCH_ERROR
    global ACCOUNT_VERIFICATION_ERROR, LAST_AUTH_ATTEMPT_AT
    if not _is_current_session(source_client, expected_account_id):
        return None
    active_client = source_client or client
    try:
        payload = Protobuf.extract(_) if _ is not None else None
    except Exception:
        # Unit fakes and older SDK callbacks may provide no protobuf envelope;
        # authorization state is still valid, while accountType is optional.
        payload = _
    account_type_raw = getattr(payload, "accountType", None)
    if account_type_raw is not None:
        try:
            ACCOUNT_TYPE = payload.DESCRIPTOR.fields_by_name["accountType"].enum_type.values_by_number[
                int(account_type_raw)
            ].name
        except Exception:
            ACCOUNT_TYPE = str(account_type_raw).upper()
    active_account_id = _account_id_int(expected_account_id or ACCOUNT_ID)
    if (
        AUTHORIZED
        and active_account_id is not None
        and ACTIVE_ACCOUNT_ID == active_account_id
        and ACTIVE_HOST_TYPE == CLIENT_HOST_TYPE
    ):
        # Spotware's Python sample handles ProtoOAAccountAuthRes from the
        # message stream. The SDK may also resolve the request Deferred for
        # the same response, so keep this handler idempotent.
        return None
    AUTHORIZED = True
    AUTH_ERROR = None
    ACCOUNT_VERIFICATION_ERROR = None
    LAST_AUTH_ATTEMPT_AT = resolve_clock(None).now().replace(tzinfo=timezone.utc)
    ACTIVE_ACCOUNT_ID = active_account_id
    ACTIVE_HOST_TYPE = CLIENT_HOST_TYPE
    ACCOUNT_SWITCH_IN_PROGRESS = False
    ACCOUNT_SWITCH_TARGET_ID = None
    ACCOUNT_SWITCH_ERROR = None
    _refresh_account_flags()
    print(
        f"[CTRADER AUTH] account authorized id={active_account_id} "
        f"host={ACTIVE_HOST_TYPE or 'unknown'}."
    )
    if CLIENT_HOST_TYPE == "live":
        # Refresh the Demo-sourced token directory only after Live account auth.
        # Starting a second Demo connection during cross-host authentication can
        # overlap with teardown of the previous Demo transport and interfere with
        # the sensitive Live auth sequence.
        _start_demo_directory_probe()
    # Phase 1: Fetch asset classes
    req = ProtoOAAssetClassListReq(
        ctidTraderAccountId=active_account_id,
    )
    active_client.send(req).addCallbacks(
        lambda response: asset_class_response_cb(
            response,
            active_client,
            active_account_id,
        ),
        lambda failure: _session_error(
            failure,
            active_client,
            active_account_id,
        ),
    )
def asset_class_response_cb(res, source_client=None, expected_account_id: int | None = None):
    if not _is_current_session(source_client, expected_account_id):
        return None
    active_client = source_client or client
    account_id = _account_id_int(expected_account_id or ACCOUNT_ID)
    # We could log or filter here, but for now we just move to Phase 2: Symbols
    # Some brokers require specific symbols list requests, but global is usually fine.
    # By fetching assets first, we ensure the account session is synchronized.
    req = ProtoOASymbolsListReq(
        ctidTraderAccountId=account_id,
        includeArchivedSymbols=True, # Attempting maximum coverage
    )
    active_client.send(req).addCallbacks(
        lambda response: symbols_response_cb(
            response,
            active_client,
            account_id,
        ),
        lambda failure: _session_error(
            failure,
            active_client,
            account_id,
        ),
    )
def _apply_account_directory(accounts) -> None:
    AVAILABLE_ACCOUNTS.clear()
    for account in accounts:
        account_id = int(getattr(account, "ctidTraderAccountId", 0) or 0)
        if account_id <= 0:
            continue
        is_live = bool(getattr(account, "isLive", False))
        trader_login_raw = getattr(account, "traderLogin", None)
        trader_login = int(trader_login_raw) if trader_login_raw is not None else None
        broker_title = str(getattr(account, "brokerTitleShort", "") or "").strip() or None
        AVAILABLE_ACCOUNTS.append(
            {
                "account_id": account_id,
                "account_type": "live" if is_live else "demo",
                "is_live": is_live,
                "trader_login": trader_login,
                "broker_title": broker_title,
                "selected": False,
                "active": False,
            }
        )
    _refresh_account_flags()
def account_list_response_cb(res, source_client=None):
    global ACCOUNT_IS_DEMO, ACCOUNT_VERIFICATION_ERROR, AUTH_ERROR
    if source_client is not None and source_client is not client:
        return None
    active_client = source_client or client
    payload = Protobuf.extract(res)
    accounts = list(getattr(payload, "ctidTraderAccount", []) or [])
    _apply_account_directory(accounts)
    print(f"[CTRADER DIRECTORY] demo host returned {len(accounts)} token-granted account(s).")
    selected = next(
        (
            account
            for account in accounts
            if int(getattr(account, "ctidTraderAccountId", 0) or 0) == int(ACCOUNT_ID)
        ),
        None,
    )
    if selected is None:
        global ACCOUNT_SWITCH_IN_PROGRESS, ACCOUNT_SWITCH_TARGET_ID, ACCOUNT_SWITCH_ERROR
        ACCOUNT_IS_DEMO = None
        ACCOUNT_VERIFICATION_ERROR = "Configured cTrader account was not returned for the access token."
        AUTH_ERROR = ACCOUNT_VERIFICATION_ERROR
        if ACCOUNT_SWITCH_IN_PROGRESS:
            ACCOUNT_SWITCH_IN_PROGRESS = False
            ACCOUNT_SWITCH_TARGET_ID = None
            ACCOUNT_SWITCH_ERROR = ACCOUNT_VERIFICATION_ERROR
        print(f"[SAFETY] {ACCOUNT_VERIFICATION_ERROR}")
        return None
    is_live = bool(getattr(selected, "isLive", True))
    ACCOUNT_IS_DEMO = not is_live
    expected_host = "live" if is_live else "demo"
    if CLIENT_HOST_TYPE != expected_host:
        ACCOUNT_VERIFICATION_ERROR = (
            f"Selected cTrader account requires the {expected_host} host; "
            f"current transport host is {CLIENT_HOST_TYPE}."
        )
    else:
        ACCOUNT_VERIFICATION_ERROR = None
    _refresh_account_flags()
    if ACCOUNT_VERIFICATION_ERROR:
        AUTH_ERROR = ACCOUNT_VERIFICATION_ERROR
        if ACCOUNT_SWITCH_IN_PROGRESS:
            ACCOUNT_SWITCH_IN_PROGRESS = False
            ACCOUNT_SWITCH_TARGET_ID = None
            ACCOUNT_SWITCH_ERROR = ACCOUNT_VERIFICATION_ERROR
        print(f"[SAFETY] {ACCOUNT_VERIFICATION_ERROR}")
        return None
    account_id = int(ACCOUNT_ID)
    req = ProtoOAAccountAuthReq(
        ctidTraderAccountId=account_id,
        accessToken=ACCESS_TOKEN,
    )
    return active_client.send(
        req,
        clientMsgId=_request_client_msg_id(expected_host + "-account-auth", account_id),
        responseTimeoutInSeconds=_AUTH_RESPONSE_TIMEOUT_SECONDS,
    ).addCallbacks(
        lambda response: account_auth_cb(response, active_client, account_id),
        lambda failure: _session_error(
            failure,
            active_client,
            account_id,
            stage=f"cTrader {expected_host} account auth {account_id}",
        ),
    )
def account_list_error_cb(failure, source_client=None):
    global ACCOUNT_IS_DEMO, ACCOUNT_VERIFICATION_ERROR, AUTH_ERROR
    global ACCOUNT_SWITCH_IN_PROGRESS, ACCOUNT_SWITCH_TARGET_ID, ACCOUNT_SWITCH_ERROR
    if source_client is not None and source_client is not client:
        return failure
    AVAILABLE_ACCOUNTS.clear()
    ACCOUNT_IS_DEMO = None
    ACCOUNT_VERIFICATION_ERROR = f"Unable to verify cTrader account type: {failure}"
    AUTH_ERROR = ACCOUNT_VERIFICATION_ERROR
    if ACCOUNT_SWITCH_IN_PROGRESS:
        ACCOUNT_SWITCH_IN_PROGRESS = False
        ACCOUNT_SWITCH_TARGET_ID = None
        ACCOUNT_SWITCH_ERROR = ACCOUNT_VERIFICATION_ERROR
    print(f"[SAFETY] {ACCOUNT_VERIFICATION_ERROR}")
    return failure
def _demo_directory_probe_is_current(probe_client) -> bool:
    with _demo_directory_probe_lock:
        return _DEMO_DIRECTORY_PROBE_CLIENT is probe_client
def _finish_demo_directory_probe(probe_client, *, error: str | None = None) -> None:
    global _DEMO_DIRECTORY_PROBE_CLIENT
    with _demo_directory_probe_lock:
        if _DEMO_DIRECTORY_PROBE_CLIENT is not probe_client:
            return
        _DEMO_DIRECTORY_PROBE_CLIENT = None
    _stop_client_service(probe_client)
    if error:
        print(f"[WARN] cTrader demo account-directory probe failed: {error}")
def _cancel_demo_directory_probe() -> bool:
    global _DEMO_DIRECTORY_PROBE_CLIENT
    with _demo_directory_probe_lock:
        probe_client = _DEMO_DIRECTORY_PROBE_CLIENT
        _DEMO_DIRECTORY_PROBE_CLIENT = None
    if probe_client is None:
        return False
    _stop_client_service(probe_client)
    return True
def _demo_directory_probe_error(failure, probe_client, *, stage: str):
    if not _demo_directory_probe_is_current(probe_client):
        return None
    current_stage = str(getattr(probe_client, "_tradeagent_directory_stage", ""))
    if current_stage != stage:
        return None
    _finish_demo_directory_probe(probe_client, error=f"{stage}: {failure}")
    return None
def _demo_directory_probe_send_account_list(probe_client):
    if not _demo_directory_probe_is_current(probe_client):
        return None
    if getattr(probe_client, "_tradeagent_directory_stage", None) == "account_list":
        return None
    probe_client._tradeagent_directory_stage = "account_list"
    print("[CTRADER DIRECTORY] demo directory probe authorized; requesting token accounts.")
    req = ProtoOAGetAccountListByAccessTokenReq(accessToken=ACCESS_TOKEN)
    request_id = _request_client_msg_id("demo-directory-account-list")
    probe_client._tradeagent_directory_client_msg_id = request_id
    return probe_client.send(
        req,
        clientMsgId=request_id,
        responseTimeoutInSeconds=15,
    ).addCallbacks(
        lambda _: None,
        lambda failure: _demo_directory_probe_error(
            failure,
            probe_client,
            stage="account_list",
        ),
    )
def _demo_directory_probe_message_received(source_client, message, probe_client) -> None:
    if source_client is not probe_client or not _demo_directory_probe_is_current(probe_client):
        return
    try:
        payload = Protobuf.extract(message)
    except Exception:
        return
    message_name = payload.__class__.__name__
    stage = str(getattr(probe_client, "_tradeagent_directory_stage", ""))
    if message_name == "ProtoOAApplicationAuthRes":
        if stage == "app_auth":
            _demo_directory_probe_send_account_list(probe_client)
        return
    if message_name == "ProtoOAGetAccountListByAccessTokenRes":
        if stage == "account_list":
            accounts = list(getattr(payload, "ctidTraderAccount", []) or [])
            _apply_account_directory(accounts)
            print(
                f"[CTRADER DIRECTORY] demo directory probe returned {len(accounts)} "
                "token-granted account(s)."
            )
            _finish_demo_directory_probe(probe_client)
        return
    if message_name != "ProtoOAErrorRes":
        return
    client_msg_id = str(getattr(message, "clientMsgId", None) or "")
    expected_msg_id = str(
        getattr(probe_client, "_tradeagent_directory_client_msg_id", "") or ""
    )
    matches_request = bool(
        client_msg_id
        and expected_msg_id
        and client_msg_id == expected_msg_id
    )
    print(
        f"[CTRADER DIRECTORY ERROR CONTEXT] "
        f"client_msg_id={client_msg_id or '<none>'} "
        f"expected_client_msg_id={expected_msg_id or '<none>'} "
        f"stage={stage or 'unknown'} matched={matches_request}"
    )
    if not matches_request:
        # cTrader can emit connection-level errors that are not responses to
        # the probe's current request. Do not tear down account discovery
        # unless the error is correlated to the outstanding probe request.
        return
    error_code = str(getattr(payload, "errorCode", "") or "").strip().upper()
    description = str(getattr(payload, "description", "") or "").strip()
    if stage == "app_auth" and error_code in {
        "ALREADY_LOGGED_IN",
        "CH_CLIENT_ALREADY_AUTHENTICATED",
    }:
        _demo_directory_probe_send_account_list(probe_client)
        return
    _finish_demo_directory_probe(
        probe_client,
        error=f"{stage or 'unknown'}: cTrader error {error_code} {description}".strip(),
    )
def _demo_directory_probe_connected(connected_client, probe_client):
    if connected_client is not probe_client or not _demo_directory_probe_is_current(probe_client):
        return None
    probe_client._tradeagent_directory_stage = "app_auth"
    print("[CTRADER DIRECTORY] demo directory probe connected; authorizing application.")
    req = ProtoOAApplicationAuthReq(clientId=CLIENT_ID, clientSecret=CLIENT_SECRET)
    request_id = _request_client_msg_id("demo-directory-app-auth")
    probe_client._tradeagent_directory_client_msg_id = request_id
    return probe_client.send(
        req,
        clientMsgId=request_id,
        responseTimeoutInSeconds=15,
    ).addCallbacks(
        lambda _: None,
        lambda failure: _demo_directory_probe_error(
            failure,
            probe_client,
            stage="app_auth",
        ),
    )
def _demo_directory_probe_disconnected(disconnected_client, reason, probe_client) -> None:
    if disconnected_client is probe_client and _demo_directory_probe_is_current(probe_client):
        _finish_demo_directory_probe(
            probe_client,
            error=f"disconnected before account discovery completed: {reason}",
        )
def _start_demo_directory_probe() -> bool:
    """Refresh the token-granted account directory through cTrader's Demo endpoint."""
    global _DEMO_DIRECTORY_PROBE_CLIENT
    if CLIENT_HOST_TYPE != "live" or not getattr(reactor, "running", False):
        return False
    with _demo_directory_probe_lock:
        if _DEMO_DIRECTORY_PROBE_CLIENT is not None:
            return False
        probe_client = _new_client("demo")
        _DEMO_DIRECTORY_PROBE_CLIENT = probe_client
    probe_client.setConnectedCallback(
        lambda connected_client: _demo_directory_probe_connected(
            connected_client,
            probe_client,
        )
    )
    probe_client.setDisconnectedCallback(
        lambda disconnected_client, reason: _demo_directory_probe_disconnected(
            disconnected_client,
            reason,
            probe_client,
        )
    )
    probe_client.setMessageReceivedCallback(
        lambda source_client, message: _demo_directory_probe_message_received(
            source_client,
            message,
            probe_client,
        )
    )
    try:
        probe_client.startService()
    except Exception as exc:
        _finish_demo_directory_probe(probe_client, error=str(exc))
        return False
    return True
def app_auth_cb(_, source_client=None):
    global LAST_AUTH_ATTEMPT_AT, ACCOUNT_IS_DEMO, ACCOUNT_VERIFICATION_ERROR
    if source_client is not None and source_client is not client:
        return None
    active_client = source_client or client
    LAST_AUTH_ATTEMPT_AT = resolve_clock(None).now().replace(tzinfo=timezone.utc)
    ACCOUNT_VERIFICATION_ERROR = None
    if CLIENT_HOST_TYPE == "live":
        # Spotware's own multi-environment sample obtains the token account
        # directory through the Demo client. Authenticate the selected Live
        # account first; the Demo-only directory refresh starts after that
        # succeeds so cross-host authentication is serialized.
        ACCOUNT_IS_DEMO = False
        account_id = int(ACCOUNT_ID)
        req = ProtoOAAccountAuthReq(
            ctidTraderAccountId=account_id,
            accessToken=ACCESS_TOKEN,
        )
        print(
            f"[CTRADER AUTH] application authorized host=live; "
            f"sending account auth id={account_id}."
        )
        return active_client.send(
            req,
            clientMsgId=_request_client_msg_id("live-account-auth", account_id),
            responseTimeoutInSeconds=_AUTH_RESPONSE_TIMEOUT_SECONDS,
        ).addCallbacks(
            lambda response: account_auth_cb(response, active_client, account_id),
            lambda failure: _session_error(
                failure,
                active_client,
                account_id,
                stage=f"cTrader live account auth {account_id}",
            ),
        )
    AVAILABLE_ACCOUNTS.clear()
    ACCOUNT_IS_DEMO = None
    req = ProtoOAGetAccountListByAccessTokenReq(
        accessToken=ACCESS_TOKEN,
    )
    return active_client.send(req).addCallbacks(
        lambda response: account_list_response_cb(response, active_client),
        lambda failure: account_list_error_cb(failure, active_client),
    )
def _on_connected(connected_client):
    global CONNECTED, AUTHORIZED, AUTH_ERROR, ACCOUNT_IS_DEMO, ACCOUNT_TYPE, ACCOUNT_VERIFICATION_ERROR
    if connected_client is not client:
        return
    _clear_asset_cache()
    _clear_symbol_metadata()
    CONNECTED = True
    AUTHORIZED = False
    AUTH_ERROR = None
    ACCOUNT_IS_DEMO = None
    ACCOUNT_TYPE = None
    ACCOUNT_VERIFICATION_ERROR = None
    host_type = CLIENT_HOST_TYPE
    print(f"[CTRADER AUTH] connected host={host_type}; sending application auth.")
    req = ProtoOAApplicationAuthReq(clientId=CLIENT_ID, clientSecret=CLIENT_SECRET)
    connected_client.send(
        req,
        clientMsgId=_request_client_msg_id(f"{host_type}-application-auth"),
        responseTimeoutInSeconds=_AUTH_RESPONSE_TIMEOUT_SECONDS,
    ).addCallbacks(
        lambda response: app_auth_cb(response, connected_client),
        lambda failure: _session_error(
            failure,
            connected_client,
            stage=f"cTrader {host_type} application auth",
        ),
    )
def _on_disconnected(disconnected_client, reason):
    global CONNECTED, AUTHORIZED, ACCOUNT_IS_DEMO, ACCOUNT_TYPE, ACTIVE_ACCOUNT_ID, ACTIVE_HOST_TYPE
    if disconnected_client is not client:
        return
    _clear_asset_cache()
    _clear_symbol_metadata()
    AVAILABLE_ACCOUNTS.clear()
    CONNECTED = False
    AUTHORIZED = False
    ACCOUNT_IS_DEMO = None
    ACCOUNT_TYPE = None
    ACTIVE_ACCOUNT_ID = None
    ACTIVE_HOST_TYPE = None
    print("[INFO] Disconnected:", reason)
def _log_event(event) -> None:
    name = getattr(event, "__class__", type("x", (), {})).__name__
    large_collection_attrs = {
        "ProtoOASymbolsListRes": "symbol",
        "ProtoOASymbolByIdRes": "symbol",
        "ProtoOAAssetClassListRes": "assetClass",
        "ProtoOAAssetListRes": "asset",
    }
    if name in large_collection_attrs:
        attr_name = large_collection_attrs[name]
        items = getattr(event, attr_name, []) or []
        print(f"[CTRADER EVENT] {name}: count={len(items)}")
        return
    if name == "ProtoOAGetTrendbarsRes":
        bars = getattr(event, "trendbar", []) or []
        first = bars[0] if bars else None
        last = bars[-1] if bars else None
        first_ts = (
            getattr(first, "utcTimestampInMinutes", None)
            if first is not None
            else None
        )
        last_ts = (
            getattr(last, "utcTimestampInMinutes", None)
            if last is not None
            else None
        )
        print(f"[CTRADER TREND] bars={len(bars)} ts_range={first_ts}->{last_ts}")
        return
    try:
        payload = MessageToDict(event, preserving_proto_field_name=True)
    except Exception as e:
        payload = {"decode_error": str(e)}
    summary = _format_payload(payload)
    if name == "ProtoOAExecutionEvent":
        print(f"[CTRADER EXECUTION] {summary}")
    elif name == "ProtoOAErrorRes":
        print(f"[CTRADER ERROR] {summary}")
    elif name == "ProtoOAOrderErrorEvent":
        # Opportunistically adjust volume constraints if broker rejects for BAD_VOLUME
        print(f"[CTRADER ORDER_ERROR] {summary}")
        try:
            err = (payload or {}).get("errorCode") or ""
            desc = (payload or {}).get("description") or ""
            if str(err).upper() == "TRADING_BAD_VOLUME" and desc:
                import re
                m = re.search(r"minimum allowed volume\s*=\s*([0-9]+(?:\.[0-9]+)?)", str(desc), re.IGNORECASE)
                if m:
                    # Broker volume hints use the same protocol volume unit:
                    # cents of the symbol measurement unit.
                    min_api = int(round(float(m.group(1))))
                    sid = int(_LAST_ORDER_CTX.get("symbol_id", -1))
                    if sid in symbol_map:
                        prev = symbol_min_volume_map.get(sid)
                        symbol_min_volume_map[sid] = max(min_api, prev or 0)
                        symbol_min_verified[sid] = True
                        print(f"[VOLUME] Updated min for {symbol_map[sid]} to {min_api} (API units)")
                m2 = re.search(r"step\s*=?\s*([0-9]+(?:\.[0-9]+)?)", str(desc), re.IGNORECASE)
                if m2:
                    step_api = int(round(float(m2.group(1))))
                    sid = int(_LAST_ORDER_CTX.get("symbol_id", -1))
                    if sid in symbol_map and step_api > 0:
                        symbol_step_volume_map[sid] = step_api
                        symbol_step_verified[sid] = True
                        print(f"[VOLUME] Updated step for {symbol_map[sid]} to {step_api} (API units)")
        except Exception as e:
            print(f"[WARN] Unable to parse order error for volume hints: {e}")
    elif name == "ProtoOAAccountLogoutRes":
        print(f"[CTRADER LOGOUT] {summary}")
    elif name == "ProtoOAGetTrendbarsRes" and isinstance(payload, dict):
        bars = payload.get("trendbar") or payload.get("trendBar") or []
        count = len(bars) if isinstance(bars, list) else 0
        first_ts = last_ts = None
        if count:
            first = bars[0] if isinstance(bars[0], dict) else {}
            last = bars[-1] if isinstance(bars[-1], dict) else {}
            first_ts = first.get("utcTimestampInMinutes") or first.get("utc_timestamp_in_minutes")
            last_ts = last.get("utcTimestampInMinutes") or last.get("utc_timestamp_in_minutes")
        print(f"[CTRADER TREND] bars={count} ts_range={first_ts}->{last_ts}")
    else:
        print(f"[CTRADER EVENT] {name}: {summary}")

def _redact_sensitive_payload(value):
    """Remove credential material before broker messages are written to logs."""
    sensitive_keys = {
        "accesstoken",
        "refreshtoken",
        "clientsecret",
        "authorizationcode",
    }
    if isinstance(value, dict):
        redacted = {}
        for key, item in value.items():
            normalized = str(key).replace("_", "").lower()
            redacted[key] = "<redacted>" if normalized in sensitive_keys else _redact_sensitive_payload(item)
        return redacted
    if isinstance(value, list):
        return [_redact_sensitive_payload(item) for item in value]
    if isinstance(value, tuple):
        return tuple(_redact_sensitive_payload(item) for item in value)
    return value

def _format_payload(payload) -> str:
    payload = _redact_sensitive_payload(payload)
    try:
        txt = json.dumps(payload, ensure_ascii=False)
    except Exception:
        txt = str(payload)
    if len(txt) > 600:
        return f"{txt[:600]}... (truncated, {len(txt)} chars)"
    return txt


def _persist_execution_event(account_id, environment, order_key, execution_type, payload):
    from backend.storage.ctrader_lifecycle import record_execution_event
    from backend.storage.db import get_db

    try:
        with get_db() as db:
            db.execute("BEGIN IMMEDIATE")
            record_execution_event(db, account_id=account_id, environment=environment,
                                   client_order_id=order_key, execution_type=execution_type, payload=payload)
            db.commit()
    except Exception as exc:
        print(f"[CTRADER EVENT] lifecycle persistence failed: {exc}")


def _configure_client_callbacks(target_client) -> None:
    target_client.setConnectedCallback(_on_connected)
    target_client.setDisconnectedCallback(_on_disconnected)

    def _on_message(source_client, message):
        if source_client is not client:
            return
        try:
            event = Protobuf.extract(message)
        except Exception as e:
            print(f"[CTRADER EVENT] decode_error: {e}")
            return
        if event.__class__.__name__ == "ProtoOASpotEvent":
            sid = int(getattr(event, "symbolId", 0) or 0)
            if sid > 0 and int(getattr(event, "ctidTraderAccountId", 0) or 0) == int(ACCOUNT_ID):
                bid_raw = int(getattr(event, "bid", 0) or 0)
                ask_raw = int(getattr(event, "ask", 0) or 0)
                if bid_raw > 0 and ask_raw > 0:
                    _SPOT_QUOTES[sid] = {
                        "symbol": symbol_map.get(sid, str(sid)),
                        "bid": _decode_spot_price(bid_raw),
                        "ask": _decode_spot_price(ask_raw),
                        "timestamp": int(getattr(event, "timestamp", 0) or 0),
                    }
                    _SPOT_QUOTES_EVENT.set()
        _log_event(event)
        if event.__class__.__name__ == "ProtoOAExecutionEvent":
            # Capture immutable evidence off the Twisted reactor. A database
            # failure must not block transport; periodic reconciliation is the
            # fallback. Never route a broker mutation from this callback.
            try:
                if event.HasField("order"):
                    order_key = str(getattr(event.order, "clientOrderId", "") or "")
                    event_account = int(event.ctidTraderAccountId)
                    environment = get_active_host_type()
                    if order_key.startswith("tradeagent-intent-") and event_account == ACCOUNT_ID:
                        payload = MessageToDict(event, preserving_proto_field_name=True)
                        execution_type = event.DESCRIPTOR.fields_by_name["executionType"].enum_type.values_by_number[
                            int(event.executionType)
                        ].name
                        reactor.callInThread(
                            _persist_execution_event, event_account, environment, order_key, execution_type, payload
                        )
            except Exception as exc:
                print(f"[CTRADER EVENT] lifecycle capture failed: {exc}")
        if event.__class__.__name__ == "ProtoOAErrorRes":
            client_msg_id = getattr(message, "clientMsgId", None) or "<none>"
            print(f"[CTRADER ERROR CONTEXT] client_msg_id={client_msg_id}")

        # Spotware's official OpenApiPy samples treat successful account auth
        # as a broker event. Do not require the SDK request Deferred to resolve:
        # some Live sessions deliver ProtoOAAccountAuthRes without satisfying
        # that correlation path.
        if event.__class__.__name__ == "ProtoOAAccountAuthRes":
            event_account_id = _account_id_int(
                getattr(event, "ctidTraderAccountId", None)
            )
            if event_account_id == _account_id_int(ACCOUNT_ID):
                account_auth_cb(
                    event,
                    source_client,
                    event_account_id,
                )

    target_client.setMessageReceivedCallback(_on_message)


def _stop_client_service(target_client) -> None:
    try:
        if getattr(target_client, "running", False):
            # ctrader-open-api's Client.stopService() skips disconnected
            # services. Call the Twisted base implementation so a stale
            # reconnect loop cannot survive a Demo/Live host switch.
            ClientService.stopService(target_client)
    except Exception as exc:
        print(f"[WARN] Unable to stop previous cTrader client service: {exc}")


def configure_target_account(account_id: int, account_type: str) -> None:
    """Configure the desired account before the transport thread starts."""
    global ACCOUNT_ID, HOST_TYPE, client, CLIENT_HOST_TYPE
    global CONNECTED, AUTHORIZED, ACCOUNT_IS_DEMO
    global ACTIVE_ACCOUNT_ID, ACTIVE_HOST_TYPE
    global ACCOUNT_SWITCH_IN_PROGRESS, ACCOUNT_SWITCH_TARGET_ID, ACCOUNT_SWITCH_ERROR
    target_id = _account_id_int(account_id)
    if target_id is None:
        raise ValueError("cTrader account ID must be a positive integer.")
    target_host = _normalize_host_type(account_type)

    with _transport_lock:
        if getattr(client, "running", False):
            raise RuntimeError("cTrader transport is already running.")
        ACCOUNT_ID = target_id
        HOST_TYPE = target_host
        CONNECTED = False
        AUTHORIZED = False
        ACCOUNT_IS_DEMO = None
        ACTIVE_ACCOUNT_ID = None
        ACTIVE_HOST_TYPE = None
        ACCOUNT_SWITCH_IN_PROGRESS = False
        ACCOUNT_SWITCH_TARGET_ID = None
        ACCOUNT_SWITCH_ERROR = None
        AVAILABLE_ACCOUNTS.clear()
        _clear_asset_cache()
        _clear_symbol_metadata()
        if CLIENT_HOST_TYPE != target_host:
            client = _new_client(target_host)
            CLIENT_HOST_TYPE = target_host


def _switch_account_on_reactor(account_id: int, account_type: str) -> None:
    global client, CLIENT_HOST_TYPE, ACCOUNT_IS_DEMO, ACCOUNT_TYPE
    target_host = _normalize_host_type(account_type)
    target_id = int(account_id)
    current_client = client

    if CLIENT_HOST_TYPE == target_host:
        if bool(getattr(current_client, "isConnected", False)) or CONNECTED:
            ACCOUNT_IS_DEMO = target_host == "demo"
            req = ProtoOAAccountAuthReq(
                ctidTraderAccountId=target_id,
                accessToken=ACCESS_TOKEN,
            )
            current_client.send(
                req,
                clientMsgId=_request_client_msg_id(
                    f"{target_host}-account-auth",
                    target_id,
                ),
                responseTimeoutInSeconds=_AUTH_RESPONSE_TIMEOUT_SECONDS,
            ).addCallbacks(
                lambda response: account_auth_cb(
                    response,
                    current_client,
                    target_id,
                ),
                lambda failure: _session_error(
                    failure,
                    current_client,
                    target_id,
                    stage=f"cTrader {target_host} account auth {target_id}",
                ),
            )
        elif not getattr(current_client, "running", False):
            _configure_client_callbacks(current_client)
            current_client.startService()
        # A running but temporarily disconnected ClientService will reconnect
        # itself; _on_connected() will authenticate the desired account.
        return

    if target_host == "demo":
        _cancel_demo_directory_probe()
    next_client = _new_client(target_host)
    _configure_client_callbacks(next_client)
    client = next_client
    CLIENT_HOST_TYPE = target_host
    _stop_client_service(current_client)
    next_client.startService()


def switch_account(account_id: int, account_type: str) -> dict[str, object]:
    """Begin a fail-closed account switch without restarting Twisted's reactor."""
    global ACCOUNT_ID, HOST_TYPE, AUTHORIZED, AUTH_ERROR, ACCOUNT_IS_DEMO, ACCOUNT_TYPE
    global ACTIVE_ACCOUNT_ID, ACTIVE_HOST_TYPE
    global ACCOUNT_SWITCH_IN_PROGRESS, ACCOUNT_SWITCH_TARGET_ID, ACCOUNT_SWITCH_ERROR
    global ACCOUNT_VERIFICATION_ERROR, CONNECTED

    target_id = _account_id_int(account_id)
    if target_id is None:
        raise ValueError("cTrader account ID must be a positive integer.")
    target_host = _normalize_host_type(account_type)

    with _transport_lock:
        if ACCOUNT_SWITCH_IN_PROGRESS:
            if ACCOUNT_SWITCH_TARGET_ID == target_id:
                return {
                    "switch_started": False,
                    "already_switching": True,
                    "target_account_id": target_id,
                    "target_host_type": target_host,
                }
            raise RuntimeError("Another cTrader account switch is already in progress.")

        if (
            AUTHORIZED
            and ACTIVE_ACCOUNT_ID == target_id
            and ACTIVE_HOST_TYPE == target_host
        ):
            ACCOUNT_ID = target_id
            HOST_TYPE = target_host
            _refresh_account_flags()
            return {
                "switch_started": False,
                "already_active": True,
                "target_account_id": target_id,
                "target_host_type": target_host,
            }

        cross_host = CLIENT_HOST_TYPE != target_host
        ACCOUNT_ID = target_id
        HOST_TYPE = target_host
        AUTHORIZED = False
        AUTH_ERROR = "cTrader account switch in progress."
        ACCOUNT_IS_DEMO = None
        ACCOUNT_TYPE = None
        ACCOUNT_VERIFICATION_ERROR = "cTrader account switch in progress."
        ACTIVE_ACCOUNT_ID = None
        ACTIVE_HOST_TYPE = None
        ACCOUNT_SWITCH_IN_PROGRESS = True
        ACCOUNT_SWITCH_TARGET_ID = target_id
        ACCOUNT_SWITCH_ERROR = None
        if cross_host:
            CONNECTED = False
        _clear_asset_cache()
        _clear_symbol_metadata()
        _refresh_account_flags()

        if getattr(reactor, "running", False):
            reactor.callFromThread(
                _switch_account_on_reactor,
                target_id,
                target_host,
            )
        else:
            _switch_account_on_reactor(target_id, target_host)

    return {
        "switch_started": True,
        "already_active": False,
        "cross_host": cross_host,
        "target_account_id": target_id,
        "target_host_type": target_host,
    }


def init_client():
    current_client = client
    _configure_client_callbacks(current_client)
    current_client.startService()
    if not getattr(reactor, "running", False):
        reactor.run(installSignalHandlers=False)


def is_connected() -> bool:
    return CONNECTED

def is_authorized() -> bool:
    return AUTHORIZED

def is_symbol_metadata_ready() -> bool:
    return bool(CONNECTED and AUTHORIZED and SYMBOL_METADATA_READY)


def get_auth_error() -> str | None:
    return AUTH_ERROR

def get_last_auth_attempt() -> datetime | None:
    return LAST_AUTH_ATTEMPT_AT


def is_account_confirmed() -> bool:
    """Return whether the configured cTrader account is the authenticated active session."""
    if ACTIVE_HOST_TYPE not in {"demo", "live"} or ACCOUNT_IS_DEMO is None:
        return False
    expected_demo = ACTIVE_HOST_TYPE == "demo"
    return bool(
        CONNECTED
        and AUTHORIZED
        and ACTIVE_ACCOUNT_ID == _account_id_int(ACCOUNT_ID)
        and ACCOUNT_IS_DEMO is expected_demo
    )


def is_demo_account_confirmed() -> bool:
    """Backward-compatible demo-specific view of the generic account confirmation."""
    return bool(is_account_confirmed() and ACTIVE_HOST_TYPE == "demo")


def get_account_verification_error() -> str | None:
    return ACCOUNT_VERIFICATION_ERROR


def get_active_account_id() -> int | None:
    return _account_id_int(ACTIVE_ACCOUNT_ID)


def get_active_host_type() -> str:
    return ACTIVE_HOST_TYPE if ACTIVE_HOST_TYPE in {"demo", "live"} else "unknown"


def is_account_switch_in_progress() -> bool:
    return bool(ACCOUNT_SWITCH_IN_PROGRESS)


def get_account_switch_target_id() -> int | None:
    return _account_id_int(ACCOUNT_SWITCH_TARGET_ID)


def get_account_switch_error() -> str | None:
    return ACCOUNT_SWITCH_ERROR


def get_available_accounts() -> list[dict[str, object]]:
    """Return broker-reported accounts authorized by the current access token."""
    return [dict(account) for account in AVAILABLE_ACCOUNTS]


def _trendbar_lookback_minutes(tf: str, n: int | None) -> int:
    tf_min_map = {
        "M1": 1,
        "M5": 5,
        "M15": 15,
        "M30": 30,
        "H1": 60,
        "H4": 240,
        "D1": 1440,
        "W1": 10080,
    }
    minutes_needed = (n or 1000) * tf_min_map.get(tf.upper(), 5)
    # A short request made on a weekend/holiday otherwise returns no bars and
    # forces a second 12-second request. One week covers the latest session.
    return max(int(minutes_needed * 1.2), 7 * 24 * 60)



# ── OHLC fetch (local event; handles errors; timeout) ──────────────────────
# --- replace get_ohlc_data() body with this version ---
def get_ohlc_data(symbol: str, tf: str = "D1", n: int = 10):
    sid = symbol_name_to_id.get(symbol.upper())
    if sid is None:
        raise ValueError(f"Unknown symbol '{symbol}'")

    now = resolve_clock(None).now().replace(tzinfo=timezone.utc)
    buffer_minutes = _trendbar_lookback_minutes(tf, n)
    from_time = now - timedelta(minutes=buffer_minutes)

    start_ms = int(calendar.timegm(from_time.utctimetuple())) * 1000
    end_ms = int(calendar.timegm(now.utctimetuple())) * 1000

    from_time_fb = now - timedelta(days=60)
    fb_start = int(calendar.timegm(from_time_fb.utctimetuple())) * 1000
    event_rows = fetch_with_fallback(
        request_factory=lambda page_start, page_end: ProtoOAGetTrendbarsReq(
            symbolId=sid, ctidTraderAccountId=ACCOUNT_ID,
            period=getattr(ProtoOATrendbarPeriod, tf),
            fromTimestamp=page_start, toTimestamp=page_end,
        ),
        rows_attr="trendbar", start_ms=start_ms, end_ms=end_ms,
        fallback_start_ms=fb_start, timestamp_fields=("utcTimestampInMinutes",),
        key_fields=("utcTimestampInMinutes",), label=f"cTrader trendbars {symbol} {tf}",
        send_page=_send_read_event, timestamp_multiplier=60_000,
    )

    out = [_decode_trendbar(tb) for tb in event_rows]
    if not out:
        raise RuntimeError(f"trendbars error for {symbol} {tf}: empty response after fallback")
    print(f"[DEBUG] OHLC Success for {symbol} {tf}: returned {len(out)} bars")
    rows = out[-n:] if n else out
    return HistoricalRows(rows, complete=event_rows.complete, has_more=event_rows.has_more, pages=event_rows.pages)


# --- reconcile snapshot helpers ---
def _parse_reconcile_positions(obj):
    rows = []
    for p in getattr(obj, "position", []):
        td = p.tradeData
        sid = getattr(td, "symbolId", None)
        md = getattr(p, "moneyDigits", None)
        try:
            if md is not None and sid is not None:
                symbol_money_digits_map[int(sid)] = int(md)
        except Exception:
            pass

        rows.append(dict(
            symbol_name=symbol_map.get(sid, str(sid)),
            symbol_id=sid,
            digits=symbol_digits_map.get(sid),
            money_digits=symbol_money_digits_map.get(int(sid)) if sid is not None else None,
            used_margin=_decode_money(getattr(p, "usedMargin", 0), int(md or 0)),
            position_id=p.positionId,
            client_order_label=str(getattr(td, "label", "") or ""),
            stop_loss_trigger_method=(
                p.DESCRIPTOR.fields_by_name["stopLossTriggerMethod"].enum_type.values_by_number[
                    int(p.stopLossTriggerMethod)
                ].name if "stopLossTriggerMethod" in p.DESCRIPTOR.fields_by_name else None
            ),
            direction="buy" if td.tradeSide == ProtoOATradeSide.BUY else "sell",
            entry_price=_decode_px(sid, getattr(p, "price", 0)),
            volume_lots=protocol_volume_to_lots(int(sid), td.volume) if sid is not None else None,
            stop_loss=_decode_px(sid, getattr(p, "stopLoss", None)) if getattr(p, "stopLoss", None) not in (None, 0) else None,
            take_profit=_decode_px(sid, getattr(p, "takeProfit", None)) if getattr(p, "takeProfit", None) not in (None, 0) else None,
        ))
    return rows


def get_reconcile_snapshot():
    expected_account = ACCOUNT_ID
    expected_client = client
    result = reconcile_snapshot(
        client=expected_client,
        request_factory=lambda account_id: ProtoOAReconcileReq(ctidTraderAccountId=account_id),
        account_id=expected_account,
        parser=_parse_reconcile_positions,
        extractor=Protobuf.extract,
    )
    err = result.get("error")
    if ACCOUNT_ID != expected_account or client is not expected_client:
        err = "account changed during reconciliation"
    result["error"] = err
    return result


def get_open_positions():
    snapshot = get_reconcile_snapshot()
    if snapshot.get("error"):
        raise RuntimeError(f"cTrader position reconciliation failed: {snapshot['error']}")
    return snapshot["positions"]


def get_pending_orders():
    snapshot = get_reconcile_snapshot()
    if snapshot.get("error"):
        raise RuntimeError(f"cTrader order reconciliation failed: {snapshot['error']}")
    return snapshot["orders"]


def _extract_response_or_raise(raw, label: str):
    if isinstance(raw, dict) and raw.get("status") == "failed":
        raise RuntimeError(f"{label} failed: {raw.get('error') or 'unknown error'}")
    event = Protobuf.extract(raw)
    if getattr(event, "__class__", type("x", (object,), {})).__name__ == "ProtoOAErrorRes" or hasattr(event, "errorCode"):
        code = getattr(event, "errorCode", "ERR")
        description = getattr(event, "description", "")
        raise RuntimeError(f"{label} failed: {code} {description}".strip())
    return event


def _clear_asset_cache() -> None:
    global _asset_cache_account_id
    with _asset_cache_lock:
        _asset_name_cache.clear()
        _asset_cache_account_id = None


def _get_deposit_currency(deposit_asset_id: int) -> str:
    """Resolve the account deposit currency with a session-scoped asset cache."""
    global _asset_cache_account_id

    account_id = int(ACCOUNT_ID)
    asset_id = int(deposit_asset_id)
    with _asset_cache_lock:
        if _asset_cache_account_id == account_id:
            cached = _asset_name_cache.get(asset_id)
            if cached:
                return cached
        else:
            _asset_name_cache.clear()
            _asset_cache_account_id = None

        assets_raw = wait_for_deferred(
            client.send(
                ProtoOAAssetListReq(ctidTraderAccountId=account_id),
                responseTimeoutInSeconds=10,
            ),
            timeout=12,
        )
        assets_event = _extract_response_or_raise(assets_raw, "cTrader asset list")
        names: dict[int, str] = {}
        for asset in list(getattr(assets_event, "asset", []) or []):
            try:
                current_id = int(getattr(asset, "assetId", 0) or 0)
            except (TypeError, ValueError):
                continue
            current_name = str(getattr(asset, "name", "") or "").strip().upper()
            if current_id > 0 and current_name:
                names[current_id] = current_name

        _asset_name_cache.clear()
        _asset_name_cache.update(names)
        _asset_cache_account_id = account_id
        currency = _asset_name_cache.get(asset_id)
        if not currency:
            raise RuntimeError(
                f"cTrader deposit asset {asset_id} was not returned by the asset list."
            )
        return currency


def get_symbol_asset_currencies(symbol_id: int) -> tuple[str | None, str | None]:
    """Return broker-declared (base, quote) currencies for a symbol."""
    base_id = symbol_base_asset_map.get(int(symbol_id))
    quote_id = symbol_quote_asset_map.get(int(symbol_id))
    if base_id is None and quote_id is None:
        return None, None
    try:
        if _asset_cache_account_id != int(ACCOUNT_ID):
            _get_deposit_currency(int(quote_id or base_id or 0))
        return _asset_name_cache.get(base_id), _asset_name_cache.get(quote_id)
    except Exception:
        return _asset_name_cache.get(base_id), _asset_name_cache.get(quote_id)


def _decode_money(raw, money_digits: int) -> float:
    return float(raw or 0) / float(10 ** max(int(money_digits or 0), 0))


def get_account_snapshot() -> dict[str, object]:
    """Return authoritative monetary state for the authenticated active cTrader account."""
    if not is_account_confirmed():
        reason = (
            get_account_verification_error()
            or "The selected cTrader account is not the authenticated active account."
        )
        raise RuntimeError(f"cTrader account snapshot blocked: {reason}")

    trader_raw = wait_for_deferred(
        client.send(
            ProtoOATraderReq(ctidTraderAccountId=ACCOUNT_ID),
            responseTimeoutInSeconds=10,
        ),
        timeout=12,
    )
    trader_event = _extract_response_or_raise(trader_raw, "cTrader trader snapshot")
    trader = getattr(trader_event, "trader", None)
    if trader is None:
        raise RuntimeError("cTrader trader snapshot did not include trader account data.")

    global ACCOUNT_TYPE
    account_type_value = getattr(trader, "accountType", None)
    if account_type_value is not None:
        try:
            ACCOUNT_TYPE = trader.DESCRIPTOR.fields_by_name["accountType"].enum_type.values_by_number[
                int(account_type_value)
            ].name
        except Exception:
            ACCOUNT_TYPE = str(account_type_value).upper()
    money_digits = int(getattr(trader, "moneyDigits", 0) or 0)
    balance = _decode_money(getattr(trader, "balance", 0), money_digits)
    deposit_asset_id = int(getattr(trader, "depositAssetId", 0) or 0)
    if deposit_asset_id <= 0:
        raise RuntimeError("cTrader trader snapshot did not include a valid deposit asset id.")

    currency = _get_deposit_currency(deposit_asset_id)

    pnl_raw = wait_for_deferred(
        client.send(
            ProtoOAGetPositionUnrealizedPnLReq(ctidTraderAccountId=ACCOUNT_ID),
            responseTimeoutInSeconds=10,
        ),
        timeout=12,
    )
    pnl_event = _extract_response_or_raise(pnl_raw, "cTrader unrealized P&L")
    pnl_money_digits = int(getattr(pnl_event, "moneyDigits", 0) or 0)
    unrealized_pnl = sum(
        _decode_money(getattr(item, "netUnrealizedPnL", 0), pnl_money_digits)
        for item in list(getattr(pnl_event, "positionUnrealizedPnL", []) or [])
    )

    return {
        "account_id": int(ACCOUNT_ID),
        "account_type": ACCOUNT_TYPE,
        "currency": currency,
        "balance": float(balance),
        "unrealized_pnl": float(unrealized_pnl),
        "equity": float(balance + unrealized_pnl),
        "free_margin": None,
        "money_digits": money_digits,
        "deposit_asset_id": deposit_asset_id,
        "source": "ctrader",
        "verified": True,
        "as_of": resolve_clock(None).now().replace(tzinfo=timezone.utc).isoformat(),
    }


def get_free_margin() -> float:
    """Calculate free margin from authoritative equity and reconciled positions."""
    snapshot = get_account_snapshot()
    reconcile = get_reconcile_snapshot()
    if reconcile.get("error"):
        raise RuntimeError(f"cTrader free-margin reconciliation failed: {reconcile['error']}")
    used_margin = sum(float(row.get("used_margin") or 0.0) for row in reconcile.get("positions", []))
    free_margin = float(snapshot["equity"]) - used_margin
    return free_margin


def get_deals_by_position_id(position_id: int, *, from_timestamp: int | None = None, to_timestamp: int | None = None):
    """Return cTrader execution deals for one position id.

    Historical deal data is the authoritative source for actual broker close
    price and realized P&L after a demo position disappears from reconcile.

    Some released cTrader OpenApiPy protobuf schemas still mark fromTimestamp
    and toTimestamp as required for ProtoOADealListByPositionIdReq even though
    the current public API docs describe them as optional. TcpProtocol queues
    serialization asynchronously, so leaving a required proto2 field unset can
    surface only as a response timeout. Always populate both fields.
    """
    now_ms = int(utc_timestamp(resolve_clock(None).now()) * 1000)
    # Historical endpoints reject future period boundaries.
    end_ms = now_ms if to_timestamp is None else min(now_ms, max(0, int(to_timestamp)))
    start_ms = (
        max(0, end_ms - 2 * 24 * 60 * 60 * 1000)
        if from_timestamp is None
        else max(0, int(from_timestamp))
    )
    # Server contract caps timestamps at 19 Jan 2038.
    end_ms = min(end_ms, 2_147_483_646_000)
    if end_ms < start_ms:
        start_ms, end_ms = end_ms, start_ms

    return fetch_paginated(
        request_factory=lambda page_start, page_end: ProtoOADealListByPositionIdReq(
            ctidTraderAccountId=ACCOUNT_ID,
            positionId=int(position_id),
            fromTimestamp=page_start,
            toTimestamp=page_end,
        ), rows_attr="deal", start_ms=start_ms, end_ms=end_ms,
        timestamp_fields=("executionTimestamp", "createTimestamp", "utcLastUpdateTimestamp"),
        key_fields=("dealId", "orderId"), label="cTrader deal history", send_page=_send_read_event,
    )


def get_account_deals(*, from_timestamp: int, to_timestamp: int, max_rows: int = 500):
    """Return raw cTrader account deals for a bounded history window."""
    start_ms = max(0, int(from_timestamp))
    now_ms = int(utc_timestamp(resolve_clock(None).now()) * 1000)
    end_ms = min(now_ms, max(0, int(to_timestamp)), 2_147_483_646_000)
    if end_ms < start_ms:
        start_ms, end_ms = end_ms, start_ms

    return fetch_paginated(
        request_factory=lambda page_start, page_end: ProtoOADealListReq(
            ctidTraderAccountId=ACCOUNT_ID,
            fromTimestamp=page_start,
            toTimestamp=page_end,
            maxRows=max(1, min(1000, int(max_rows))),
        ), rows_attr="deal", start_ms=start_ms, end_ms=end_ms,
        timestamp_fields=("executionTimestamp", "createTimestamp", "utcLastUpdateTimestamp"),
        key_fields=("dealId", "orderId"), label="cTrader account deal history", send_page=_send_read_event,
    )


def get_account_orders(*, from_timestamp: int, to_timestamp: int):
    """Return raw cTrader account orders for a bounded history window."""
    start_ms = max(0, int(from_timestamp))
    now_ms = int(utc_timestamp(resolve_clock(None).now()) * 1000)
    end_ms = min(now_ms, max(0, int(to_timestamp)), 2_147_483_646_000)
    if end_ms < start_ms:
        start_ms, end_ms = end_ms, start_ms

    return fetch_paginated(
        request_factory=lambda page_start, page_end: ProtoOAOrderListReq(
            ctidTraderAccountId=ACCOUNT_ID,
            fromTimestamp=page_start,
            toTimestamp=page_end,
        ), rows_attr="order", start_ms=start_ms, end_ms=end_ms,
        timestamp_fields=("utcLastUpdateTimestamp", "executionTimestamp", "expirationTimestamp"),
        key_fields=("orderId", "clientOrderId"), label="cTrader account order history", send_page=_send_read_event,
    )


def get_spot_quotes(symbols: list[str] | tuple[str, ...], *, timeout: float = 8.0) -> dict[str, dict[str, object]]:
    """Read current bid/ask quotes through the cTrader spot subscription.

    This is a read-only observation and is deliberately reported as current,
    not historical, spread evidence.
    """
    symbol_ids = [
        int(symbol_name_to_id[symbol.upper()])
        for symbol in symbols
        if symbol.upper() in symbol_name_to_id
    ]
    if not symbol_ids:
        return {}
    _SPOT_QUOTES.clear()
    _SPOT_QUOTES_EVENT.clear()
    req = ProtoOASubscribeSpotsReq(
        ctidTraderAccountId=ACCOUNT_ID,
        symbolId=symbol_ids,
        subscribeToSpotTimestamp=True,
    )
    raw = wait_for_deferred(client.send(req, responseTimeoutInSeconds=10), timeout=12)
    event = _extract_response_or_raise(raw, "cTrader spot subscription")
    if event.__class__.__name__ == "ProtoOAErrorRes":
        raise RuntimeError(
            f"cTrader spot subscription failed: {getattr(event, 'errorCode', 'ERR')} "
            f"{getattr(event, 'description', '')}".strip()
        )
    _SPOT_QUOTES_EVENT.wait(max(0.1, float(timeout)))
    result = {
        str(row["symbol"]): dict(row)
        for sid, row in _SPOT_QUOTES.items()
        if sid in symbol_ids
    }
    try:
        client.send(
            ProtoOAUnsubscribeSpotsReq(ctidTraderAccountId=ACCOUNT_ID, symbolId=symbol_ids),
            responseTimeoutInSeconds=10,
        )
    except Exception:
        pass
    return result


def get_expected_margin(symbol: str, volume_lots: float = 0.01) -> dict[str, object]:
    """Read broker-calculated buy/sell margin for a volume, without an order."""
    sid = symbol_name_to_id.get(symbol.upper())
    if sid is None:
        raise ValueError(f"Unknown cTrader symbol: {symbol}")
    return expected_margin_read(
        symbol=symbol, volume_lots=float(volume_lots), symbol_id=int(sid),
        volume_to_units=volume_lots_to_units,
        request_factory=lambda symbol_id, volume: ProtoOAExpectedMarginReq(
            ctidTraderAccountId=ACCOUNT_ID, symbolId=symbol_id, volume=[volume],
        ),
        send_event=lambda request, label: _send_read_event(request, label),
    )


# ── place order ───────────────────────────────────────────────────────────-
def build_order_request(
    *, account_id, symbol_id, order_type, side, volume,
    price=None, stop_loss=None, take_profit=None, client_msg_id=None,
    reference_price=None,
):
    """Construct the real OpenApiPy protobuf without touching transport."""
    kind = order_type.upper()
    req = ProtoOANewOrderReq(
        ctidTraderAccountId=account_id,
        symbolId=symbol_id,
        orderType=ProtoOAOrderType.Value(kind),
        tradeSide=ProtoOATradeSide.Value(side.upper()),
        volume=int(volume),
    )
    if client_msg_id:
        if len(client_msg_id) > 50:
            raise ValueError("cTrader clientOrderId exceeds 50 characters")
        # clientMsgId is a transport correlation ID, not a persisted broker order ID.
        req.clientOrderId = client_msg_id
        # Position tradeData exposes the order label in reconciliation.
        req.label = client_msg_id
    if kind == "MARKET" and reference_price is not None:
        # Relative SL/TP are integer price distances in 1/100000 units,
        # independent of the symbol's display digits. Round down, never widen.
        from decimal import Decimal, ROUND_DOWN

        reference = Decimal(str(reference_price))
        if not reference.is_finite() or reference <= 0:
            raise ValueError("Invalid market protection reference price")
        sign = Decimal(1 if side.upper() == "BUY" else -1)
        for field, target, direction in (
            ("relativeStopLoss", stop_loss, -sign),
            ("relativeTakeProfit", take_profit, sign),
        ):
            if target is None:
                continue
            distance = (Decimal(str(target)) - reference) * direction
            if not distance.is_finite() or distance <= 0:
                raise ValueError(f"Invalid direction for {field}")
            units = int((distance * 100000).to_integral_value(rounding=ROUND_DOWN))
            if units <= 0:
                raise ValueError(f"Distance below protocol precision for {field}")
            setattr(req, field, units)
    if kind in {"LIMIT", "STOP"}:
        if price is None:
            raise ValueError(f"{kind} order requires price.")
        if kind == "LIMIT":
            req.limitPrice = _px_sym(symbol_id, price)
        else:
            req.stopPrice = _px_sym(symbol_id, price)
        if stop_loss is not None:
            req.stopLoss = _px_sym(symbol_id, stop_loss)
        if take_profit is not None:
            req.takeProfit = _px_sym(symbol_id, take_profit)
    return req


def decode_market_execution(event, *, account_id, client_order_id=None,
                            symbol_id=None, side=None, requested_volume=None):
    """Classify an actual broker event; acceptance alone never confirms a fill."""
    if getattr(event, "ctidTraderAccountId", None) != account_id:
        return {"status": "ambiguous", "error": "Broker response account mismatch"}
    # Protobuf exposes optional fields as attributes even when absent.
    if event.HasField("errorCode"):
        return {"status": "order_rejected", "error": str(event.errorCode)}
    try:
        field = event.DESCRIPTOR.fields_by_name["executionType"]
        execution_type = field.enum_type.values_by_number[int(event.executionType)].name
        info = {
            "status": "ambiguous",
            "execution_type": execution_type,
            "ack": MessageToDict(event, preserving_proto_field_name=True),
        }
        if client_order_id and (
            not event.HasField("order") or getattr(event.order, "clientOrderId", None) != client_order_id
        ):
            return info
        if execution_type == "ORDER_REJECTED":
            info["status"] = "order_rejected"
        elif execution_type == "ORDER_ACCEPTED":
            info["status"] = "acknowledged"
        elif execution_type in {"ORDER_FILLED", "ORDER_PARTIAL_FILL"}:
            if not event.HasField("position") or not event.HasField("deal"):
                return info
            position_id = int(event.position.positionId)
            deal_id = int(event.deal.dealId)
            if position_id <= 0 or deal_id <= 0 or int(event.deal.positionId) != position_id:
                return info
            trade = event.position.tradeData
            if symbol_id is not None and int(trade.symbolId) != int(symbol_id):
                return info
            if side is not None and int(trade.tradeSide) != ProtoOATradeSide.Value(side.upper()):
                return info
            actual_volume = int(trade.volume)
            if actual_volume <= 0 or float(event.position.price) <= 0:
                return info
            if requested_volume is not None and (
                actual_volume > int(requested_volume)
                or (execution_type == "ORDER_FILLED" and actual_volume != int(requested_volume))
            ):
                return info
            info.update(
                position_id=position_id,
                volume_api_units=actual_volume,
                broker_deal_id=deal_id,
                entry_price=float(event.position.price),
                status="executed" if execution_type == "ORDER_FILLED" else "partially_filled",
            )
        return info
    except (AttributeError, KeyError, TypeError, ValueError) as exc:
        return {"status": "ambiguous", "error": str(exc)}


def place_order(
    *, client, account_id, symbol_id,
    order_type, side, volume,
    price=None, stop_loss=None, take_profit=None,
    client_msg_id=None, reference_price=None,
):
    req = build_order_request(
        account_id=account_id, symbol_id=symbol_id, order_type=order_type,
        side=side, volume=volume, price=price, stop_loss=stop_loss,
        take_profit=take_profit, client_msg_id=client_msg_id,
        reference_price=reference_price,
    )
    global _LAST_ORDER_CTX
    _LAST_ORDER_CTX = {"symbol_id": int(symbol_id), "ts": int(utc_timestamp(resolve_clock(None).now()))}
    d = client.send(req, clientMsgId=client_msg_id, responseTimeoutInSeconds=12)
    if order_type.upper() == "MARKET":
        # The execution engine owns post-fill target verification and fail-safe
        # handling. Never start a detached worker that searches by symbol/side.
        d.addCallback(lambda res: decode_market_execution(
            Protobuf.extract(res), account_id=account_id, client_order_id=client_msg_id,
            symbol_id=symbol_id, side=side, requested_volume=volume,
        ))
    return d

def _decode_px_1e5(raw):
    if raw in (None, 0):
        return None
    try:
        return float(raw) / _PRICE_FACTOR
    except Exception:
        try:
            return float(raw)
        except Exception:
            return None

# ── amend helpers ──────────────────────────────────────────────────────────
def modify_position_sltp(client, account_id, position_id, stop_loss=None, take_profit=None, symbol_id=None):
    req = ProtoOAAmendPositionSLTPReq(ctidTraderAccountId = account_id, positionId = position_id)
    if stop_loss   is not None: req.stopLoss   = _px_sym(symbol_id, stop_loss)
    if take_profit is not None: req.takeProfit = _px_sym(symbol_id, take_profit)
    if "stopLossTriggerMethod" in req.DESCRIPTOR.fields_by_name and stop_loss is not None:
        field = req.DESCRIPTOR.fields_by_name["stopLossTriggerMethod"]
        req.stopLossTriggerMethod = field.enum_type.values_by_name["TRADE"].number
    # Increase timeout to avoid default 5s cancellation
    return client.send(req, responseTimeoutInSeconds=20)


def close_position(*, client, account_id, position_id, symbol_id, volume_lots):
    req = ProtoOAClosePositionReq(
        ctidTraderAccountId=account_id,
        positionId=position_id,
    )
    # ProtoOAClosePositionReq.volume is required and uses the same protocol
    # volume representation (0.01 of a measurement unit) as order volume.
    req.volume = volume_lots_to_units(int(symbol_id), volume_lots)
    return client.send(req, responseTimeoutInSeconds=20)

def modify_pending_order_sltp(client, account_id, order_id, version, stop_loss=None, take_profit=None, symbol_id=None):
    req = ProtoOAAmendOrderReq(
        ctidTraderAccountId = account_id,
        orderId             = order_id,
        version             = version,
    )
    if stop_loss   is not None: req.stopLoss   = _px_sym(symbol_id, stop_loss)
    if take_profit is not None: req.takeProfit = _px_sym(symbol_id, take_profit)
    return client.send(req, responseTimeoutInSeconds=20)

# ── blocking helper used by FastAPI layer ─────────────────────────────────
def wait_for_deferred(deferred, timeout=40):
    ev = threading.Event()
    outcome = {"resolved": False, "value": None, "error": None}

    def _ok(res):
        outcome["resolved"] = True
        outcome["value"] = res
        ev.set()
        return res

    def _err(err):
        outcome["resolved"] = True
        outcome["error"] = err
        ev.set()
        return err

    deferred.addCallbacks(_ok, _err)

    if not ev.wait(timeout):
        msg = "deferred timeout"
        print(f"[FATAL] Deferred result timeout or failure: {msg}")
        return {"status": "failed", "error": msg}

    if outcome["error"] is not None:
        err = outcome["error"]
        err_txt = getattr(getattr(err, "value", err), "message", None) or str(err)
        print(f"[FATAL] Deferred result timeout or failure: {err_txt}")
        return {"status": "failed", "error": err_txt}

    return outcome["value"]
# Polling config for post-fill SL/TP amendment
try:
    AMEND_POLL_ATTEMPTS = int(os.getenv("SLTP_AMEND_POLL_ATTEMPTS", "25"))  # ~50s @ 2s
except Exception:
    AMEND_POLL_ATTEMPTS = 25
try:
    AMEND_POLL_INTERVAL = float(os.getenv("SLTP_AMEND_POLL_INTERVAL", "2.0"))
except Exception:
    AMEND_POLL_INTERVAL = 2.0
