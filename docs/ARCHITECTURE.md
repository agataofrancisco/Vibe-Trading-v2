# Architecture

The canonical technical architecture is maintained at [../ARCHITECTURE.md](../ARCHITECTURE.md).

The opt-in multi-agent trading mode is documented there in the **Opt-In Multi-Agent Trading Mode** section, including activation, pipeline, safety boundaries, API/UI surface, replay evidence, and rollback.

This file is a stable pointer for links that use `docs/ARCHITECTURE.md`; it intentionally does not duplicate the canonical document.


### cTrader execution recovery

The broker entry path persists scope, correlation ID and dispatch intent before transport, and uses a same-ledger single writer gate to prevent competing worker mutations. Lifecycle observations are append-only in SQLite and exposed through the status response. Reconciliation is performed before strategy inference and unresolved exposure remains fail-closed. See [the recovery runbook](operations/ctrader-execution-recovery.md) for operational constraints and outstanding verification.
