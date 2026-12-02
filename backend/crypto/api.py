"""Feature-gated research endpoints. No execution or account endpoints."""
from __future__ import annotations

import os
import time
from datetime import UTC, date, datetime, timedelta

import pandas as pd
from fastapi import APIRouter, Depends, HTTPException, Query

from backend.api.auth import authenticate_request
from backend.crypto.backtest import PLAYBOOK_ID, run_spot_backtest
from backend.crypto.onchain import evaluate_onchain_candidate
from backend.crypto.paper import CryptoPaperEngine
from backend.crypto.providers import (
    SPOT_SYMBOLS,
    ProviderError,
    ScanCache,
    binance_book_ticker,
    binance_candles,
    binance_historical_candles,
    binance_symbol_rules,
    gmgn_trending,
)
from backend.crypto.risk import SymbolRules
from backend.crypto.storage import CryptoPaperStore
from backend.crypto.strategies import momentum_snapshot
from backend.crypto.worker import CryptoPaperWorker
from backend.research.trial_ledger import (
    Candidate,
    HoldoutViolationError,
    TrialLedger,
    TrialOutcome,
    TrialWindow,
    evaluate_candidate,
)

router = APIRouter(
    prefix="/api/v1/crypto", tags=["crypto"],
    dependencies=[Depends(authenticate_request)],
)
spot_cache = ScanCache()
gmgn_cache = ScanCache()
crypto_ledger = TrialLedger()
paper_engine: CryptoPaperEngine | None = None
paper_worker: CryptoPaperWorker | None = None


def enabled() -> bool:
    return os.getenv("CRYPTO_ENABLED", "").strip().lower() in {"1", "true", "yes"}


def backtest_enabled() -> bool:
    return enabled() and os.getenv("CRYPTO_BACKTEST_ENABLED", "").strip().lower() in {"1", "true", "yes"}


def paper_kill_switch_enabled() -> bool:
    return os.getenv("CRYPTO_PAPER_KILL_SWITCH", "").strip().lower() in {"1", "true", "yes"}


def _paper_engine() -> CryptoPaperEngine:
    global paper_engine
    if paper_engine is None:
        paper_engine = CryptoPaperEngine(CryptoPaperStore())
    return paper_engine


def _paper_worker() -> CryptoPaperWorker:
    global paper_worker
    if paper_worker is None:
        paper_worker = CryptoPaperWorker(_paper_engine(), kill_switch=paper_kill_switch_enabled)
    return paper_worker


def require_enabled() -> None:
    if not enabled():
        raise HTTPException(status_code=403, detail="crypto_disabled")


@router.get("/status")
def status():
    return {
        "enabled": enabled(),
        "backtest_enabled": backtest_enabled(),
        "mode": "RESEARCH",
        "execution_enabled": False,
        "paper_enabled": enabled(),
        "paper_kill_switch": paper_kill_switch_enabled(),
        "gmgn_key_configured": bool(os.getenv("GMGN_API_KEY", "").strip()),
    }


