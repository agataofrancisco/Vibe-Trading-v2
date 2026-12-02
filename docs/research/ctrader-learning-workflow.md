# cTrader learning workflow

This is the traceability record for learning from Spotware samples without
promoting sample code or bypassing Vibe-Trading execution controls.

| Exercise | Spotware reference | Vibe-Trading counterpart | Required comparison | Verification |
|---|---|---|---|---|
| Closed-bar event | `ctrader-algo-samples`, commit `0bcec493`, `Robots/BarEvents` | `backend/strategies`, market-data clock gates | closed-bar timing, no look-ahead, session boundaries | market-data causal tests |
| RSI signal | `ctrader-python-algo-samples`, commit `929ba68d`, RSI samples | deterministic strategy registry | period, warm-up, bar-close trigger, neutral output | strategy unit/replay tests |
| Breakout | same Python commit, breakout robot | `BreakoutStrategy` | trigger, entry timing, sizing, stops, costs, position rule | backtest and holdout; never profit-only promotion |
| Partial close | C# sample commit `0bcec493`, position events | durable lifecycle/recovery | event ordering, fill identity, ledger/reconcile behavior | broker recovery tests |
| Break-even | C# sample commit `0bcec493`, protection examples | `sync_position_targets` | broker capability, price units, amend/read-back, kill switch | protection contract tests |

The official examples are instructional references. Any future CLI/MCP
experiment must call the existing adapter and therefore inherit account
identity, authorization, expected-margin, ledger, reconciliation and kill
switch gates. The descriptor report is read-only:

```text
python scripts/check_ctrader_descriptor_compatibility.py
```

It reports the pinned `ctrader-open-api==0.9.2` fields and does not activate
features absent from that descriptor.

The repeatable CLI path is `scripts/fetch_ctrader_history.py` for read-only
Demo history and `scripts/probe_forex_contracts.py` for contract/quote
inspection; strategy evaluation remains in the existing backtest commands.
MCP inspection is supervised-only: it may inspect these reports, but any
future mutation must call `CTraderBrokerAdapter`, never the SDK directly.
