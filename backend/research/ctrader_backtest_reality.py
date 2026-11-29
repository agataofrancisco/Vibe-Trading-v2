"""Read-only cTrader contract snapshot for executable replay sizing."""

from __future__ import annotations

from typing import Any

from ctrader_open_api.messages.OpenApiMessages_pb2 import ProtoOATraderReq

import backend.ctrader_client as ctd
from backend.services.broker_reality import InstrumentReality, reality_from_broker_contract


def load_broker_realities(adapter: Any, symbols: list[str]) -> dict[str, InstrumentReality]:
    if not ctd.is_account_confirmed():
        raise RuntimeError("cTrader account is not verified for broker-reality replay")
    snapshot = adapter.get_account_snapshot(force=True)
    if not snapshot.verified or not snapshot.currency or snapshot.account_id != ctd.ACCOUNT_ID:
        raise RuntimeError("Verified account currency and identity are required")

    raw = ctd.wait_for_deferred(
        ctd.client.send(
            ProtoOATraderReq(ctidTraderAccountId=ctd.ACCOUNT_ID),
            responseTimeoutInSeconds=10,
        ),
        timeout=12,
    )
    event = ctd.Protobuf.extract(raw)
    trader = getattr(event, "trader", None)
    if trader is None or int(getattr(trader, "ctidTraderAccountId", 0)) != ctd.ACCOUNT_ID:
        raise RuntimeError("cTrader trader snapshot did not match the selected account")
    leverage_cents = int(getattr(trader, "leverageInCents", 0) or 0)
    if leverage_cents <= 0:
        raise RuntimeError("Broker account leverage is unavailable")
    leverage = leverage_cents / 100.0

    realities: dict[str, InstrumentReality] = {}
    for symbol in symbols:
        limits = adapter.get_symbol_limits(symbol)
        if limits.source != "broker" or not limits.hard_min or not limits.hard_step:
            raise RuntimeError(f"Verified broker volume limits are unavailable for {symbol}")
        instrument = adapter.get_instrument_spec(symbol, snapshot.currency)
        reality = reality_from_broker_contract(
            limits=limits,
            instrument=instrument,
            leverage=leverage,
            version=f"ctrader:{snapshot.account_id}:{snapshot.as_of}",
        )
        reality.validate()
        realities[symbol] = reality
    return realities
