from types import SimpleNamespace
import pytest
from ctrader_open_api.messages.OpenApiModelMessages_pb2 import ProtoOAPosition, ProtoOATradeData, ProtoOATradeSide, ProtoOATrendbar

import backend.ctrader_client as ctd
from backend.adapters.ctrader import CTraderBrokerAdapter


def test_absolute_prices_are_not_decoded_with_money_digits():
    ctd.symbol_money_digits_map[7] = 2
    assert ctd._decode_px(7, 15731.0) == 15731.0


@pytest.mark.parametrize(
    ("raw", "expected"),
    [(108765, 1.08765), (15731000, 157.31), (235678900, 2356.789), (3912345000, 39123.45)],
)
def test_spot_quotes_use_fixed_one_e5_scale(raw, expected):
    assert ctd._decode_spot_price(raw) == pytest.approx(expected)


def test_trendbar_uses_fixed_low_and_delta_scale():
    bar = ProtoOATrendbar(
        utcTimestampInMinutes=1_000,
        low=10_000_000,
        deltaOpen=100_000,
        deltaHigh=300_000,
        deltaClose=200_000,
        volume=12,
    )
    decoded = ctd._decode_trendbar(bar)
    assert decoded["low"] == 100.0
    assert decoded["open"] == 101.0
    assert decoded["high"] == 103.0
    assert decoded["close"] == 102.0


def test_position_absolute_price_and_money_digits_are_separate():
    ctd.symbol_map[7] = "USDJPY"
    ctd.symbol_digits_map[7] = 3
    ctd.symbol_lot_size_map[7] = 100_000.0
    position = ProtoOAPosition(
        positionId=1,
        tradeData=ProtoOATradeData(symbolId=7, volume=100, tradeSide=ProtoOATradeSide.Value("BUY")),
        price=15731.0,
        stopLoss=15700.0,
        moneyDigits=2,
        usedMargin=12345,
    )
    rows = ctd._parse_reconcile_positions(SimpleNamespace(position=[position]))
    assert rows[0]["entry_price"] == 15731.0
    assert rows[0]["stop_loss"] == 15700.0
    assert rows[0]["used_margin"] == 123.45


def test_historical_rows_expose_has_more_without_losing_list_compatibility():
    rows = ctd.HistoricalRows([SimpleNamespace(id=1)], complete=False, has_more=True, pages=2)
    assert list(rows)[0].id == 1
    assert rows.complete is False
    assert rows.has_more is True
    assert rows.pages == 2


def test_protocol_heartbeat_interval_is_within_spotware_recommendation():
    assert 0 < ctd._TradeAgentTcpProtocol._HEARTBEAT_INTERVAL_SECONDS <= 10


def test_protocol_sends_heartbeat_when_idle(monkeypatch):
    protocol = object.__new__(ctd._TradeAgentTcpProtocol)
    protocol._send_queue = []
    protocol._last_send_monotonic = None
    calls = []
    protocol.heartbeat = lambda: calls.append(True)
    protocol._sendStrings()
    assert calls == [True]


def test_historical_page_collector_follows_cursor_and_deduplicates():
    calls = []

    def fetch(start, end):
        calls.append((start, end))
        if len(calls) == 1:
            return SimpleNamespace(
                deal=[SimpleNamespace(dealId=1, executionTimestamp=1500), SimpleNamespace(dealId=2, executionTimestamp=1600)],
                hasMore=True,
            )
        return SimpleNamespace(
            deal=[SimpleNamespace(dealId=1, executionTimestamp=1500), SimpleNamespace(dealId=3, executionTimestamp=1200)],
            hasMore=False,
        )

    rows = ctd._collect_historical_pages(
        fetch_page=fetch,
        rows_attr="deal",
        start_ms=1000,
        end_ms=2000,
        timestamp_fields=("executionTimestamp",),
        key_fields=("dealId",),
        label="test history",
    )
    assert [row.dealId for row in rows] == [1, 2, 3]
    assert rows.complete is True
    assert rows.pages == 2
    assert calls[1][1] < calls[0][1]


def test_read_retries_rate_limit_with_bounded_backoff(monkeypatch):
    attempts = []
    monkeypatch.setattr(ctd, "client", SimpleNamespace(send=lambda request, **kwargs: request))

    def fake_wait(_request, timeout):
        attempts.append(timeout)
        if len(attempts) == 1:
            raise RuntimeError("429 REQUEST_FREQUENCY_EXCEEDED")
        return object()

    monkeypatch.setattr(ctd, "wait_for_deferred", fake_wait)
    monkeypatch.setattr(ctd.Protobuf, "extract", lambda _raw: SimpleNamespace(ok=True))
    monkeypatch.setattr(ctd.time, "sleep", lambda _seconds: None)
    event = ctd._send_read_event(object(), "test read")
    assert event.ok is True
    assert len(attempts) == 2


