from types import SimpleNamespace

from backend.services.ctrader_recovery import matching_position


def test_partial_fill_recovery_requires_exact_label_and_scope_matched_by_caller():
    intent = SimpleNamespace(
        details={"client_msg_id": "tradeagent-intent-1-test"},
        symbol="EURUSD", direction="long", quantity=0.2,
    )
    partial = {"symbol": "EURUSD", "direction": "buy", "position_id": 12,
               "volume_lots": 0.1, "entry_price": 1.23,
               "client_order_label": "tradeagent-intent-1-test"}
    assert matching_position(intent, [partial]) == partial
    assert matching_position(intent, [{**partial, "client_order_label": "other"}]) is None
    assert matching_position(intent, [{**partial, "direction": "sell"}]) is None
    assert matching_position(intent, [{**partial, "volume_lots": 0.3}]) is None
    assert matching_position(intent, [partial, {**partial, "position_id": 13}]) is None
