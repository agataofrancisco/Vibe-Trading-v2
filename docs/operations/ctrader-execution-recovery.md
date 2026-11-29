# cTrader execution recovery

This change is a partial hardening of the OpenSpec change. It does not certify Live readiness.

## Unknown outcomes

An accepted broker acknowledgement is not a fill. A market execution requires an account-scoped execution event with a position and deal identity. The transport correlation ID is also transmitted in the broker clientOrderId and label. A timeout, partial execution, malformed response or uncertain submission blocks automatic resubmission. A matching symbol, direction and quantity alone never authorizes adoption; the broker position must carry the exact order label. An empty position snapshot is not proof of rejection or cancellation.

## Operator recovery

1. Keep Live disarmed and new entries blocked; do not delete the durable intent.
2. Confirm the original account and environment in cTrader. Inspect pending orders, position inventory and order/deal history using the persisted clientOrderId.
3. Verify exact position identity, actual remaining quantity and broker-side SL/TP. Do not amend or close a position based on symbol similarity.
4. If the outcome cannot be proven, retain the reservation and escalate. Never retry the order merely because the position list is empty.
5. Run the backend regression suite and the protobuf contract tests on Demo credentials only.

## Remaining work

The initial market request now includes relative protection when an execution reference price is provided; the adapter still verifies actual absolute levels after the fill. A durable SQLite reservation serializes unresolved entry submissions in the same account scope; it is not a complete lease/fencing implementation. Recovery refuses a changed or missing account binding. The isolated order lifecycle module is not yet an integrated durable projection. Complete lease/fencing across workers, partial-fill/event deduplication, account-scoped recovery from broker history, restart/reconnect verification and authorized Demo smoke remain required. No Live activation or real orders were performed.

## Durable lifecycle and fencing

The new projection stores append-only observations in `ctrader_lifecycle_events` in the same transaction as legacy intent updates. Broker execution observations are deduplicated by account, environment, execution type and deal/order identity; rejected or late transitions do not overwrite the current state. The runtime's same-ledger writer gate uses a SQLite transaction released on process exit, with a separately committed monotonic fencing token. It deliberately does not allow expiry-based takeover because cTrader does not enforce a client fencing token. All execution workers must use the same local filesystem and database path, including the .ctrader-gate and .ctrader-fence sidecars; separate hosts/independent database volumes are unsupported.

Periodic recovery now runs before AI ranking and the status API exposes the durable lifecycle projection and unresolved intents. An exact persisted label permits recovery of a partial position but the unresolved reservation remains until a complete order is proven. Only explicit terminal broker order history with zero executed volume clears an otherwise empty inventory. Partial cancellation, closed-history linkage and Demo acceptance still need explicit integration verification.
