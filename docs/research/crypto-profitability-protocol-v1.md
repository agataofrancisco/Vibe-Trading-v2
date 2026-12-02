# Crypto profitability screen protocol v1

Status: preregistered screening protocol; no holdout result has been read.

## Question

Do simple, fixed daily long/cash rules improve net Spot returns on the agent's initial BTC/ETH/SOL universe after realistic trading friction, without unacceptable drawdown?

## Frozen candidates

The family `crypto_spot_long_cash_screen_v1` contains exactly two arms:

1. **SMA200 long/cash:** after a completed UTC daily close, enter when close is above the 200-observation SMA; exit when close is at or below it.
2. **365-observation time-series momentum long/cash:** enter when close is above the close 365 completed daily observations earlier; exit otherwise.

Both use 95% maximum exposure, no leverage, and the 20% portfolio drawdown lock. Signals fill at the next observed daily open. A missing/partial daily candle is excluded and recorded; no price is synthesized. Current Binance lot rules are a proxy for historical filters.

## Historical screen

Historical data is read only through 2024-12-31. The 2025-01-01 through 2026-11-29 span has already been viewed in other Crypto experiments, so it is excluded from this family's evaluation and cannot be called a fresh holdout.

- Design: 2021-01-01 through 2022-12-31.
- Validation: 2023-01-01 through 2024-12-31.
- Each symbol receives a separate $10,000 starting wallet. Portfolio return is the equal-weight mean across BTC/ETH/SOL.
- Costs are tested at 30 bps and 80 bps round trip: 10/5 bps and 25/15 bps fee/slippage per side. These are scenarios, not the user's verified fee tier.

This screen may reject a rule or mark evidence insufficient. It cannot promote a rule to paper or establish profitability.

## Advance criteria

A candidate is eligible for one future holdout evaluation only if its validation window has positive equal-weight net return at both cost levels, at least 20 aggregate closed trades, mean per-symbol annualized Sharpe of at least 0.5, and worst-symbol close-based maximum drawdown no greater than 20%. A drawdown gap overshoot is reported separately.

## Reserved future holdout

The future-only evaluation window is 2026-12-01 through 2028-11-30, with prior candles loaded only for indicator warmup. No holdout is run before the window is complete. The family and both arms are frozen before the screen; the ledger enforces one evaluation per arm and cost scenario. No parameters may be changed after viewing the holdout. Any later variant requires a new preregistered family and a later unseen holdout.

## Execution boundary

The screen runs as a one-shot Railway research job, separate from the API and paper worker. It uses public Binance Spot candles only; no credentials, order endpoints, or production execution. Output, source-data hashes, trial IDs, costs, missing-day counts, and limitations are copied back into the repository research ledger/artifact. The active `CRYPTO_BACKTEST_ENABLED` gate stays off.