@router.get("/health/providers")
def provider_health(_: None = Depends(require_enabled)):
    return {
        "mode": "RESEARCH", "providers": {
            "binance_spot": spot_cache.health(), "gmgn_solana": gmgn_cache.health(),
        }, "execution_enabled": False,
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
        if not error:
            rows = [evaluate_onchain_candidate(row, now_ms=fetched) for row in rows]
            _paper_engine().store.record_onchain_snapshot(rows, observed_ms=fetched)
    else:
        raise HTTPException(status_code=404, detail="unknown_crypto_market")
    return {"market": market, "mode": "RESEARCH", "rows": rows,
            "error": error, "fetched_at_ms": fetched, "execution_enabled": False}


@router.get("/onchain/observations")
def onchain_observations(_: None = Depends(require_enabled)):
    rows = _paper_engine().store.onchain_observations()
    return {"mode": "RESEARCH", "rows": rows, "historical_backtest": "NOT_RUN",
            "execution_enabled": False}


def _validate_spot_symbol(symbol: str) -> str:
    symbol = symbol.upper()
    if symbol not in SPOT_SYMBOLS:
        raise HTTPException(status_code=404, detail="unknown_crypto_symbol")
    return symbol


@router.post("/paper/spot/{symbol}/wallets")
def create_paper_wallets(symbol: str, _: None = Depends(require_enabled)):
    symbol = _validate_spot_symbol(symbol)
    engine = _paper_engine()
    created_ms = int(time.time() * 1000)
    wallets = []
    for amount in (1, 5, 10):
        wallet = engine.create_spot_wallet(symbol=symbol, initial_cash=amount, created_ms=created_ms)
        wallets.append(engine.snapshot(wallet["wallet_id"]))
    return {"mode": "PAPER", "instrument": f"binance:{symbol}", "wallets": wallets,
            "execution_enabled": False}


@router.get("/paper/spot/{symbol}/wallets")
def list_paper_wallets(symbol: str, _: None = Depends(require_enabled)):
    symbol = _validate_spot_symbol(symbol)
    engine = _paper_engine()
    mark_price = None
    mark_quote_ms = None
    mark_error = None
    try:
        quote = binance_book_ticker(symbol)
        mark_price = quote["bid"]
        mark_quote_ms = int(quote["fetched_ms"])
    except ProviderError as exc:
        mark_error = str(exc)
    wallets = []
    for amount in (1, 5, 10):
        wallet_id = f"crypto:spot:{symbol}:momentum-v1:{amount}"
        try:
            wallets.append(engine.snapshot(wallet_id, mark_price=mark_price))
        except KeyError:
            continue
    return {"mode": "PAPER", "instrument": f"binance:{symbol}", "wallets": wallets,
            "mark_quote_ms": mark_quote_ms, "mark_error": mark_error,
            "execution_enabled": False}


@router.post("/paper/spot/{symbol}/step")
def step_paper_wallets(symbol: str, _: None = Depends(require_enabled)):
    symbol = _validate_spot_symbol(symbol)
    engine = _paper_engine()
    try:
        bars = binance_candles(symbol)
        rule_values = binance_symbol_rules(symbol)
        quote = binance_book_ticker(symbol)
    except ProviderError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    if not bars:
        raise HTTPException(status_code=503, detail="binance_no_closed_candles")
    rules = SymbolRules(**rule_values)
    results = []
    for amount in (1, 5, 10):
        wallet_id = f"crypto:spot:{symbol}:momentum-v1:{amount}"
        try:
            engine.store.wallet(wallet_id)
        except KeyError:
            continue
        try:
            executed = engine.execute_pending_at_quote(
                wallet_id, bid=quote["bid"], ask=quote["ask"], bid_qty=quote["bid_qty"],
                ask_qty=quote["ask_qty"], quote_ms=int(quote["fetched_ms"]), rules=rules,
                kill_switch=paper_kill_switch_enabled(),
            )
            actions = engine.process_closed_bars(wallet_id, bars, rules=rules,
                                                 kill_switch=paper_kill_switch_enabled(), fill_next_open=False,
                                                 prime_history=True)
            if executed:
                actions = [executed, *actions]
        except ValueError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        results.append({"wallet_id": wallet_id, "actions": actions, "state": engine.snapshot(wallet_id,
                                                                                               mark_price=quote["bid"])})
    return {"mode": "PAPER", "instrument": f"binance:{symbol}", "results": results,
            "execution_enabled": False}


@router.get("/paper/worker/status")
def paper_worker_status(_: None = Depends(require_enabled)):
    return _paper_worker().status()


@router.post("/paper/worker/start")
def start_paper_worker(_: None = Depends(require_enabled)):
    return _paper_worker().start()


@router.post("/paper/worker/stop")
def stop_paper_worker(_: None = Depends(require_enabled)):
    return _paper_worker().stop()


@router.get("/backtest/spot")
def spot_backtest(
    symbol: str = Query(..., pattern="^(BTCUSDT|ETHUSDT|SOLUSDT)$"),
    start: date = Query(...),
    end: date = Query(...),
    _: None = Depends(require_enabled),
):
    """Run the fixed Spot playbook on public Binance candles; never submits orders."""
    if not backtest_enabled():
        raise HTTPException(status_code=403, detail="crypto_backtest_prerequisites_incomplete")
    if end <= start or end - start > timedelta(days=730):
        raise HTTPException(status_code=422, detail="invalid_backtest_date_range")
    start_dt = datetime.combine(start, datetime.min.time(), tzinfo=UTC)
    end_dt = datetime.combine(end, datetime.min.time(), tzinfo=UTC)
    start_ms = int(start_dt.timestamp() * 1000)
    end_ms = int(end_dt.timestamp() * 1000) - 1
    try:
        bars, data_hash = binance_historical_candles(symbol, start_ms, end_ms)
        rule_values = binance_symbol_rules(symbol)
        rules = SymbolRules(**rule_values)
        report = run_spot_backtest(bars, symbol=symbol, data_hash=data_hash, rules=rules)
        family_id = f"crypto_spot_{symbol.lower()}_{PLAYBOOK_ID}"
        candidate = Candidate(PLAYBOOK_ID, {
            "signal": "last_close_above_20_close_mean_and_positive_return_from_first_close",
            "timeframe": "1h", "fee_bps_per_side": "10", "slippage_bps_per_side": "5",
            "min_qty": str(rules.min_qty), "step_size": str(rules.step_size),
            "min_notional": str(rules.min_notional), "lot_rules_basis": "current_exchange_rules",
            "stop": "5_percent_close_confirmed", "expiry": "24_closed_bars",
            "entry": "next_bar_open", "exit": "next_bar_open_after_close_confirmed_stop_expiry_or_flat",
        })
        state = crypto_ledger.family_state(family_id)
        if not state["preregistered"]:
            crypto_ledger.register_family(
                family_id,
                "Fixed Spot momentum v1; 10 bps fee + 5 bps slippage per side; "
                "close-confirmed 5% stop and 24-bar expiry.",
            )
        state = crypto_ledger.family_state(family_id)
        if not state["frozen"]:
            crypto_ledger.freeze_family(family_id, [candidate.candidate_hash])
        elif candidate.candidate_hash not in state["arms"]:
            raise HTTPException(status_code=409, detail="crypto_playbook_changed_after_preregistration")

        n = len(bars)
        split_points = (int(n * 0.6), int(n * 0.8), n)
        starts = (0, split_points[0], split_points[1])
        roles = ("design", "validation", "holdout")
        trial_ids = {}
        for role, offset, stop in zip(roles, starts, split_points):
            window_bars = bars[max(0, offset - 19):stop]
            index = pd.to_datetime([bar["open_ms"] for bar in window_bars], unit="ms", utc=True)
            frame = pd.DataFrame({key: [bar[key] for bar in window_bars]
                                  for key in ("open", "high", "low", "close", "volume")}, index=index)
            frame.index.name = "timestamp"
            window_result = report["windows"][role]
            outcome = TrialOutcome(
                metrics={"strategy": window_result["strategy"], "buy_and_hold": window_result["buy_and_hold"],
                         "data_hash": data_hash, "research_only": True},
                trade_returns=window_result["strategy"]["trade_net_returns"],
                trade_closed_at=[datetime.fromtimestamp(trade["closed_at_ms"] / 1000, UTC).replace(tzinfo=None)
                                 for trade in window_result["strategy"]["trade_times"]],
            )
            record = evaluate_candidate(
                candidate=candidate, family_id=family_id,
                window=TrialWindow(
                    role,
                    start=datetime.fromtimestamp(bars[offset]["open_ms"] / 1000, UTC).replace(tzinfo=None),
                    end=datetime.fromtimestamp(bars[stop - 1]["available_ms"] / 1000, UTC).replace(tzinfo=None),
                ),
                data={symbol: {"1h": frame}}, run=lambda _: outcome, ledger=crypto_ledger, origin="evaluator",
            )
            trial_ids[role] = record.trial_id
        report["trial_ids"] = trial_ids
        report["execution_enabled"] = False
        return report
    except ProviderError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except HoldoutViolationError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
