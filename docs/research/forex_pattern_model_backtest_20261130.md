# Confirmed forex patterns with Jev and DeepSeek

Date: 2026-11-30

## Decision

- Promote `triangle` to the next research stage, still in replay/paper mode.
- Keep `hammer` isolated and disabled for execution until its entry confirmation is redesigned and retested.
- Keep `triple_top` disabled: it produced no forward proposals in this sample.
- Do not combine the three patterns yet. Combining them now would hide which setup creates or destroys expectancy.

## Protocol

- Symbols: EURUSD and GBPUSD.
- Signal timeframe: M15, with H1/H4 context.
- Cached history: 4,220 M15 bars per symbol, from 2026-09-27 to 2026-11-26.
- Validation: three continuous walk-forward folds; entries use the next replay bar.
- Pattern arms: confirmed triangle breakout, bullish hammer, confirmed triple-top breakdown.
- Models: external Jev decision model plus DeepSeek advisory analyst in hybrid mode.
- The experiment sets the model proposal-quality prefilter to zero so every generated pattern proposal reaches both models.
- Costs: 1.0 bps spread + 0.5 bps commission per side + 0.5 bps slippage per side = 3.0 bps round trip.
- Same-bar ambiguity is adverse: the stop wins if stop and target are both touched.
- This was a historical replay. No broker orders were placed.

## Results

| Pattern | Symbol | Proposals | Selected | Closed | Net R | Win rate | Profit factor | Model verdicts (Jev/DeepSeek) |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| Triangle | EURUSD | 2 | 2 | 2 | +1.3284 | 50.0% | 2.21 | 2 / 2 |
| Triangle | GBPUSD | 5 | 3 | 3 | +3.5820 | 66.7% | 4.13 | 5 / 5 |
| Hammer | EURUSD | 5 | 0 | 0 | 0.0000 | n/a | n/a | 5 / 5 |
| Hammer | GBPUSD | 3 | 1 | 1 | -1.5150 | 0.0% | 0.00 | 3 / 3 |
| Triple top | EURUSD | 0 | 0 | 0 | 0.0000 | n/a | n/a | 0 / 0 |
| Triple top | GBPUSD | 0 | 0 | 0 | 0.0000 | n/a | n/a | 0 / 0 |

Triangle aggregate: five closed trades, +5.5087 gross R, -0.5983 cost R, +4.9104 net R. If the same trades paid three times the modelled costs, the arithmetic net result would remain positive at approximately +3.7138R. This is a sensitivity calculation, not a separate execution replay.

## Interpretation

The triangle result is promising but not statistically credible with only five trades. Jev and DeepSeek filtered two of five GBPUSD proposals, but they did not improve the two EURUSD selections. The current evidence therefore supports the models as a selective gate, not as the source of the trade setup or risk levels.

The hammer detector generated eight proposals. The models rejected seven; the only selected trade lost after costs. A hammer shape alone is not enough. The next version should require location and confirmation, such as a liquidity sweep into support followed by a close above the hammer high, before a new walk-forward test.

The triple-top arm is too rare under the current causal confirmation and forward windows. It should not be loosened merely to create trades. It needs a longer history and possibly more liquid FX pairs before judging expectancy.

## Next gate

Do not optimize thresholds against these same folds. First expand triangle to at least 30-50 out-of-sample trades across additional periods and liquid pairs, then compare deterministic-only selection against Jev and Jev+DeepSeek using identical proposals. Promote beyond paper trading only if net expectancy remains positive after cost stress and drawdown limits.