def test_netted_opposite_dispatch_is_blocked_until_explicit_policy(monkeypatch):
    monkeypatch.setattr(ctd, "is_connected", lambda: True)
    monkeypatch.setattr(ctd, "is_authorized", lambda: True)
    monkeypatch.setattr(ctd, "is_account_confirmed", lambda: True)
    monkeypatch.setattr(ctd, "is_symbol_metadata_ready", lambda: True)
    monkeypatch.setattr(ctd, "get_auth_error", lambda: None)
    monkeypatch.setattr(ctd, "get_account_verification_error", lambda: None)
    monkeypatch.setattr(ctd, "get_active_host_type", lambda: "demo")
    monkeypatch.setattr(ctd, "symbol_name_to_id", {"EURUSD": 7})
    monkeypatch.setattr(ctd, "symbol_lot_size_map", {7: 100_000.0})
    monkeypatch.setattr(ctd, "symbol_min_volume_map", {7: 100})
    monkeypatch.setattr(ctd, "symbol_step_volume_map", {7: 100})
    monkeypatch.setattr(ctd, "symbol_max_volume_map", {7: 1_000_000})
    monkeypatch.setattr(ctd, "ACCOUNT_ID", 42)
    monkeypatch.setattr(ctd, "ACCOUNT_TYPE", "NETTED")
    monkeypatch.setattr(ctd, "get_open_positions", lambda: [{"symbol_name": "EURUSD", "direction": "sell"}])

    def fake_place_order(**_kwargs):
        return object()

    fake_place_order.__module__ = ctd.__name__
    monkeypatch.setattr(ctd, "place_order", fake_place_order)
    with pytest.raises(RuntimeError, match="NETTED"):
        CTraderBrokerAdapter().place_market_order(symbol="EURUSD", direction="long", quantity_lots=0.01)


@pytest.mark.parametrize("account_type", ["", "SPREAD_BETTING"])
def test_unknown_account_type_blocks_production_dispatch(monkeypatch, account_type):
    monkeypatch.setattr(ctd, "is_connected", lambda: True)
    monkeypatch.setattr(ctd, "is_authorized", lambda: True)
    monkeypatch.setattr(ctd, "is_account_confirmed", lambda: True)
    monkeypatch.setattr(ctd, "is_symbol_metadata_ready", lambda: True)
    monkeypatch.setattr(ctd, "get_auth_error", lambda: None)
    monkeypatch.setattr(ctd, "get_account_verification_error", lambda: None)
    monkeypatch.setattr(ctd, "get_active_host_type", lambda: "demo")
    monkeypatch.setattr(ctd, "symbol_name_to_id", {"EURUSD": 7})
    monkeypatch.setattr(ctd, "symbol_lot_size_map", {7: 100_000.0})
    monkeypatch.setattr(ctd, "symbol_min_volume_map", {7: 100})
    monkeypatch.setattr(ctd, "symbol_step_volume_map", {7: 100})
    monkeypatch.setattr(ctd, "symbol_max_volume_map", {7: 1_000_000})
    monkeypatch.setattr(ctd, "ACCOUNT_ID", 42)
    monkeypatch.setattr(ctd, "ACCOUNT_TYPE", account_type)
    fake_place_order = lambda **_kwargs: object()
    fake_place_order.__module__ = ctd.__name__
    monkeypatch.setattr(ctd, "place_order", fake_place_order)
    with pytest.raises(RuntimeError, match="accountType"):
        CTraderBrokerAdapter().place_market_order(symbol="EURUSD", direction="long", quantity_lots=0.01)


def test_hedged_dispatch_uses_margin_gate_after_volume_normalization(monkeypatch):
    captured = {}
    for name, value in {
        "is_connected": lambda: True,
        "is_authorized": lambda: True,
        "is_account_confirmed": lambda: True,
        "is_symbol_metadata_ready": lambda: True,
        "get_auth_error": lambda: None,
        "get_account_verification_error": lambda: None,
        "get_active_host_type": lambda: "demo",
    }.items():
        monkeypatch.setattr(ctd, name, value)
    monkeypatch.setattr(ctd, "symbol_name_to_id", {"EURUSD": 7})
    monkeypatch.setattr(ctd, "symbol_lot_size_map", {7: 100_000.0})
    monkeypatch.setattr(ctd, "symbol_min_volume_map", {7: 100})
    monkeypatch.setattr(ctd, "symbol_step_volume_map", {7: 100})
    monkeypatch.setattr(ctd, "symbol_max_volume_map", {7: 1_000_000})
    monkeypatch.setattr(ctd, "ACCOUNT_ID", 42)
    monkeypatch.setattr(ctd, "ACCOUNT_TYPE", "HEDGED")
    monkeypatch.setattr(ctd, "get_expected_margin", lambda symbol, volume_lots: {"buy_margin": 100, "sell_margin": 100})
    monkeypatch.setattr(ctd, "get_free_margin", lambda: 200)
    monkeypatch.setattr(ctd, "wait_for_deferred", lambda *_args, **_kwargs: {"status": "executed", "position_id": 9})
    fake_place_order = lambda **kwargs: captured.update(kwargs) or object()
    fake_place_order.__module__ = ctd.__name__
    monkeypatch.setattr(ctd, "place_order", fake_place_order)

    result = CTraderBrokerAdapter().place_market_order(symbol="EURUSD", direction="long", quantity_lots=0.010005)
    assert captured["volume"] == 100100
    assert result["expected_margin"]["free_margin"] == 200


def test_incomplete_history_is_rejected_before_pnl_mapping(monkeypatch):
    monkeypatch.setattr(
        ctd,
        "get_account_orders",
        lambda **_kwargs: ctd.HistoricalRows([], complete=False, has_more=True, pages=1),
    )
    monkeypatch.setattr(
        ctd,
        "get_account_deals",
        lambda **_kwargs: ctd.HistoricalRows([], complete=True, has_more=False, pages=1),
    )
    with pytest.raises(RuntimeError, match="orders history is incomplete"):
        CTraderBrokerAdapter().get_account_trade_history(
            from_time=__import__("datetime").datetime(2026, 1, 1),
            to_time=__import__("datetime").datetime(2026, 1, 2),
        )
