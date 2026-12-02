"""Read-only compatibility report for the pinned cTrader SDK descriptors.

This intentionally does not regenerate protobufs or mutate site-packages. It
is safe to run in CI and before enabling a newer Spotware protocol feature.
"""

from __future__ import annotations

import json
from importlib.metadata import version

from ctrader_open_api.messages import OpenApiMessages_pb2, OpenApiModelMessages_pb2


def _fields(message_cls: type) -> list[str]:
    return sorted(field.name for field in message_cls.DESCRIPTOR.fields)


def main() -> int:
    payload = {
        "sdk_version": version("ctrader-open-api"),
        "messages": {
            "ProtoOANewOrderReq": _fields(OpenApiMessages_pb2.ProtoOANewOrderReq),
            "ProtoOATrader": _fields(OpenApiModelMessages_pb2.ProtoOATrader),
            "ProtoOASymbol": _fields(OpenApiModelMessages_pb2.ProtoOASymbol),
            "ProtoOALightSymbol": _fields(OpenApiModelMessages_pb2.ProtoOALightSymbol),
        },
        "advanced_features": {
            "advancedTakeProfit": "advancedTakeProfit" in _fields(OpenApiMessages_pb2.ProtoOANewOrderReq),
            "breakEvenProtection": "breakEvenProtection" in _fields(OpenApiMessages_pb2.ProtoOANewOrderReq),
            "accountType": "accountType" in _fields(OpenApiModelMessages_pb2.ProtoOATrader),
            "baseAssetId": "baseAssetId" in _fields(OpenApiModelMessages_pb2.ProtoOALightSymbol),
            "quoteAssetId": "quoteAssetId" in _fields(OpenApiModelMessages_pb2.ProtoOALightSymbol),
        },
    }
    print(json.dumps(payload, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
