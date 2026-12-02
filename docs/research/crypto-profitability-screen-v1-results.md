# Crypto profitability screen v1 results

Status: completed on Railway; both preregistered candidates failed the frozen validation gate. The reserved future holdout remains locked and unevaluated.

## Run

- Railway service: `crypto-profitability-screen`
- Deployment: `fc2ee78e-5ee4-4d58-a77a-fb69a33603f2` (`SUCCESS`)
- Trial family: `crypto_spot_long_cash_screen_v1`
- Trial rows imported to the isolated ledger: 8
- Data: public Binance Spot daily candles for BTCUSDT, ETHUSDT and SOLUSDT; candles through 2024-12-31 only.
- Costs: 30 bps and 80 bps round trip. These are fixed scenarios, not a claim about the account's actual fee tier.

## Validation (2023-01-01 through 2024-12-31)

| Candidate | Net return, 30 bps | Net return, 80 bps | Mean annualized Sharpe (30/80 bps) | Closed trades | Worst symbol close drawdown (30/80 bps) | Decision |
|---|---:|---:|---:|---:|---:|---|
| SMA200 long/cash | -0.29% | -0.90% | -0.05 / -0.07 | 4 | 21.44% / 21.62% | Fail: negative return, insufficient trades, drawdown over cap |
| 365-observation momentum long/cash | +47.19% | +44.77% | 0.69 / 0.66 | 9 | 21.94% / 22.13% | Fail: insufficient trades and drawdown over cap |

The momentum result is a useful lead for a new, separately preregistered study, but it is not evidence of a robust rentable agent: validation had only nine completed trades over three assets, and its worst-symbol drawdown exceeded the 20% ceiling. Its BTC validation return was negative at both cost levels. The apparently strong aggregate is concentrated in ETH and SOL.

The screen's design period is exploratory and does not override validation. Neither strategy is promoted to paper or execution. No parameter tuning was performed after seeing validation.

## Limitations and next research step

- Binance's current symbol filters are a proxy for historical filters.
- Estimated fee and slippage scenarios are not verified against the user's venue or order sizes.
- Daily candles do not model order-book depth, intraday execution, market impact, or funding (the rules are Spot and unlevered).
- Missing daily bars were excluded rather than synthesized; the ledger records the gaps and source hashes.
- The v1 family is closed to promotion. Any next candidate needs a new hypothesis/family and a new untouched validation window; do not tweak this rule and reuse the same validation.
- Holdout period remains `2026-12-01` through `2028-11-30`; it has not been evaluated.

## Artifacts

- Protocol: `docs/research/crypto-profitability-protocol-v1.md`
- Imported report: `docs/research/crypto_profitability_screen_v1.json`
- Railway log rows: `docs/research/crypto_screen_railway_logs.jsonl`
- Trial ledger: `docs/research/ledger/crypto-profitability-v1/`
