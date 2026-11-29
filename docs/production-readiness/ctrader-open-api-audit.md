# cTrader Open API audit

Audit date: 2026-11-29

Scope: the production `backend/ctrader_client.py` transport, the
`backend/adapters/ctrader.py` broker boundary, OAuth, execution, protection and
reconciliation paths. No broker order was submitted by this audit.

## Authoritative protocol references

- [Open API overview](https://help.ctrader.com/open-api/): Demo is the supported
  development environment; the documented limits are 50 non-historical and 5
  historical requests per second per connection.
- [Account authentication](https://help.ctrader.com/open-api/account-authentication/):
  application authentication precedes account discovery and account
  authentication; access tokens expire and refresh tokens rotate them.
- [Connection](https://help.ctrader.com/open-api/connection/): one connection per
  environment, a send queue, reconnect handling and heartbeat events are part
  of the connection contract.
- [Error handling](https://help.ctrader.com/open-api/error-handling/): generic
  `ProtoErrorRes` and order-specific `ProtoOAOrderErrorEvent` must be handled.
- [Messages](https://help.ctrader.com/open-api/messages/): execution events,
  reconciliation snapshots and expected-margin messages are the broker truth.

## Control mapping

| Protocol obligation | Implementation | Verification | Result |
|---|---|---|---|
| App auth, account discovery, account auth | `ctrader_client.py` staged callbacks and verified account directory | `test_demo_account_safety.py`, `test_ctrader_account_switching.py` | PASS |
| Demo/Live host and account agreement | account directory validation, active-host checks, fail-closed execution readiness | `test_demo_account_safety.py`, `test_ctrader_account_neutral_execution.py` | PASS |
| Account identity stable from inference to dispatch | proposal `ctrader_binding` plus `ctrader_dispatch_binding_error` at the execution boundary | adversarial T013 and agent/execution integration tests | PASS |
| Token exchange, state validation and refresh-token rotation | `services/ctrader_oauth.py`, secrets stored outside source | `test_ctrader_oauth.py` | PASS |
| Heartbeat and outbound throttling | official Python SDK `TcpProtocol`: queued sends, five messages/second by default, idle/response heartbeat | installed SDK source inspection; connection/reconnect tests | PASS (dependency control) |
| Disconnect/reconnect and stale callback isolation | client replacement on host change, current-client identity checks, metadata invalidation | disconnect, account-switching and delayed-metadata resilience tests | PASS |
| Error/ACK ambiguity | execution and order-error events decoded; post-submit timeout becomes non-retryable until broker reconciliation | `test_resilience_order_ack_timeout.py` | PASS |
| Broker truth after restart or ambiguity | `ProtoOAReconcileReq`, canonical broker position IDs and durable reconciliation | reconciler, restart and reconciliation-health tests | PASS |
| SL/TP protection and safe reduction | broker target verification; unprotected positions use a verified fail-safe close; exits remain available while entries are blocked | demo safety, protection health, protected-disconnect tests | PASS |
| Contract/quote readiness | symbol metadata is session-scoped, fallback contracts are never execution-ready, monetary snapshot is verified | broker-adapter and delayed-metadata tests | PASS |

## Residual operational constraints

The installed official SDK throttles every connection to five queued messages
per second. This is deliberately conservative for ordinary traffic and matches
the historical-request ceiling, but application code must not create a second
connection to increase throughput. The SDK owns heartbeat scheduling; upgrades
of `ctrader-open-api` therefore require this source-level audit and the focused
connection suite to be repeated.

Live entry remains disarmed. Demo field validation that actually submits an
order is a separate, explicit operator-authorized gate; unit and integration
tests use transport doubles and do not claim broker-side fill quality.

## O1–O9 entry-gate trace

These are labels for the existing controls, not a second approval framework.
Every automated, manual or generated-strategy entry converges on
`execute_paper_signal`; only management of an existing position is allowed to
bypass new-entry rejection.

| Gate | Existing authoritative control | Fail-closed evidence |
|---|---|---|
| O1 data | causal snapshot, closed-bar validation and market-data readiness | causal snapshot and feature-causality suites |
| O2 market/symbol | watchlist enablement, trading enablement, verified symbol contract and current quote | broker adapter, delayed metadata, Demo workflow |
| O3 strategy | registered/versioned playbook and enabled strategy/agent | playbook dispatch and agent base suites |
| O4 setup | durable setup lifecycle, expiry, invalidation and explicit versioned re-entry | setup lifecycle suite |
| O5 execution viability | Bid/Ask, minimum/step volume, margin and net-RR broker reality | broker reality and quantity suites |
| O6 portfolio/risk | global risk gate plus atomic account/symbol/environment reservation | risk gate, reservation and global replay suites |
| O7 account/environment | verified account/host plus inference-to-dispatch binding | account safety/switching and T013 |
| O8 broker/protection | pre-submit inventory, ACK ambiguity, reconciliation and verified SL/TP/fail-safe close | ACK timeout, reconciliation and protection suites |
| O9 authorization/reservation | cTrader autotrade/trading-enabled controls, Live arming guard, durable intent/reservation | Demo workflow, Live guard and account-neutral execution suites |

Manual API and generated-strategy requests do not call the broker directly:
they produce the same `StrategyAnalysis`/watchlist contract and enter the same
execution boundary. A missing agent binding does not grant readiness; it still
must pass O1–O9, while an agent binding adds the stricter T013 identity check.

## Executed regression set

The focused suite covers the adapter, account switching, account-neutral
execution, Demo safety, ACK timeout, flat and protected reconnect, delayed
metadata, protection health, Demo workflow, OAuth, reconciliation health and
T013. It completed without failures on 2026-11-29. Evidence IDs are recorded by
the Forex hardening evidence registry, not embedded here, so stale worktree
snapshots cannot be mistaken for current proof.
