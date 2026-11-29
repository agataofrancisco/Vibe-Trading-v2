# Jev score semantics

The historic `JevVerdict.probability` field remains on the API and database
wire contract for compatibility. It must not be read as `P(win)` merely because
it lies between zero and one.

| `score_semantics` | Meaning | May be used as P(win)? |
|---|---|---|
| `heuristic_decision_score` | bounded deterministic ranking / gate score | No |
| `provider_probability` | provider-declared confidence or acceptance likelihood | No, not until calibrated OOS |
| `calibrated_probability` | versioned OOS-calibrated probability with Brier/log-loss evidence | Yes, only for that calibration version and population |

Deterministic, baseline and hybrid decisions are currently
`heuristic_decision_score`. The API also exposes `decision_score` alongside the
legacy field. Thresholds remain operational gates, not probability claims.

Any report calculating Brier score, reliability or a probability-dependent
metric must exclude a verdict unless `score_semantics` is
`calibrated_probability`, or label the result as an uncalibrated diagnostic.
