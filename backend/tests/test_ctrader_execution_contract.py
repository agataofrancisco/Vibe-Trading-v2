"""Contract tests using the pinned OpenApiPy protobuf, without network or orders."""

from ctrader_open_api.messages.OpenApiMessages_pb2 import ProtoOAExecutionEvent, ProtoOANewOrderReq
from ctrader_open_api.messages.OpenApiModelMessages_pb2 import ProtoOAExecutionType

from backend.ctrader_client import build_order_request, decode_market_execution
from backend.services import execution_engine


def test_market_request_persists_correlation_in_broker_fields():
    req = build_order_request(
        account_id=123, symbol_id=7, order_type="MARKET", side="BUY",
        volume=250, client_msg_id="tradeagent-intent-1-contract",
    )
    decoded = ProtoOANewOrderReq.FromString(req.SerializeToString())
    assert decoded.clientOrderId == decoded.label == "tradeagent-intent-1-contract"
    assert decoded.ctidTraderAccountId == 123
    assert decoded.volume == 250


def test_real_protobuf_ack_is_not_a_fill():
    event = ProtoOAExecutionEvent(
        ctidTraderAccountId=123, executionType=ProtoOAExecutionType.Value("ORDER_ACCEPTED")
    )
    assert decode_market_execution(event, account_id=123)["status"] == "acknowledged"
    assert decode_market_execution(event, account_id=456)["status"] == "ambiguous"


def test_fill_without_position_and_deal_is_ambiguous():
    event = ProtoOAExecutionEvent(
        ctidTraderAccountId=123, executionType=ProtoOAExecutionType.Value("ORDER_FILLED")
    )
    assert decode_market_execution(event, account_id=123)["status"] == "ambiguous"


def test_similar_position_is_not_automatically_adopted(monkeypatch):
    row = {"position_id": 42, "symbol": "EURUSD", "direction": "buy", "volume_lots": 0.1}
    monkeypatch.setattr(execution_engine, "list_positions", lambda: [row])
    match, result = execution_engine._reconcile_order_ack_timeout(
        baseline_available=True, baseline_ids=set(), symbol="EURUSD",
        direction="long", quantity_lots=0.1, client_msg_id="intent-123",
    )
    assert match is None
    assert result["status"] == "unproven_order_identity"
    assert result["automatic_adoption"] is False


def test_market_relative_protection_uses_protocol_distance():
    for side, sl, tp in (("BUY", 1.23400, 1.23600), ("SELL", 1.23600, 1.23400)):
        req = build_order_request(
            account_id=123, symbol_id=7, order_type="MARKET", side=side,
            volume=250, client_msg_id="intent-protection", reference_price=1.23500,
            stop_loss=sl, take_profit=tp,
        )
        decoded = ProtoOANewOrderReq.FromString(req.SerializeToString())
        assert decoded.relativeStopLoss == 100
        assert decoded.relativeTakeProfit == 100
        assert not decoded.HasField("stopLoss")
        assert not decoded.HasField("takeProfit")


def test_market_protection_rejects_wrong_side():
    import pytest

    with pytest.raises(ValueError):
        build_order_request(
            account_id=123, symbol_id=7, order_type="MARKET", side="BUY",
            volume=250, reference_price=1.235, stop_loss=1.236,
        )
