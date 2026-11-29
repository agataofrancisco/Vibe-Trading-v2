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

## Durable lifecycle and fencing

The new projection stores append-only observations in `ctrader_lifecycle_events` in the same transaction as legacy intent updates. Broker execution observations are deduplicated by account, environment, execution type and deal/order identity; rejected or late transitions do not overwrite the current state. The runtime's same-ledger writer gate uses a SQLite transaction released on process exit, with a separately committed monotonic fencing token. It deliberately does not allow expiry-based takeover because cTrader does not enforce a client fencing token. All execution workers must use the same local filesystem and database path, including the .ctrader-gate and .ctrader-fence sidecars; separate hosts/independent database volumes are unsupported.

Periodic recovery now runs before AI ranking and the status API exposes the durable lifecycle projection and unresolved intents. An exact persisted label permits recovery of a partial position but the unresolved reservation remains until a complete order is proven. Only explicit terminal broker order history with zero executed volume clears an otherwise empty inventory. Partial cancellation, closed-history linkage and Demo acceptance still need explicit integration verification.

## Acceptance and remaining verification

The code now also checks fill scope, symbol, direction and actual volume; verifies broker protection and refuses unverified protective close results. Recovery links a closed position only when exact order and complete closing deal evidence are available. A terminal partial fill may become managed only after the broker proves the executed quantity and cancellation/expiry/fill of the remainder. Incomplete or unavailable history remains blocked. The same-host fence is not a distributed consensus mechanism; do not run separate storage volumes for the same cTrader account.

Run `python scripts/record_ctrader_hardening_evidence.py` in a clean checkout with the pinned broker and development dependencies. This executes the mocked test battery and registers evidence using the existing registry. It does not send orders. The real Demo smoke (4.3) must be performed separately by an authorized operator with the market open, verified Demo account, the minimum permitted lot, SL/TP, and an empty account inventory. Confirm the full lifecycle through the status API and broker order/deal history, including a restart with protection intact. Stop immediately if the broker account changes or any result is ambiguous. Do not use Live credentials, and do not mark tasks complete based on static review.

A legacy local position row is keyed by broker position ID without an account column. Closed-history recovery refuses to attach an existing row unless it is linked to the same durable scoped intent; legacy collisions require operator resolution. Full migration of legacy tracker/deal identities to composite account/environment keys is not certified by this change.
