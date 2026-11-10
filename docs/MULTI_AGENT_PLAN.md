# Multi-Agent Trading Architecture — Implementation Plan

> **Status:** Proposed (plan first, no runtime changes yet)
> **Date:** 2026-11-07
> **Base:** this repository (`TradeAgent` / Vibe-Trading v2)
> **Decisions already made:**
> - Extend the existing repository, do not create a separate service.
> - Jev is **deterministic-first**, with an optional **OpenRouter Jev Decisions API** layer for typed regime/quality/conflict judgements.
> - Jev is a System One decision model, not a chat LLM. It never generates entry, stop, or target prices.
> - cTrader connection, market data, paper execution, and guarded broker execution already exist and are reused.

---

## 1. Objective

Add a multi-agent decision layer on top of the existing cTrader-connected runtime:

```
Scalper (M1–M15)  ─┐
Day Trader (M15–H4) ├─► Jev ─► Orchestrator ─► Risk Gate ─► Execution ─► Monitoring
Swing (H4–W1)      ─┘
```

The system must:

1. Analyse one symbol across multiple timeframes in the same cycle.
2. Produce typed trade proposals with deterministic entry/SL/TP.
3. Score proposals with a deterministic Jev, optionally enriched by typed Jev answers from OpenRouter.
4. Resolve direction conflicts with explicit, testable rules.
5. Pass every approved order through a single global Risk Gate.
6. Execute through the existing paper/cTrader execution engine.
7. Record per-agent performance and feed it back into future decisions.

### Non-goals for v1

- No trailing stops, partial closes, or pyramiding (phase 2).
- No autonomous live-money enablement. Demo first; live still requires the existing operator arm.
- No generated code or prices. Jev only returns typed judgments.
- No replacement of the current single-strategy runtime; multi-agent is an additional mode.
- No Alpaca multi-agent support in v1 (cTrader only).

---

## 2. Current baseline and gaps

### 2.1 What already exists

| Capability | Where | Reuse |
|---|---|---|
| cTrader auth, accounts, symbols, bars, orders, SL/TP | `backend/ctrader_client.py`, `backend/adapters/ctrader.py` | Reuse as-is |
| Market data cache, freshness, validation | `backend/services/market_data.py`, `market_bar_validation.py` | Reuse |
| Runtime loop | `backend/services/engine.py` | Extend with a multi-agent branch |
| Risk checks | `backend/services/risk_engine.py` | Extend with a global pre-gate |
| Paper + cTrader execution | `backend/services/execution_engine.py` | Reuse |
| Position/audit persistence | `backend/storage/db.py`, `repositories.py` | Add agent tables |
| ICT primitives | `backend/smc_features.py` | Refactor/extend into `backend/agents/features.py` |
| LLM plumbing (Ollama/Gemini) | `backend/services/studio_llm.py` | Reference only; Jev uses the Decisions API, not chat completions |
| Confidence calibration | `backend/services/confidence_calibration.py` | Reuse concepts for Jev calibration |

### 2.2 Gaps

1. The engine runs **one strategy per watchlist row** (`symbol:timeframe:strategy`); it cannot combine M1–W1 proposals for one symbol.
2. No `TradeProposal` contract with agent, timeframe, score, Jev verdict, and conflict metadata.
3. No orchestrator or conflict-resolution rules.
4. Risk Gate lacks **high-water-mark drawdown**, total/correlated exposure, and per-agent budgets.
5. No per-agent performance tracking or edge-degradation detection.
6. No Jev in the runtime.
7. No Scalper or Swing agents; no complete Power of Three detector.
8. W1 is not accepted by the cTrader adapter (`_get_real_bars` whitelist is M1–D1).

---

## 3. Target architecture

```mermaid
graph TD
  subgraph Market
    M1[M1] --> SNAP[Market Snapshot]
    M5[M5] --> SNAP
    M15[M15] --> SNAP
    H1[H1] --> SNAP
    H4[H4] --> SNAP
    D1[D1] --> SNAP
    W1[W1] --> SNAP
  end

  SNAP --> SC[Scalper Agent]
  SNAP --> DT[Day Trader Agent]
  SNAP --> SW[Swing Agent]

  SC --> JEV[Jev]
  DT --> JEV
  SW --> JEV

  JEV --> ORCH[Orchestrator]
  ORCH --> RG[Risk Gate Global]
  RG --> EX[Execution Engine]
  EX --> BROKER[cTrader Demo/Live]
  EX --> MON[Monitoring & Feedback]
  MON --> ORCH
  MON --> JEV
```

### 3.1 Runtime flow

1. Engine sees a watchlist row with `strategy = "multi_agent"`.
2. `run_multi_agent_symbol()` fetches/caches the required timeframes for that symbol.
3. Each enabled agent analyses its own timeframe set and emits zero or more `TradeProposal`s.
4. Each proposal is scored deterministically; optionally OpenRouter's Jev Decisions API adds typed regime/quality judgments.
5. Proposals below per-agent thresholds are dropped.
6. Orchestrator resolves conflicts and selects at most one proposal per symbol per cycle.
7. Risk Gate evaluates global and per-agent limits, returning `approve`, `reduce`, or `reject`.
8. Approved proposal is converted into a `StrategyAnalysis` and passed to `execute_paper_signal()`.
9. Execution uses the existing paper/cTrader path, idempotency, protection sync, and audit.
10. Monitoring persists proposal, decision, execution outcome, and per-agent metrics.

---

## 4. Data contracts

New module: `backend/domain/agent_models.py` (Pydantic v2, same style as `backend/domain/models.py`).

```python
from __future__ import annotations

from datetime import datetime
from typing import Any, Dict, List, Literal, Optional

from pydantic import BaseModel, Field

from backend.domain.models import utcnow_naive

AgentKey = Literal["scalper", "day_trader", "swing"]
JevSource = Literal["deterministic", "llm", "hybrid", "fallback"]  # "llm" = Jev Decisions API verdict


class AgentFeatures(BaseModel):
    """Deterministic feature snapshot. All values are computed from bars/quotes."""
    atr: Optional[float] = None
    atr_pct: Optional[float] = None
    ema_fast: Optional[float] = None
    ema_slow: Optional[float] = None
    ema_trend: Optional[float] = None
    body_ratio: Optional[float] = None
    upper_wick_ratio: Optional[float] = None
    lower_wick_ratio: Optional[float] = None
    relative_volume: Optional[float] = None
    spread_bps: Optional[float] = None
    structure: Optional[str] = None          # bullish_HH_HL, bearish_LH_LL, expanding, contracting, range
    bos_choch: Optional[str] = None          # bullish_BOS, bearish_BOS, bullish_CHOCH, bearish_CHOCH
    fvg: Optional[str] = None                # bullish_FVG, bearish_FVG
    order_block: Optional[str] = None        # bullish_OB, bearish_OB
    premium_discount: Optional[str] = None   # premium, discount, equilibrium
    liquidity_sweep: Optional[str] = None    # sweep_high, sweep_low
    power_of_three: Optional[str] = None     # accumulation, manipulation, distribution, none
    displacement_atr: Optional[float] = None
    session: Optional[str] = None            # asia, london, ny, off_hours
    extra: Dict[str, Any] = Field(default_factory=dict)


class TradeProposal(BaseModel):
    proposal_id: str
    agent: AgentKey
    symbol: str
    timeframe: str
    direction: Literal["long", "short"]
    entry: float
    stop_loss: float
    take_profit: float
    rr: float
    confidence: float = Field(ge=0.0, le=1.0)
    quality_score: float = Field(ge=0.0, le=100.0)
    features: AgentFeatures = Field(default_factory=AgentFeatures)
    session: Optional[str] = None
    bar_timestamp: Optional[datetime] = None
    created_at: datetime = Field(default_factory=utcnow_naive)
    reasons: List[str] = Field(default_factory=list)
    context: Dict[str, Any] = Field(default_factory=dict)


class JevVerdict(BaseModel):
    proposal_id: str
    source: JevSource = "deterministic"
    probability: float = Field(ge=0.0, le=1.0)
    confidence: float = Field(ge=0.0, le=1.0)
    regime: Optional[str] = None             # trending, ranging, volatile, quiet
    conflict: Optional[str] = None
    recommendation: Literal["approve", "reduce", "reject"] = "approve"
    size_multiplier: float = Field(default=1.0, ge=0.0, le=1.0)
    reasons: List[str] = Field(default_factory=list)
    latency_ms: Optional[float] = None
    model: Optional[str] = None
    signals: Dict[str, Any] = Field(default_factory=dict)  # typed Jev answers + usage


class OrchestratorDecision(BaseModel):
    decision_id: str
    symbol: str
    selected: Optional[TradeProposal] = None
    rejected: List[Dict[str, Any]] = Field(default_factory=list)
    conflict: Optional[str] = None
    priority: Optional[str] = None
    reasons: List[str] = Field(default_factory=list)
    created_at: datetime = Field(default_factory=utcnow_naive)


class GlobalRiskDecision(BaseModel):
    approved: bool
    size_multiplier: float = Field(default=1.0, ge=0.0, le=1.0)
    kill_switch_triggered: bool = False
    reasons: List[str] = Field(default_factory=list)
    details: Dict[str, Any] = Field(default_factory=dict)


class AgentCycleResult(BaseModel):
    symbol: str
    proposals: List[TradeProposal] = Field(default_factory=list)
    verdicts: List[JevVerdict] = Field(default_factory=list)
    decision: Optional[OrchestratorDecision] = None
    risk: Optional[GlobalRiskDecision] = None
    analysis: Optional[Any] = None           # StrategyAnalysis when a trade is selected
    action_taken: bool = False
    summary: str = ""
```

### 4.1 Conversion to the existing execution contract

The execution engine expects `StrategyAnalysis` and a `WatchlistItem`. Conversion:

```python
analysis = StrategyAnalysis(
    symbol=proposal.symbol,
    timeframe=proposal.timeframe,
    strategy=f"agent_{proposal.agent}",
    signal=proposal.direction,
    confidence=final_confidence,
    entry_price=proposal.entry,
    stop_loss=proposal.stop_loss,
    take_profit=proposal.take_profit,
    reasons=proposal.reasons + verdict.reasons,
    context={
        "multi_agent": True,
        "proposal_id": proposal.proposal_id,
        "agent": proposal.agent,
        "quality_score": proposal.quality_score,
        "jev": verdict.model_dump(),
        "orchestrator": decision.model_dump(),
        "risk": risk.model_dump(),
        "broker_venue": "ctrader",
    },
)
```

The execution `WatchlistItem` is derived with `timeframe="MULTI"` so that **one net position per symbol** is used as the position key:

```python
exec_item = item.model_copy(update={
    "timeframe": "MULTI",
    "strategy": f"agent_{proposal.agent}",
})
```

`analysis.timeframe` keeps the agent's real timeframe, so market-data freshness and audit remain correct.

### 4.2 Contract verification (implemented)

The implemented contracts live in `backend/domain/agent_models.py` and are covered by
`backend/tests/test_agent_models.py`.

| Contract | Implemented fields / limits | Validation |
|---|---|---|
| `AgentFeatures` | `atr`, `atr_pct`, `ema_fast`, `ema_slow`, `ema_trend`, `body_ratio`, `upper_wick_ratio`, `lower_wick_ratio`, `relative_volume`, `spread_bps`, `structure`, `bos_choch`, `fvg`, `order_block`, `premium_discount`, `liquidity_sweep`, `power_of_three`, `displacement_atr`, `session`, `extra` | All optional; `extra` defaults to `{}` |
| `TradeProposal` | `proposal_id`, `agent`, `symbol`, `timeframe`, `direction`, `entry`, `stop_loss`, `take_profit`, `rr`, `confidence`, `quality_score`, `features`, `session`, `bar_timestamp`, `created_at`, `reasons`, `context` | Prices and `rr` must be `> 0`; `confidence` in `[0, 1]`; `quality_score` in `[0, 100]`; long requires `stop_loss < entry < take_profit`; short requires `take_profit < entry < stop_loss` |
| `JevVerdict` | `proposal_id`, `source`, `probability`, `confidence`, `regime`, `conflict`, `recommendation`, `size_multiplier`, `reasons`, `latency_ms`, `model` | `probability` and `confidence` in `[0, 1]`; `size_multiplier` in `[0, 1]`; `source` in `deterministic`, `llm`, `hybrid`, `fallback`; `recommendation` in `approve`, `reduce`, `reject` |
| `OrchestratorDecision` | `decision_id`, `symbol`, `selected`, `rejected`, `conflict`, `priority`, `reasons`, `created_at` | `selected` is `None` when no proposal wins; `rejected` records audited reasons |
| `GlobalRiskDecision` | `approved`, `size_multiplier`, `kill_switch_triggered`, `reasons`, `details` | `size_multiplier` in `[0, 1]`; fail-closed callers set `approved=False` |
| `AgentCycleResult` | `symbol`, `proposals`, `verdicts`, `decision`, `risk`, `analysis`, `action_taken`, `summary` | `analysis` is the converted `StrategyAnalysis` when a trade is selected |

### 4.3 Configuration verification (implemented)

`EngineConfig` in `backend/domain/models.py` contains the multi-agent fields below and
is covered by `backend/tests/test_agent_config.py`. Legacy configurations load with
multi-agent disabled.

| Field | Default |
|---|---|
| `multi_agent_enabled` | `False` |
| `agent_enabled` | `{"scalper": True, "day_trader": True, "swing": True}` |
| `agent_min_quality` | `{"scalper": 65.0, "day_trader": 60.0, "swing": 55.0}` |
| `agent_min_confidence` | `{"scalper": 0.60, "day_trader": 0.55, "swing": 0.50}` |
| `agent_risk_budget_pct` | `{"scalper": 0.5, "day_trader": 1.0, "swing": 1.5}` |
| `agent_max_trades_per_day` | `{"scalper": 8, "day_trader": 3, "swing": 1}` |
| `agent_max_concurrent` | `{"scalper": 1, "day_trader": 1, "swing": 1}` |
| `jev_mode` | `deterministic` |
| `jev_min_probability` | `0.55` |
| `max_drawdown_from_hwm_pct` | `8.0` |
| `max_total_exposure_pct` | `30.0` |
| `max_correlated_exposure_pct` | `15.0` |
| `max_spread_bps` | `8.0` |
| `flatten_on_kill_switch` | `False` |
| `agent_symbols` | `["XAUUSD", "EURUSD", "GBPUSD", "US30", "NAS100"]` |

---

## 5. Agents

All agents are **deterministic** and return `None` or a fully specified `TradeProposal`. No agent places orders.

### 5.1 Shared feature engine — `backend/agents/features.py`

Move/extend `backend/smc_features.py` into a tested module. Implemented in
`backend/agents/features.py` and covered by `backend/tests/test_agent_features.py`.

| Function | Output |
|---|---|
| `atr(df, n=14)` | Average True Range, or `None` with insufficient bars |
| `atr_series(df, n=14)` | Rolling ATR series |
| `atr_pct(df, n=14)` | ATR / close × 100 |
| `ema(series, n)` | EMA series, or `None` with insufficient bars |
| `ema_value(series, n)` | Last EMA value |
| `body_ratio(row)` | abs(close-open) / (high-low) |
| `upper_wick_ratio(row)` / `lower_wick_ratio(row)` | wick / range |
| `relative_volume(df, n=20)` | volume / rolling mean |
| `is_doji(row, max_body_ratio=0.15)` | bool |
| `candle_direction(row)` | `bullish`, `bearish`, `doji` |
| `spread_bps(bid, ask, mid=None)` | spread in bps; `None` if quotes are invalid |
| `trend_strength(df, window=20)` | higher-highs minus lower-lows |
| `is_bullish_engulfing(df)` / `is_bearish_engulfing(df)` | bool |
| `rejection_signal(df)` | `bullish_rejection`, `bearish_rejection`, or `None` |
| `detect_liquidity_sweep(df, lookback=20)` | `sweep_high` / `sweep_low` + level |
| `market_structure(df, lookback=5)` | `bullish_HH_HL`, `bearish_LH_LL`, `expanding`, `contracting`, `range` |
| `detect_bos_choch(df, lookback=5)` | `bullish_BOS`, `bearish_BOS`, `bullish_CHOCH`, `bearish_CHOCH` |
| `detect_fvg(df)` | `bullish_FVG` / `bearish_FVG` + zone |
| `detect_order_block(df, lookback=20)` | last opposite candle before displacement |
| `premium_discount(df, lookback=50)` | `premium` / `discount` / `equilibrium` |
| `power_of_three(df, lookback=60)` | phase, direction, compression, sweeps, displacement |
| `session_of(ts)` | `asia` / `london` / `ny` / `off_hours` |
| `build_feature_snapshot(df, timeframe, session_ts=None)` | `AgentFeatures` with all computed fields and details in `extra` |
| `feature_summary(features)` | compact mapping for logs and reasons |

All ICT functions return `None` when there are insufficient bars. `_prepare_frame`
raises `FeatureError` for empty frames, missing OHLC columns, non-numeric values, or
invalid OHLC bounds.

**Power of Three state machine (v1, implemented):**

```
ACCUMULATION: first 50% of the window is a compressed box
              (box_range <= 3 × max(ATR(window), ATR(accumulation)))
MANIPULATION: the next 25% sweeps the box high/low and closes back inside
DISTRIBUTION: displacement from the manipulation close >= 1.0 × ATR,
              in the opposite direction of the sweep
```

`power_of_three` returns `phase`, `direction`, `compression`, `sweep_high`,
`sweep_low`, `displacement_atr`, `box_high`, and `box_low`. With fewer than 20 bars
it returns `None`; the window is capped at `lookback=60` bars.

### 5.2 Scalper Agent — `backend/agents/scalper.py`

- **Timeframes:** M1 primary; M5/M15 for context.
- **Session:** London and New York only (configurable).
- **Triggers:**
  1. Doji or rejection candle in a zone (recent swing high/low, OB, FVG).
  2. Liquidity sweep of the prior 20-bar high/low followed by a close back inside.
  3. Bullish/bearish engulfing after the sweep.
- **Filters:**
  - `spread_bps <= max_spread_bps` (default 8 bps).
  - `atr_pct` above a floor and below a cap (avoid dead/erratic markets).
  - `relative_volume >= 1.0` on the trigger bar.
  - Distance to the nearest opposing liquidity pool must be >= 1.0R.
- **Exits:**
  - Stop beyond the sweep extreme plus `0.25 * ATR`.
  - Target 1.0R–1.5R, capped at the next micro liquidity level.
- **Quality score:**
  ```
  25 * doji_quality
  + 20 * sweep_quality
  + 20 * rejection_quality
  + 15 * volume_quality
  + 10 * session_quality
  + 10 * rr_quality
  ```
- **Minimum to emit:** `quality_score >= 65` and `confidence >= 0.60`.
- **Rate limit:** max 1 proposal per symbol per 5 minutes; max 8 trades/day.

### 5.3 Day Trader Agent — `backend/agents/day_trader.py`

- **Timeframes:** M15 trigger, H1 bias, H4 context.
- **Specialty:** ICT Power of Three + session structure.
- **Triggers:**
  1. Power of Three complete or in distribution phase.
  2. Manipulation sweep + displacement + BOS.
  3. BOS + FVG retest.
  4. EMA 9/21 on H1 aligned with EMA 50 on H4.
- **Filters:**
  - Session alignment: London open or NY open (configurable windows).
  - H1 EMA 9/21 direction must not oppose the H4 EMA 50 bias.
  - Displacement `body/ATR >= 1.2`.
- **Exits:**
  - Stop beyond the manipulation extreme.
  - Target previous session high/low, or 2.0R–3.0R.
- **Quality score:**
  ```
  30 * po3_quality
  + 20 * bos_quality
  + 20 * fvg_quality
  + 15 * ema_alignment
  + 15 * session_quality
  ```
- **Minimum:** `quality_score >= 60` and `confidence >= 0.55`.
- **Rate limit:** max 1 proposal per symbol per 30 minutes; max 3 trades/day.

### 5.4 Swing Agent — `backend/agents/swing.py`

- **Timeframes:** H4 trigger, D1 bias, W1 context.
- **Triggers:**
  1. EMA 50/200 alignment on D1 (and not opposed on W1).
  2. Clear weekly structure (HH/HL or LH/LL).
  3. Power of Three on D1/W1.
  4. High-quality pullback to EMA 50, FVG, or OB in the trend direction.
- **Filters:**
  - Price not extended more than `2.5 * ATR(D1)` from EMA 50.
  - No opposing weekly BOS.
- **Exits:**
  - Stop beyond the pullback swing.
  - Target 3.0R–5.0R or the next weekly liquidity level.
- **Quality score:**
  ```
  30 * trend_alignment
  + 25 * structure_quality
  + 20 * pullback_quality
  + 15 * po3_htf_quality
  + 10 * volume_quality
  ```
- **Minimum:** `quality_score >= 55` and `confidence >= 0.50`.
- **Rate limit:** max 1 proposal per symbol per day; max 2 trades/week.

### 5.5 Confidence calibration

`confidence` is the agent's own probability-like score. It must be calibrated against outcomes:

- Store every proposal and its eventual R outcome.
- Use `backend/services/confidence_calibration.py` patterns (bucketed hit rate, Brier score).
- Apply a per-agent calibration table at decision time:
  `calibrated = table[agent][bucket(confidence)]`.
- Recalibrate weekly or after 50 closed trades.

### 5.6 Agent implementation and verification (implemented)

All agents live under `backend/agents/`, inherit from `BaseAgent` in
`backend/agents/base.py`, and are covered by `backend/tests/test_agents.py` plus
`backend/tests/test_agent_base.py`.

Shared base rules:

- `propose()` returns `None` when the agent is disabled in `agent_enabled`.
- The proposal is rejected when `quality_score` is below `agent_min_quality[agent]`
  or `confidence` is below `agent_min_confidence[agent]`.
- `validate_proposal()` enforces `stop_loss < entry < take_profit` for longs,
  the inverse for shorts, a consistent `rr`, and each agent's `min_rr`.
- `proposal_id` is a deterministic SHA-256 prefix of agent, symbol, timeframe,
  direction, entry, stop, target, and bar timestamp.
- Cooldowns are in-memory and reset with `agent.reset()`: Scalper 300 s,
  Day Trader 1 800 s, Swing 86 400 s.

| Agent | Timeframes | Session filter | Triggers | Stop / target | Min quality / confidence | Min RR |
|---|---|---|---|---|---|---|
| Scalper | M1 (M5 fallback), M5/M15 context | London or New York | Sweep, rejection, engulfing, or doji at a zone; sweep/rejection/engulfing must have zone context | Beyond sweep extreme ± `0.25 × ATR`; 1.5R capped at the next micro level | 65 / 0.60 | 1.0 |
| Day Trader | M15 trigger, H1 bias, H4 context | London or New York | Po3 distribution/manipulation, BOS, or FVG; H1 EMA 9/21 must align with H4 EMA 50 slope | Beyond manipulation extreme ± `0.25 × ATR`; 2.5R capped at the prior 20-bar level | 60 / 0.55 | 2.0 |
| Swing | H4 trigger, D1 bias, W1 context | Any | D1 EMA 50/200 trend, non-opposing W1 structure, and a pullback to EMA 50, FVG, OB, or Po3 | Beyond the 10-bar H4 swing ± `0.25 × ATR`; 4.0R capped at the next weekly level | 55 / 0.50 | 3.0 |

Agent-specific filters:

- **Scalper:** `spread_bps <= max_spread_bps` (default 8), `0.02 <= atr_pct <= 2.0`,
  `relative_volume >= 1.0`, and at least one trigger vote. The target is capped only
  when the next level is between 1.0R and 1.5R.
- **Day Trader:** Po3 must be in `distribution` or `manipulation` with
  `displacement_atr >= 1.2`; BOS and FVG directions must match the H1/H4 direction.
  The target is capped only when the prior level is between 2.0R and 3.0R.
- **Swing:** D1 distance from EMA 50 must be `<= 2.5 × ATR`; `near_ema` means
  `<= 0.75 × ATR`. W1 and H4 structure labels are `bullish_HH_HL`, `bearish_LH_LL`,
  `expanding`, `contracting`, or `range`. The target is capped only when the weekly
  level is between 3.0R and 5.0R.

Replay harness (`backend/agents/replay.py`, tested in
`backend/tests/test_agent_replay.py`):

- `replay_snapshot()` runs all three agents on one `MarketSnapshot` and returns
  proposals plus metrics.
- `replay_history()` walks the first frame cursor by cursor, slices all frames to
  that timestamp, and aggregates unique proposals by `proposal_id`.
- Two runs over the same dataset and fixed `now` produce the same proposal IDs and
  levels.

---

## 6. Jev

### 6.1 Role

Jev is TypeSafe's System One decision model, **not a chat LLM**. It receives a
structured `state` plus typed `questions` (Choice, Score, Noul, Box) and returns
typed answers with probabilities and confidence. It does not generate free-form
text, code, or explanations of its reasoning.

Alongside Jev there is an optional **qualitative analyst** (DeepSeek, a chat
LLM) that adds narrative context and risk observations. Jev quantifies; the
analyst contextualizes; deterministic code composes both and owns the final
decision. See §6.6.

The runtime asks atomic questions:

1. What action does the setup justify? (`choice`: `approve` / `reduce` / `reject`)
2. How strong is the setup? (`score` on an ordered 0..4 rubric)
3. Do the state, direction, regime, execution conditions, and reward-to-risk
   support the trade, and is the state sufficient? (`noul`)

Code composes those answers into `JevVerdict`. Jev makes judgments; code owns the
final action and position size. Jev **does not** produce or modify entry, stop,
or target prices, and the request state deliberately contains no prices.

### 6.2 Deterministic scorer (v1, always available)

Inputs: proposal features, market context (ATR percentile, session, spread), current open exposure, recent agent performance.

```python
def deterministic_verdict(proposal, context, performance) -> JevVerdict:
    # Logistic score, coefficients in config, initially hand-set and then calibrated.
    x = [
        1.0,
        proposal.quality_score / 100.0,
        proposal.confidence,
        context.regime_alignment,        # -1..1
        context.session_alignment,       # 0..1
        context.volatility_fit,          # 0..1
        context.spread_quality,          # 0..1
        performance.recent_expectancy,   # -1..1
    ]
    p = sigmoid(sum(b * xi for b, xi in zip(COEFFICIENTS, x)))
    confidence = min(1.0, abs(p - 0.5) * 2.0)
    ...
```

Output:
- `probability` 0..1
- `confidence` 0..1
- `recommendation`: `approve` if `p >= 0.55`; `reduce` if `0.45 <= p < 0.55`; `reject` otherwise
- `size_multiplier`: 1.0 / 0.5 / 0.0

### 6.3 Jev Decisions API layer (optional)

New module: `backend/agents/jev_llm.py`. The primary class is `JevClient`;
`JevLLMClient` remains an alias for older imports, but the client is not an LLM
chat client.

**Environment:**

```env
AGENT_JEV_MODE=deterministic          # deterministic | hybrid | llm
OPENROUTER_API_KEY=
OPENROUTER_BASE_URL=https://openrouter.ai/api
OPENROUTER_MODEL=typesafe/jev-1.14
OPENROUTER_DECISIONS_PATH=/alpha/decisions
OPENROUTER_TIMEOUT_SEC=8
OPENROUTER_MAX_CALLS_PER_MIN=20
AGENT_JEV_LLM_MIN_QUALITY=55
AGENT_JEV_LLM_MIN_CONFIDENCE=0.45
```

`typesafe/jev-1.14` is pinned so threshold tuning is reproducible. The alias
`~typesafe/jev-latest` may be used when the caller accepts version drift.
`typesafe/jev-router` is a different product: it uses Jev to select a chat model
and must not be used as the trading judge.

**Request:**

- `POST {OPENROUTER_BASE_URL}{OPENROUTER_DECISIONS_PATH}` (default
  `https://openrouter.ai/api/alpha/decisions`), **not** `/chat/completions`.
- Body: `{"model": ..., "state": ..., "questions": ...}`.
- `state` contains only price-free proposal facts and market context: symbol,
  agent, timeframe, direction, RR, quality score, confidence, session, features,
  sanitized proposal context, regime, and deterministic market-context values.
  Entry, stop, and take-profit are deliberately absent.
- `questions` contains one Choice (`recommendation`), one Score
  (`setup_quality`), and Nouls (`direction_supported`, `regime_fit`,
  `execution_fit`, `risk_reward_ok`, `state_sufficient`).
- No `messages`, `response_format`, `temperature`, or `max_tokens` are sent.
- Headers: `Authorization: Bearer`, `HTTP-Referer`, `X-Title`.

**Response mapping (code-owned):**

- `probability = P(approve) + P(reduce)` from the Choice distribution. This is
  the probability that the trade is at least acceptable, not a generated number.
- `confidence` is the Choice answer's confidence.
- `recommendation` is the Choice answer, but code may only **downgrade** it:
  insufficient state or unsupported direction → `reject`; weak regime,
  execution, or reward-to-risk → `reduce`; unusable quality → `reject`; an
  `approve` with Choice confidence below `AGENT_JEV_LLM_MIN_CONFIDENCE` →
  `reduce`.
- `size_multiplier` is `1.0` / `0.5` / `0.0` for `approve` / `reduce` / `reject`.
- `reasons` are code-generated summaries of typed answers; Jev returns no prose.
- `signals` stores the typed probabilities, Noul values, quality score, and
  usage/cost for later calibration and monitoring.

**Guardrails:**

- Send **only** features/context. Never send account IDs, tokens, balances, or personal data.
- Timeout 8 s; timeouts are not retried. Invalid responses, HTTP 429, and 5xx
  get exactly one retry; other 4xx responses do not retry.
- Circuit breaker after 3 consecutive failures, open for 15 min.
- Cache by `sha256(model + decisions path + full proposal + JevContext)` for 60 s.
- Per-minute call cap; if exceeded, fall back to deterministic.
- Any timeout, parse error, HTTP error, or schema violation → deterministic
  verdict with `source="fallback"`.
- Record latency, model, typed signals, and the fallback reason. Jev answers
  cannot inject price fields; the parser ignores unknown answer keys.

**Hybrid rule:** final probability = `0.7 * deterministic + 0.3 * llm`, then clamp. If the two disagree strongly (`|p_det - p_llm| > 0.3`), prefer the deterministic verdict and record the disagreement.

### 6.4 Calibration and feedback

- Store Jev verdicts with outcomes.
- Compute Brier score per agent and per source (`deterministic`, `llm`, `hybrid`).
- If the Jev layer does not improve Brier score over 50 samples, automatically keep it in advisory-only mode.
- Never let Jev enable an agent or bypass the Risk Gate.

### 6.5 Implemented Jev contract and environment verification

Implemented modules:

- `backend/agents/jev.py`: deterministic scorer, hybrid composition, fallback, and
  `CalibrationTracker`/Brier/calibration table.
- `backend/agents/jev_llm.py`: `JevSettings`, `JevClient` (`JevLLMClient` alias),
  Decisions API request/response parsing, cache, rate limit, circuit breaker,
  retry policy, and code-owned downgrade rules.

Environment variables and the code that reads them:

| Variable | Read by | Default |
|---|---|---|
| `AGENT_JEV_MODE` | `backend.config.resolve_jev_mode()` → `EngineConfig.jev_mode` | `deterministic` |
| `OPENROUTER_API_KEY` | `JevSettings.from_env()` | empty → Jev disabled |
| `OPENROUTER_BASE_URL` | `JevSettings.from_env()` | `https://openrouter.ai/api` |
| `OPENROUTER_MODEL` | `JevSettings.from_env()` | `typesafe/jev-1.14` |
| `OPENROUTER_DECISIONS_PATH` | `JevSettings.from_env()` | `/alpha/decisions` |
| `OPENROUTER_TIMEOUT_SEC` | `JevSettings.from_env()` | `8` |
| `OPENROUTER_MAX_CALLS_PER_MIN` | `JevSettings.from_env()` | `20` |
| `AGENT_JEV_LLM_MIN_QUALITY` | `JevSettings.from_env()` | `55` |
| `AGENT_JEV_LLM_MIN_CONFIDENCE` | `JevSettings.from_env()` | `0.45` |

Invalid `AGENT_JEV_MODE` values fall back to `deterministic`; invalid numeric
`OPENROUTER_*` values fall back to the defaults above. An old
`https://openrouter.ai/api/v1` base URL is normalized to
`https://openrouter.ai/api`.

Modes and fallback:

- `deterministic`: `deterministic_verdict()` only; always available.
- `llm`: call `JevClient.evaluate()`; if it returns `None`, return the
  deterministic verdict with `source="fallback"` and a `llm_fallback:<reason>`
  entry in `reasons`.
- `hybrid`: call both; final probability is `0.7 * deterministic + 0.3 * llm`.
  Strong disagreement (`|p_det - p_llm| > 0.3`) preserves the deterministic
  probability/recommendation and records `conflict`.
- `JevVerdict` has no entry/stop/target fields. The request state never contains
  those fields, and unknown price-like keys in a response are ignored.
- `JevVerdict.signals` carries the typed Jev answers and usage for observability.

Verification:

- `backend/tests/test_agent_jev.py`: monotonic probability, approve/reduce/reject
  thresholds, size multipliers, hybrid weighting, strong disagreement, fallback,
  price immutability, Brier score, calibration table, and advisory-only mode.
- `backend/tests/test_agent_jev_llm.py`: Decisions API URL/model, price-free state,
  typed answers, Choice/Score/Noul mapping, code-owned downgrades, timeout,
  one retry for invalid responses, non-retryable 4xx, cache reuse, missing key,
  minimum quality, rate limit, circuit breaker, open-circuit fallback, and
  ignored price-like answer fields.
- `backend/tests/test_agent_config.py`: `AGENT_JEV_MODE` default loading and
  invalid-value fallback.

**References:**

- [OpenRouter Jev hub](https://openrouter.ai/docs/guides/community/jev)
- [Jev tutorial](https://openrouter.ai/docs/guides/community/jev-tutorial)
- [Decisions API reference](https://openrouter.ai/docs/api/api-reference/alphadecisions/submit-a-decisions-request)
- [TypeSafe System One](https://docs.typesafe.ai/concepts/system-one)
- [TypeSafe confidence](https://docs.typesafe.ai/confidence)
- [TypeSafe patterns](https://docs.typesafe.ai/patterns)
- [TypeSafe model jaggedness](https://docs.typesafe.ai/model-jaggedness)

### 6.6 Qualitative analyst (DeepSeek, optional)

New module: `backend/agents/llm_analyst.py`. Primary class `AnalystClient`
(`DeepSeekAnalystClient` alias). The analyst is a **chat LLM** used for
qualitative analysis only. It is the counterpart to Jev: Jev returns calibrated
typed judgments; DeepSeek returns narrative context and risk observations. The
two work together inside **hybrid** mode, where code composes
`deterministic + Jev + analyst`. DeepSeek never generates or alters entry,
stop, or target prices and never bypasses the Risk Gate.

**Environment:**

```env
AGENT_ANALYST_ENABLED=0                      # off by default; only runs in hybrid mode
AGENT_ANALYST_MODEL=deepseek/deepseek-v4.1-flash-1017
AGENT_ANALYST_CHAT_PATH=/v1/chat/completions
AGENT_ANALYST_TIMEOUT_SEC=12
AGENT_ANALYST_MAX_TOKENS=900
AGENT_ANALYST_TEMPERATURE=0.1
AGENT_ANALYST_MAX_CALLS_PER_MIN=20
AGENT_ANALYST_MIN_QUALITY=55
AGENT_ANALYST_CACHE_TTL_SEC=60
AGENT_ANALYST_FAILURE_THRESHOLD=3
AGENT_ANALYST_CIRCUIT_OPEN_SEC=900
```

Credentials and provider root come from `OPENROUTER_API_KEY` and
`OPENROUTER_BASE_URL` (canonicalized to `https://openrouter.ai/api`); the chat
path is appended (`/v1/chat/completions`).

**Request:**

- `POST {OPENROUTER_BASE_URL}{AGENT_ANALYST_CHAT_PATH}` (default
  `https://openrouter.ai/api/v1/chat/completions`).
- `messages` = system prompt (no prices, no order instructions, advisory only)
  + user message containing the JSON-serialized price-free state.
- `response_format` is a strict JSON schema (`trade-analyst-v1`): `summary`,
  `regime` (`trending|ranging|volatile|quiet|unclear`), `conflict`,
  `risk_flags` (`code` + `severity` low|medium|high + `detail`),
  `confidence` (0..1), `recommendation` (`approve|reduce|reject`),
  `reasons`, `missing_information`.
- State mirrors Jev's price-free state and adds Jev's typed verdict
  (probability, confidence, recommendation, size multiplier, signals) so the
  analyst synthesizes rather than re-judges blindly. Entry, stop, and
  take-profit are deliberately absent, and the sanitizer strips price-like and
  secret-like keys recursively.

**Parsing (code-owned):**

- Model response JSON → `AnalystVerdict` (`backend/domain/agent_models.py`).
  Unknown or price-like keys are ignored; invalid regimes become `unclear`;
  invalid severities become `low`; non-string/invalid entries in lists are
  dropped.
- The analyst is marked `advisory_only=True` and its recommendation never
  upgrades and never vetoes directly.

**Composition (hybrid mode):**

- `evaluate_proposal(..., mode="hybrid", llm_client=jev, analyst_client=deepseek)`:
  deterministic → Jev Decisions API → `compose_hybrid` → analyst.
- `compose_with_analyst(hybrid, analyst)`:
  - final action = `min(hybrid.level, analyst.level)`; an advisory `reject`
    can stop a `reduce`, and downgrades an `approve` to `reduce` (it cannot
    veto outright — the Risk Gate is the only hard veto).
  - any `high` severity risk flag caps the action at `reduce`.
  - a failed/unavailable analyst keeps the hybrid verdict and adds
    `analyst_fallback:<reason>`; it never blocks trading.

**Guardrails:**

- Off by default. `AnalystSettings.from_env()` honors `AGENT_ANALYST_ENABLED`.
- The long-running engine shares one client (`V2Engine._get_analyst_client`),
  so cache and circuit breaker persist across cycles.
- Timeout 12 s (no retry on timeout); invalid JSON/HTTP 429/5xx get exactly
  one retry; other 4xx do not retry; circuit breaker after 3 failures (15 min);
  cache keyed on `sha256(model + state)` for 60 s; per-minute call cap.
- `AnalystVerdict` and `JevVerdict.analyst` never contain price fields, and
  price-like model output is ignored.

Verification: `backend/tests/test_agent_analyst.py` (request shape, price-free
state, typed parsing, downgrade-only composition, fallback, cache, rate limit,
circuit breaker, settings normalization).

---

## 7. Orchestrator

New module: `backend/agents/orchestrator.py`.

### 7.1 Inputs

- All proposals for one symbol from the current cycle.
- Their Jev verdicts.
- Current open positions for that symbol.
- Per-agent performance snapshot.
- Market regime context.

### 7.2 Filtering

A proposal is eligible only if:

- `proposal.confidence >= agent_min_confidence`
- `proposal.quality_score >= agent_min_quality`
- `verdict.recommendation != "reject"`
- `verdict.probability >= config.jev_min_probability`
- The agent is enabled and within its daily/weekly trade cap.

### 7.3 Timeframe priority

```python
TIMEFRAME_RANK = {
    "W1": 6, "D1": 5, "H4": 4, "H1": 3, "M15": 2, "M5": 1, "M1": 0,
}
AGENT_RANK = {"swing": 3, "day_trader": 2, "scalper": 1}
```

### 7.4 Conflict algorithm

```python
def select(proposals, open_position, performance):
    eligible = [p for p in proposals if is_eligible(p)]
    if not eligible:
        return None

    # 1. One proposal per symbol; sort by timeframe rank, then agent rank, then score.
    eligible.sort(key=lambda p: (TIMEFRAME_RANK[p.timeframe], AGENT_RANK[p.agent],
                                 p.quality_score, p.confidence), reverse=True)

    winner = eligible[0]

    # 2. If there is an open position:
    if open_position:
        if open_position.direction == winner.direction:
            # Allow a same-direction update only from the same or higher timeframe.
            if TIMEFRAME_RANK[winner.timeframe] < TIMEFRAME_RANK[open_position.timeframe]:
                return None
            return winner
        # Opposite direction: only a clearly stronger higher-timeframe signal may flip.
        if TIMEFRAME_RANK[winner.timeframe] <= TIMEFRAME_RANK[open_position.timeframe]:
            return None
        if winner.quality_score < 75 or winner.jev_probability < 0.70:
            return None
        return winner  # explicit flip; Risk Gate still validates

    # 3. No open position: reject lower-timeframe proposals that conflict with a
    #    higher-timeframe proposal in the same cycle.
    for candidate in eligible[1:]:
        if candidate.direction != winner.direction:
            if TIMEFRAME_RANK[candidate.timeframe] < TIMEFRAME_RANK[winner.timeframe]:
                mark_rejected(candidate, "conflict_with_higher_timeframe")
    return winner
```

### 7.5 Additional rules

- **Scalper block:** if a Day Trader or Swing position is open on the symbol in the opposite direction, the Scalper is rejected regardless of score.
- **Net exposure:** one position per symbol (enforced by the `MULTI` position key and `max_positions_per_symbol`).
- **Tie-breaker:** higher timeframe wins; then higher agent rank; then higher `quality_score`; then higher Jev probability.
- **Override:** the operator can force a lower-timeframe trade only through the manual path, not the autonomous path.
- **Audit:** every rejected proposal is persisted with its rejection reason.

### 7.6 Implemented orchestrator and verification

Implemented in `backend/agents/orchestrator.py` and covered by
`backend/tests/test_agent_orchestrator.py`.

Eligibility checks, in order:

1. `proposal.symbol == context.symbol`.
2. `config.agent_enabled[agent]` is true.
3. `proposal.quality_score >= config.agent_min_quality[agent]`.
4. `proposal.confidence >= config.agent_min_confidence[agent]`.
5. A matching `JevVerdict` exists and its `proposal_id` matches.
6. `verdict.recommendation != "reject"`.
7. `verdict.probability >= config.jev_min_probability`.
8. `usage.trades_today[agent] < config.agent_max_trades_per_day[agent]`.
9. `usage.open_positions[agent] < config.agent_max_concurrent[agent]`.

Selection and conflict rules:

- Sort eligible proposals by timeframe rank, then agent rank, then
  `quality_score`, then `confidence`, then Jev probability (descending).
- Timeframe rank: `W1=6, D1=5, H4=4, H1=3, M15=2, M5=1, M1=0`.
- Agent rank: `swing=3, day_trader=2, scalper=1`.
- With no open position, a lower-timeframe opposite-direction proposal is
  rejected as `conflict_with_higher_timeframe`; other non-winners are audited as
  `lower_priority_same_direction` or `lower_priority`.
- Same-direction open position: the winner must be on the same or a higher
  timeframe, otherwise `lower_timeframe_same_direction`.
- Opposite-direction open position: the winner must be on a higher timeframe,
  `quality_score >= 75`, and Jev probability `>= 0.70`; otherwise it is rejected
  with `opposite_position_not_higher_timeframe` or
  `opposite_position_not_strong_enough`.
- Scalper block: an opposite Day Trader or Swing open position rejects the
  Scalper even with a perfect score (`scalper_blocked_by_higher_timeframe_position`).
- Manual override: `manual_override_proposal_id` selects an otherwise eligible
  lower-timeframe proposal and records `manual_override`; the autonomous path
  never sets this field.
- Every non-selected proposal is returned in `decision.rejected` with its
  `proposal_id`, agent, timeframe, direction, scores, Jev probability, and
  reason list. The persistence layer stores these records.
- `decision_id` is a deterministic SHA-256 prefix of the symbol, selected
  proposal, rejected proposal IDs, open position, and override.

Verification matrix:

| Rule | Test |
|---|---|
| Quality/confidence/Jev filters | `test_no_eligible_proposals_returns_none`, `test_filters_disabled_agent_reject_verdict_and_missing_verdict` |
| Daily and concurrent caps | `test_filters_daily_and_concurrent_caps` |
| Symbol isolation | `test_filters_symbol_mismatch` |
| One winner, two audited rejections | `test_three_eligible_proposals_select_one_and_audit_two` |
| Higher-timeframe conflict | `test_conflicting_lower_timeframe_is_rejected` |
| Quality/confidence/Jev tie-breaks | `test_tie_breaker_uses_quality_confidence_and_jev_probability` |
| Open-position same-direction rules | `test_open_position_same_direction_rules` |
| Open-position opposite-direction rules | `test_open_position_opposite_direction_rules` |
| Scalper block | `test_scalper_is_blocked_by_opposite_higher_timeframe_position` |
| Manual override | `test_manual_override_can_select_a_lower_timeframe` |
| Deterministic decision ID | `test_decision_id_is_deterministic` |

---

## 8. Risk Gate Global

New module: `backend/agents/risk_gate.py`, called **before** `execute_paper_signal()`.

The existing `evaluate_risk()` remains the final per-order check. The new gate adds portfolio-level and agent-level constraints.

### 8.1 Hard limits

| Limit | Default | Behaviour |
|---|---|---|
| Risk per trade | 0.5% equity | Reject/reduce |
| Daily loss | 2% equity | Block new entries; optional flatten |
| Max drawdown from HWM | 8% | Kill switch |
| Max total exposure | 30% equity | Reject/reduce |
| Max correlated exposure | 15% equity | Reject/reduce |
| Max open positions | 3 | Reject |
| Max positions per symbol | 1 | Reject |
| Max daily trades | 12 global | Reject |
| Per-agent daily trades | scalper 8 / day_trader 3 / swing 1 | Reject |
| Max spread | 8 bps | Reject |
| Symbol cooldown | 30 min | Reject (existing execution guard) |
| Kill switch | manual or automatic | Block entries; allow exits |

### 8.2 High-water mark and drawdown

Add table:

```sql
CREATE TABLE IF NOT EXISTS account_equity_snapshots (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    account_id INTEGER NOT NULL,
    equity REAL NOT NULL,
    balance REAL,
    recorded_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_equity_account_time
ON account_equity_snapshots(account_id, recorded_at DESC);
```

- Record equity every cycle (or every N minutes) from `get_broker_account_snapshot()`.
- `high_water_mark = MAX(equity)` for the account.
- `drawdown_pct = (hwm - current_equity) / hwm * 100`.
- If `drawdown_pct >= max_drawdown_from_hwm_pct`:
  - set `config.kill_switch = True` (persist),
  - log an `error` incident,
  - block new entries,
  - do **not** auto-close positions unless `flatten_on_kill_switch` is explicitly enabled.

### 8.3 Correlation and exposure

Config:

```python
correlation_groups: Dict[str, List[str]] = {
    "USD": ["EURUSD", "GBPUSD", "USDJPY", "USDCHF", "XAUUSD"],
    "INDICES": ["US30", "NAS100", "US500", "GER40"],
    "CRYPTO": ["BTCUSD", "ETHUSD"],
}
```

- Compute open risk (or notional) per group.
- Reject/reduce if the new trade would exceed `max_correlated_exposure_pct`.
- v1 uses static groups; phase 2 can compute rolling correlation from bars.

### 8.4 Per-agent budgets

```python
agent_enabled: Dict[str, bool] = {"scalper": True, "day_trader": True, "swing": True}
agent_risk_budget_pct: Dict[str, float] = {"scalper": 0.5, "day_trader": 1.0, "swing": 1.5}
agent_max_trades_per_day: Dict[str, int] = {"scalper": 8, "day_trader": 3, "swing": 1}
agent_max_concurrent: Dict[str, int] = {"scalper": 1, "day_trader": 1, "swing": 1}
```

- Sum of open risk attributed to an agent must stay within its budget.
- If an agent exceeds its budget, only `reduce` or `reject` is allowed.

### 8.5 Kill switch

Triggers:

- Manual operator switch.
- `drawdown_pct >= max_drawdown_from_hwm_pct`.
- Daily loss cap reached.
- Repeated broker/execution incidents (existing incident system).
- Data integrity failure (stale/malformed bars beyond threshold).

Behaviour:

- Block all new entries immediately.
- Allow protective exits and SL/TP management.
- Persist `kill_switch_reason`, `kill_switch_at`, and `kill_switch_actor`.
- Require an explicit operator reset; no automatic reset.

### 8.6 Implemented risk gate and verification

Implemented in `backend/agents/risk_gate.py`; tests live in
`backend/tests/test_agent_risk_gate.py`.

Contracts:

- `EquitySnapshot(equity, balance, recorded_at)` and `EquityTracker` provide
  `record()`, `high_water_mark`, `current_equity`, `drawdown_pct()`, and
  `to_details()`.
- `PositionRisk(symbol, direction, risk_amount, agent, notional)` is the
  exposure input. v1 uses `risk_amount` (open risk), not notional.
- `RiskGateContext` carries `equity`, `equity_history`, `positions`,
  `agent_risk_used`, `trades_today`, `spread_bps`, `daily_loss_pct`, the
  kill-switch inputs, and an optional `kill_switch_sink`.
- `KillSwitchEvent(reason, actor, symbol, details, triggered_at)` is sent to
  the sink when a kill switch is newly triggered.
- `GlobalRiskDecision.details["action"]` is `approve`, `reduce`, `reject`, or
  `exit`. The canonical contract is:
  - approve: `approved=True`, `size_multiplier=1.0`;
  - reduce: `approved=True`, `0 < size_multiplier < 1.0`;
  - reject: `approved=False`, `size_multiplier=0.0`;
  - exit: `approved=True`, `size_multiplier=1.0`, `details["action"]="exit"`.

Defaults, all sourced from `EngineConfig`:

| Field | Default | Risk-gate use |
|---|---:|---|
| `risk_per_trade_pct` | `0.5` | Existing per-order guard; agent budgets override the multi-agent risk request |
| `agent_risk_budget_pct` | scalper `0.5`, day_trader `1.0`, swing `1.5` | Per-agent open-risk budget |
| `agent_max_trades_per_day` | scalper `8`, day_trader `3`, swing `1` | Per-agent daily cap |
| `agent_max_concurrent` | all `1` | Per-agent concurrent-position cap |
| `max_daily_trades` | `12` | Global daily cap |
| `max_open_positions` | `3` | Total open positions |
| `max_positions_per_symbol` | `1` | One net position per symbol |
| `daily_loss_limit_pct` | `2.0` | Automatic kill switch |
| `max_drawdown_from_hwm_pct` | `8.0` | Automatic kill switch |
| `max_total_exposure_pct` | `30.0` | Total open risk / equity |
| `max_correlated_exposure_pct` | `15.0` | Per correlation group |
| `max_spread_bps` | `8.0` | Entry rejection |
| `jev_min_probability` | `0.55` | Entry rejection |
| `cooldown_minutes` | `30` | Existing execution guard, unchanged |
| `kill_switch` | `True` | Safe default; entries stay blocked until explicitly disabled |
| `flatten_on_kill_switch` | `False` | Positions are not auto-closed by v1 |
| `correlation_groups` | USD / INDICES / CRYPTO | Static v1 groups |

Behaviour:

- Required entry data is fail-closed: missing or non-positive equity,
  `positions=None`, or `spread_bps=None` rejects the entry.
- Kill switch triggers on manual/config activation, drawdown, daily loss, data
  integrity failure, or repeated incidents. It blocks entries and permits
  protective exits.
- Newly triggered kill switches set `config.kill_switch=True` and call the
  persistence sink exactly once.
- Exposure and agent-budget overruns reduce the multiplier when some capacity
  remains and reject when none remains.
- Jev `reject`, probability below `jev_min_probability`, and
  `size_multiplier=0` reject. A Jev multiplier below `1.0` is carried into the
  final `size_multiplier`.
- The final risk request is `equity * agent_risk_budget_pct / 100 * jev_multiplier`;
  exposure reductions apply to that request.

Verification matrix:

| Rule | Test |
|---|---|
| HWM/drawdown series | `test_equity_tracker_series_high_water_mark_and_drawdown` |
| Drawdown kill switch and event persistence | `test_drawdown_above_limit_triggers_kill_switch_and_persists_event` |
| Manual/config kill switch and exit allowance | `test_manual_and_automatic_kill_switches_block_entries_but_allow_exits`, `test_config_kill_switch_blocks_without_duplicate_event` |
| Data integrity/repeated incidents | `test_data_integrity_and_repeated_incidents_trigger_automatic_kill_switch` |
| Daily-loss kill switch | `test_daily_loss_limit_triggers_kill_switch` |
| Total exposure reduce/reject | `test_total_exposure_reduces_or_rejects` |
| USD/indices correlation | `test_correlated_usd_exposure_reduces_or_rejects`, `test_correlated_indices_exposure_rejects` |
| Agent budget/caps | `test_agent_budget_reduces_or_rejects`, `test_agent_caps_disabled_agent_and_global_trade_cap` |
| Position limits | `test_position_limits_reject_symbol_and_open_positions` |
| Fail-closed inputs and spread | `test_spread_and_missing_data_fail_closed` |
| Jev reject/reduce | `test_jev_reject_zero_size_and_reduce_size` |
| Healthy approve | `test_healthy_context_approves` |

---

## 9. Execution

Reuse `backend/services/execution_engine.py` with minimal changes.

### 9.1 Order path

1. Orchestrator selects a proposal.
2. Risk Gate approves with `size_multiplier`.
3. Convert to `StrategyAnalysis`.
4. Derive `WatchlistItem` with `timeframe="MULTI"`.
5. Call `execute_paper_signal(config, exec_item, analysis, mark_price, bar_timestamp, bar_snapshot)`.
6. Existing checks run: lifecycle, confidence, stops, daily loss, trades/day, positions, cooldown, paper/cTrader enablement, account readiness, protection sync.
7. The final size is multiplied by `risk.size_multiplier` and the agent's risk budget.

### 9.2 Idempotency and deduplication

- `proposal_id` is deterministic: `sha256(symbol|agent|timeframe|bar_timestamp|direction|entry|stop|target)[:16]`.
- Persist proposals before execution; skip if the same `proposal_id` was already executed.
- `analysis.context["proposal_id"]` is included in the order intent details.
- Existing `clientMsgId` idempotency remains in force for cTrader.

### 9.3 Order type and slippage

- v1: market orders only, reusing `place_market_order`.
- Add a pre-trade spread check; if `spread_bps > max_spread_bps`, reject.
- Record requested vs filled price for slippage metrics.
- Phase 2: limit orders, trailing stops, partial closes.

### 9.4 Implemented engine integration and rollback

Implemented modules:

- `backend/agents/execution_bridge.py` converts a proposal to
  `StrategyAnalysis` while keeping the agent's real timeframe and creates the
  derived `WatchlistItem(timeframe="MULTI", strategy="multi_agent")`.
- `backend/agents/runtime.py` runs enabled agents against one async
  multi-timeframe snapshot, evaluates Jev, calls the Orchestrator and Risk
  Gate, and persists proposals/decisions.
- `backend/services/engine.py::_scan_multi_agent_item` is the opt-in branch.
  It is selected only when a watchlist row has `strategy="multi_agent"` and
  `EngineConfig.multi_agent_enabled=true`. Multi-agent v1 requires the cTrader
  venue; Alpaca rows are deferred without broker mutation.

Engine behaviour:

- Bar state uses `SYMBOL|MULTI`, not the agent's real timeframe. The analysis
  keeps `M1/M5/...`; only the execution/tracking row uses `MULTI`.
- The branch validates the trigger frame with the existing market-frame
  validator and freshness recorder before running agents.
- Equity comes from the verified broker account snapshot when available. In
  paper-only mode it falls back to `paper_starting_equity_amount`; when
  `ctrader_autotrade=true` and broker equity is unavailable, the Risk Gate
  fails closed.
- Open local positions are converted to `PositionRisk` from
  `abs(entry-stop) * quantity * cash_per_price_unit_per_lot`. This keeps the
  global position, symbol, and exposure checks active.
- `params.spread_bps` on the watchlist row supplies the pre-trade spread. If it
  is absent, the Risk Gate rejects with `spread_unavailable`; no spread is
  invented. Broker quote wiring is the remaining integration item for demo
  validation.
- The execution config uses the selected agent's `agent_risk_budget_pct` as
  `risk_per_trade_pct`, then passes `risk.size_multiplier` as
  `quantity_multiplier` to `execute_paper_signal`. Existing lot-size overrides
  still win, and the normal per-order `evaluate_risk` guard remains the final
  check.
- Deduplication is database-backed: `agent_proposals.proposal_id` is unique,
  and the upsert preserves `executed`/`closed` status. A repeated cycle returns
  `summary="duplicate_proposal"` with no analysis and therefore no execution.
- Existing guards remain in the path: lifecycle, confidence, stops, daily
  loss/trade count, positions, cooldown, paper/cTrader enablement, account
  readiness, protection sync, and reconciliation all still run through
  `execute_paper_signal`.

Rollback procedure (executable):

1. Set `multi_agent_enabled=false` in the engine config (or via the config
   API when Phase 8 lands) and save it. The branch then logs
   `multi_agent_disabled` once and returns without calling agents, Risk Gate,
   or execution.
2. Before disabling, flatten any open `MULTI` tracking position or let its
   broker SL/TP close it. Disabled multi-agent rows do not start new cycles.
3. Disable or remove the `strategy="multi_agent"` watchlist rows. Existing
   single-strategy rows keep their own timeframe and continue unchanged.
4. Restart or wake the engine. Rollback does not migrate or delete agent
   tables; proposals, decisions, equity snapshots, and performance history
   remain available for audit.
5. To re-enable, restore `multi_agent_enabled=true`, keep one
   `strategy="multi_agent"` row per symbol, and set `params.spread_bps` from
   the broker quote before enabling auto-trade.

Verification:

- `backend/tests/test_agent_execution_bridge.py`: real-timeframe analysis,
  `MULTI` watch row, size multiplier, and agent-budget cap.
- `backend/tests/test_agent_runtime.py`: first cycle selects/approves, and a
  second cycle with an executed proposal is deduplicated.
- `backend/tests/test_agent_engine_integration.py`: engine branch, async
  snapshot, `SYMBOL|MULTI` bar state, execution contract, agent budget, and
  same-bar no-op.
- Existing focused guards: `test_confluence_shadow_integration.py`,
  `test_engine_intents.py`, and the agent suites.

---

## 10. Monitoring and feedback

### 10.1 New tables

```sql
CREATE TABLE IF NOT EXISTS agent_proposals (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    proposal_id TEXT NOT NULL UNIQUE,
    created_at TEXT NOT NULL,
    symbol TEXT NOT NULL,
    agent TEXT NOT NULL,
    timeframe TEXT NOT NULL,
    direction TEXT NOT NULL,
    entry REAL NOT NULL,
    stop_loss REAL NOT NULL,
    take_profit REAL NOT NULL,
    rr REAL NOT NULL,
    confidence REAL NOT NULL,
    quality_score REAL NOT NULL,
    jev_probability REAL,
    jev_confidence REAL,
    jev_source TEXT,
    features_json TEXT NOT NULL,
    context_json TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'proposed',
    rejection_reason TEXT
);

CREATE TABLE IF NOT EXISTS agent_decisions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    created_at TEXT NOT NULL,
    symbol TEXT NOT NULL,
    selected_proposal_id TEXT,
    action TEXT NOT NULL,
    size_multiplier REAL NOT NULL DEFAULT 1.0,
    reasons_json TEXT NOT NULL,
    risk_json TEXT NOT NULL,
    execution_intent_id INTEGER
);

CREATE TABLE IF NOT EXISTS agent_performance_daily (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    day TEXT NOT NULL,
    agent TEXT NOT NULL,
    trades INTEGER NOT NULL DEFAULT 0,
    wins INTEGER NOT NULL DEFAULT 0,
    losses INTEGER NOT NULL DEFAULT 0,
    win_rate REAL NOT NULL DEFAULT 0,
    gross_profit_r REAL NOT NULL DEFAULT 0,
    gross_loss_r REAL NOT NULL DEFAULT 0,
    expectancy_r REAL NOT NULL DEFAULT 0,
    profit_factor REAL NOT NULL DEFAULT 0,
    max_drawdown_r REAL NOT NULL DEFAULT 0,
    avg_hold_minutes REAL NOT NULL DEFAULT 0,
    slippage_bps REAL NOT NULL DEFAULT 0,
    brier_score REAL,
    updated_at TEXT NOT NULL,
    UNIQUE(day, agent)
);
```

### 10.2 Metrics

Per agent:

- trades, wins, losses
- win rate
- expectancy in R
- profit factor
- max drawdown in R
- average hold time
- slippage in bps
- rejection rate by reason
- Jev calibration (Brier score)
- performance by session and regime

Global:

- net exposure
- drawdown from HWM
- daily loss
- correlation concentration
- kill-switch history

### 10.3 Edge degradation

Rolling window of the last 20 closed trades per agent:

- `expectancy_r < 0` and `trades >= 20` → `size_multiplier = 0.5`, warning incident.
- `expectancy_r < -0.2` and `trades >= 20` → disable agent, error incident.
- Recovery: 10 consecutive positive-expectancy trades or operator override.

### 10.4 Feedback into decisions

- Orchestrator multiplies `quality_score` by `performance_multiplier` (0.5–1.0).
- Jev deterministic coefficients are recalibrated from stored outcomes.
- The Jev layer is advisory only until it beats the deterministic Brier score.

### 10.5 Implemented persistence, metrics, and degradation

Storage:

- `backend/storage/db.py::init_db()` creates `agent_proposals`,
  `agent_decisions`, `agent_performance_daily`, and
  `account_equity_snapshots`, with indices for symbol/agent/status/time and
  equity account/time queries.
- `backend/storage/agent_repositories.py` implements:
  - `create_agent_proposal`, `get_agent_proposal`,
    `list_agent_proposals`, `update_agent_proposal_status`;
  - `create_agent_decision`, `list_agent_decisions`;
  - `record_equity_snapshot`, `list_equity_snapshots`,
    `get_high_water_mark`;
  - `upsert_agent_performance`, `get_agent_performance`.
- Proposal uniqueness is enforced by `agent_proposals.proposal_id UNIQUE`;
  re-inserting the same proposal updates status/rejection metadata instead of
  creating a duplicate.
- Performance uniqueness is enforced by
  `agent_performance_daily(day, agent)` and upserts replace the day's metrics.

Metrics (`backend/agents/performance.py`):

- `AgentTradeResult` is one closed trade: `pnl_r`, open/close timestamps,
  optional `slippage_bps`, optional `jev_probability`, optional explicit `win`.
- `compute_agent_metrics()` returns trades, wins, losses, win rate, gross
  profit/loss in R, expectancy R, profit factor, max drawdown R, average hold
  minutes, average slippage bps, and Brier score.
- Formulas:
  - win rate = wins / trades;
  - expectancy R = sum(pnl_r) / trades;
  - profit factor = gross profit R / gross loss R (undefined/`None` when there
    are no losses);
  - max drawdown R = maximum peak-to-trough of the cumulative R curve starting
    at zero;
  - Brier score = mean((jev_probability - outcome)^2), outcome `1` for a win
    and `0` otherwise; `None` when no probabilities exist.
- Rejection rate by reason is available from `agent_proposals.status` and
  `rejection_reason`; session/regime breakdowns remain future work.

Edge degradation (`evaluate_edge_degradation()`):

- Uses the last 20 closed trades (`window=20`).
- Fewer than 20 trades → `ok`, `insufficient_sample`.
- `expectancy_r < 0` with at least 20 trades → `reduce`,
  `size_multiplier=0.5`, `quality_multiplier=0.5`.
- `expectancy_r < -0.2` with at least 20 trades → `disable`,
  `size_multiplier=0.0`, `quality_multiplier=0.0`.
- Recovery: 10 consecutive positive-R trades while disabled, or an explicit
  `operator_override`, returns `recover` with multiplier `1.0`.
- `apply_quality_feedback()` multiplies proposal quality by
  `quality_multiplier`, clamped to `[0, 100]`.
- `EdgeFeedback.jev_advisory_only` is true until the agent has at least 50
  closed trades and a Brier score; this is the Jev feedback gate.
- The returned `EdgeFeedback` is the Orchestrator feedback object; the stored
  Brier score and trade count are the Jev feedback inputs.

Verification:

- `backend/tests/test_agent_persistence.py`: schema/index creation, proposal
  create/read/update/unique/filter, decision persistence, equity HWM, and
  performance upsert/read.
- `backend/tests/test_agent_performance.py`: known-trade metrics, empty/undefined
  values, 19/20-trade thresholds, reduce/disable, recovery streak, operator
  override, quality multiplier, Brier, and Jev advisory threshold.

---

## 11. Storage and repositories

Add to `backend/storage/db.py` (`init_db`) and `backend/storage/repositories.py`:

- `create_agent_proposal(proposal, verdict, status, rejection_reason)`
- `get_agent_proposal(proposal_id)`
- `list_agent_proposals(symbol=None, agent=None, limit=100)`
- `create_agent_decision(decision, risk, execution_intent_id=None)`
- `upsert_agent_performance(day, agent, metrics)`
- `get_agent_performance(agent=None, days=30)`
- `record_equity_snapshot(account_id, equity, balance)`
- `get_high_water_mark(account_id)`
- `get_open_risk_by_agent()`
- `get_open_risk_by_correlation_group()`

All writes must handle `SQLiteBusyError` consistently with the existing runtime: never lose an audit record silently; log an incident and keep the execution decision conservative.

---

## 12. Configuration

### 12.1 `EngineConfig` additions

```python
multi_agent_enabled: bool = False
agent_enabled: Dict[str, bool] = {"scalper": True, "day_trader": True, "swing": True}
agent_min_quality: Dict[str, float] = {"scalper": 65, "day_trader": 60, "swing": 55}
agent_min_confidence: Dict[str, float] = {"scalper": 0.60, "day_trader": 0.55, "swing": 0.50}
agent_risk_budget_pct: Dict[str, float] = {"scalper": 0.5, "day_trader": 1.0, "swing": 1.5}
agent_max_trades_per_day: Dict[str, int] = {"scalper": 8, "day_trader": 3, "swing": 1}
agent_max_concurrent: Dict[str, int] = {"scalper": 1, "day_trader": 1, "swing": 1}
jev_mode: Literal["deterministic", "hybrid", "llm"] = "deterministic"
jev_min_probability: float = 0.55
max_drawdown_from_hwm_pct: float = 8.0
max_total_exposure_pct: float = 30.0
max_correlated_exposure_pct: float = 15.0
max_spread_bps: float = 8.0
correlation_groups: Dict[str, List[str]] = {...}
flatten_on_kill_switch: bool = False
```

Backward compatibility: Pydantic defaults apply when loading older persisted configs.

### 12.2 Environment

```env
AGENT_MULTI_ENABLED=0
AGENT_JEV_MODE=deterministic
OPENROUTER_API_KEY=
OPENROUTER_BASE_URL=https://openrouter.ai/api
OPENROUTER_MODEL=typesafe/jev-1.14
OPENROUTER_DECISIONS_PATH=/alpha/decisions
OPENROUTER_TIMEOUT_SEC=8
OPENROUTER_MAX_CALLS_PER_MIN=20
AGENT_JEV_LLM_MIN_QUALITY=55
AGENT_JEV_LLM_MIN_CONFIDENCE=0.45
```

Secrets: use the existing Windows Credential Manager path where possible; environment variables are the CI/non-Windows fallback. Never log the key.

---

## 13. API surface

Add to `backend/api/router.py`:

| Method | Path | Purpose |
|---|---|---|
| `GET` | `/api/agents/status` | Enabled agents, Jev mode, last cycle, performance summary |
| `GET` | `/api/agents/proposals` | Recent proposals with verdicts and rejection reasons |
| `GET` | `/api/agents/performance` | Per-agent metrics for N days |
| `POST` | `/api/agents/run-once` | Run one multi-agent analysis cycle without execution unless explicitly enabled |
| `GET` | `/api/agents/config` | Current multi-agent config |
| `PUT` | `/api/agents/config` | Update enablement, thresholds, risk budgets |
| `POST` | `/api/agents/{agent}/enable` | Enable/disable one agent |

All mutating endpoints must respect the existing API-key guard and audit logging.

### 13.1 UI (phase 8, implemented)

The Trade workspace renders `frontend/src/components/AgentsPanel.tsx`
immediately below the market context panel. It polls
`GET /api/agents/status` every 10 seconds and shows:

- three agent cards (enabled state, quality/confidence thresholds, risk budget,
  last proposal, win rate, expectancy, trade count)
- the selected proposal with entry/SL/TP, R:R, quality, confidence, Jev source
  and probability
- rejected proposals with their reasons from the latest decision
- Risk Gate state (approval, size multiplier, action, kill switch, open
  `MULTI` positions, Jev minimum probability)
- `Enable` for multi-agent mode, per-agent on/off toggles, and a `Dry cycle`
  button that calls `run-once` with `execute=false`

The panel never places an order directly. Execution remains in the engine and
only happens through `run-once` with `execute=true` or the normal engine loop.

### 13.2 API examples

All mutating endpoints accept the optional `x-api-key` header. When
`TRADEAGENT_API_KEY` is set in the backend environment, the header is required
and a missing/wrong key returns HTTP 401. When the variable is empty (local
paper/demo default), the guard is dormant.

Status:

```http
GET /api/agents/status
```

```json
{
  "enabled": true,
  "kill_switch": false,
  "jev_mode": "hybrid",
  "jev_min_probability": 0.55,
  "agents": [
    {
      "key": "scalper",
      "enabled": true,
      "min_quality": 65.0,
      "min_confidence": 0.6,
      "risk_budget_pct": 0.5,
      "max_trades_per_day": 4,
      "max_concurrent": 1
    }
  ],
  "last_cycle": {
    "decision_id": "dec_abc",
    "selected_proposal_id": "prop_123",
    "action": "approve",
    "size_multiplier": 0.5,
    "reasons": {"rejected": []},
    "risk": {"approved": true, "details": {"action": "reduce"}}
  },
  "recent_proposals": [],
  "performance": [],
  "performance_summary": {},
  "open_positions": [],
  "counts": {"proposals": 0, "decisions": 1, "open_positions": 0}
}
```

Recent proposals (enriched with `jev` and the matching `decision`):

```http
GET /api/agents/proposals?symbol=XAUUSD&agent=scalper&limit=20
```

```json
{
  "proposals": [
    {
      "proposal_id": "prop_123",
      "symbol": "XAUUSD",
      "agent": "scalper",
      "timeframe": "M1",
      "direction": "long",
      "entry": 2400.0,
      "stop_loss": 2395.0,
      "take_profit": 2410.0,
      "status": "selected",
      "rejection_reason": null,
      "jev": {"probability": 0.62, "confidence": 0.24, "source": "deterministic"},
      "decision": {"decision_id": "dec_abc", "action": "approve"}
    }
  ],
  "count": 1,
  "latest_decision": {"decision_id": "dec_abc", "action": "approve"}
}
```

Performance:

```http
GET /api/agents/performance?agent=scalper&days=30
```

```json
{
  "agent": "scalper",
  "days": 30,
  "rows": [],
  "count": 0
}
```

Config update:

```http
PUT /api/agents/config
Content-Type: application/json
x-api-key: <optional TRADEAGENT_API_KEY>
```

```json
{
  "multi_agent_enabled": true,
  "jev_mode": "deterministic",
  "agent_enabled": {"scalper": false, "day_trader": true, "swing": true},
  "agent_risk_budget_pct": {"scalper": 0.5, "day_trader": 1.0, "swing": 1.5}
}
```

The response is the same shape as `GET /api/agents/config` and includes the
normalized `agents` array plus the raw maps. Disabling multi-agent while an open
`MULTI` position exists returns HTTP 409; flatten first.

Enable one agent:

```http
POST /api/agents/scalper/enable
Content-Type: application/json
x-api-key: <optional TRADEAGENT_API_KEY>
```

```json
{"enabled": true}
```

```json
{
  "ok": true,
  "agent": "scalper",
  "enabled": true,
  "config": {"multi_agent_enabled": true, "agent_enabled": {"scalper": true}}
}
```

Run one cycle:

```http
POST /api/agents/run-once
Content-Type: application/json
x-api-key: <optional TRADEAGENT_API_KEY>
```

```json
{"symbol": "XAUUSD", "execute": false}
```

`execute=false` runs agents, Jev, the Orchestrator, and the Risk Gate and
persists proposals/decisions without calling the execution engine. The response
contains `{"ok": true, "execute": false, "symbol": "XAUUSD", "result": {...}}`.
`execute=true` calls the same guarded engine branch used by the loop and returns
`processed`, `action_taken`, and `latest_decision`.

Contract tests live in `backend/tests/test_agent_api.py`; the panel is verified
with `npm --prefix frontend run build`.

---

## 14. Engine integration

### 14.1 Branch in `_scan_item`

```python
if item.strategy == "multi_agent":
    return await self._scan_multi_agent(config, item, bar_state)
```

`_scan_multi_agent`:

1. Build the timeframe snapshot with `get_bars` for each agent's timeframes (cached).
2. Call `run_multi_agent_symbol(config, item, snapshot)`.
3. Persist proposals, verdicts, decision, risk.
4. If no selected proposal: update bar state, return `(True, False)`.
5. If selected: convert to `StrategyAnalysis`, derive `exec_item`, call `execute_paper_signal`.
6. Update bar state key `f"{symbol}|MULTI"` to the max last-bar timestamp across the snapshot.
7. Return `(True, result.action_taken)`.

### 14.2 W1 support

- `backend/adapters/ctrader.py`: add `"W1"` to `_get_real_bars` whitelist.
- `backend/ctrader_client.py`: add `W1` to `_trendbar_lookback_minutes` (`10080` minutes per week).
- If the broker rejects W1, aggregate W1 from D1 bars as a fallback and record the source in `analysis.context`.

### 14.3 Concurrency and blocking

`get_bars` is synchronous. In the async engine, wrap multi-timeframe fetches in `asyncio.to_thread` (or a bounded executor) so the event loop is not blocked by cTrader round-trips. Add a per-symbol timeout and degrade gracefully: if a higher timeframe is unavailable, the Swing agent returns no proposal; lower-timeframe agents may still run.

### 14.4 Bar-state and deduplication

- Key: `symbol|MULTI`.
- Value: max last-bar timestamp across all agent timeframes.
- If unchanged, skip analysis but still mark/sync existing positions.
- Proposal deduplication by deterministic `proposal_id` and `status`.

### 14.5 Existing modes

Single-strategy watchlist rows (`sma_cross`, `rsi_reversal`, `breakout`) continue to work unchanged. Multi-agent is opt-in per row and globally disabled by default.

---

## 15. File-by-file work breakdown

### New files

| File | Contents |
|---|---|
| `backend/domain/agent_models.py` | Pydantic contracts |
| `backend/agents/__init__.py` | Package |
| `backend/agents/base.py` | `BaseAgent` protocol, shared validation |
| `backend/agents/features.py` | Feature engine and ICT primitives |
| `backend/agents/scalper.py` | Scalper agent |
| `backend/agents/day_trader.py` | Day Trader agent |
| `backend/agents/swing.py` | Swing agent |
| `backend/agents/jev.py` | Deterministic scorer and hybrid composition |
| `backend/agents/jev_llm.py` | OpenRouter Jev Decisions API client, typed parsing, cache, circuit breaker |
| `backend/agents/orchestrator.py` | Conflict resolution and selection |
| `backend/agents/risk_gate.py` | Global risk pre-gate |
| `backend/agents/runtime.py` | `run_multi_agent_symbol()` and conversion to execution |
| `backend/agents/monitoring.py` | Metrics, performance, edge degradation |
| `backend/tests/test_agent_features.py` | Feature unit tests |
| `backend/tests/test_agent_scalper.py` | Scalper tests |
| `backend/tests/test_agent_day_trader.py` | Day Trader tests |
| `backend/tests/test_agent_swing.py` | Swing tests |
| `backend/tests/test_agent_jev.py` | Deterministic scorer + hybrid/fallback tests |
| `backend/tests/test_agent_jev_llm.py` | Jev Decisions API client tests |
| `backend/tests/test_agent_orchestrator.py` | Conflict matrix tests |
| `backend/tests/test_agent_risk_gate.py` | HWM, exposure, budgets |
| `backend/tests/test_agent_runtime_integration.py` | Engine integration, one-order rule |
| `backend/tests/test_agent_api.py` | API endpoints |

### Modified files

| File | Change |
|---|---|
| `backend/domain/models.py` | Add multi-agent fields to `EngineConfig` |
| `backend/services/engine.py` | Multi-agent branch, bar-state, execution handoff |
| `backend/services/risk_engine.py` | Optional delegation to global pre-gate |
| `backend/services/execution_engine.py` | Apply `size_multiplier`; record proposal id |
| `backend/adapters/ctrader.py` | W1 support |
| `backend/ctrader_client.py` | W1 lookback |
| `backend/storage/db.py` | New tables and indexes |
| `backend/storage/repositories.py` | New repository functions |
| `backend/api/router.py` | New endpoints |
| `backend/.env.example` | New environment variables |
| `docs/ARCHITECTURE.md` | Document the multi-agent mode |
| `docs/TRADEAGENT_ROADMAP.md` | Add phases and evidence |

---

## 16. Test plan

### 16.1 Unit tests

- **Features:** doji, wick ratios, sweep, structure, BOS/CHOCH, FVG, OB, premium/discount, Po3 state machine on synthetic frames.
- **Agents:** deterministic output on fixtures; no-trade on flat/illiquid; SL/TP validity; RR constraints; session filters.
- **Jev deterministic:** monotonicity, threshold behaviour, size multiplier, calibration table.
- **Jev Decisions API:** typed Choice/Score/Noul parsing, price-free state, code-owned downgrades, timeout fallback, retry policy, circuit breaker, cache, cost cap, no secret leakage.
- **Orchestrator:** full conflict matrix (same/opposite direction, higher/lower timeframe, open position, tie-breakers).
- **Risk Gate:** HWM drawdown, total exposure, correlation cap, per-agent budget, daily caps, kill switch.
- **Deduplication:** same `proposal_id` never executes twice.

### 16.2 Integration tests

- Mock `get_bars` with a multi-timeframe fixture.
- Mock `execute_paper_signal` and assert exactly one call per symbol per cycle.
- Assert proposals/decisions/audit rows are persisted.
- Assert no execution when the Risk Gate rejects.
- Assert kill switch blocks entries but allows protective exits.
- Assert existing single-strategy rows are unaffected.

### 16.3 Replay/backtest

- Build a replay harness that feeds historical bars through the same agents, Jev, orchestrator, and risk gate.
- Report per-agent and combined metrics: trades, win rate, expectancy R, profit factor, max DD, exposure.
- Compare against the current single-strategy baseline.
- Use walk-forward splits; never tune on the test window.

#### 16.3.1 Implemented walk-forward harness (2026-11-09)

`backend/agents/walk_forward.py` now provides:

- `replay_agent_walk_forward()`: one agent per run, expanding train history and non-overlapping forward test folds.
- `_resolve_signal()`: resolves proposals only against completed bars strictly after the signal bar; a same-bar stop/target touch is scored as a stop.
- Baseline comparison against `sma_cross` on the agent's primary timeframe and the same test folds.
- Per-fold and aggregate metrics: proposals, resolved, unresolved, trades, win rate, expectancy R, profit factor, max drawdown R, and deltas versus baseline.

The reproducible offline harness is:

```powershell
python scripts\replay_multi_agent_walk_forward.py
```

It writes `docs/research/multi_agent_walk_forward.json`. The current dataset is the deterministic test-fixture set, **not broker historical data**. The scalper fixture deliberately adds target-reaching follow-through so outcome resolution is exercised; it is a regression/plumbing check, not evidence of live edge.

| Agent | Proposals | Resolved | Unresolved | Win rate | Expectancy R | Profit factor | Max DD R | Baseline expectancy R | Δ expectancy R |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| Scalper (M1) | 5 | 5 | 0 | 1.000 | 1.500 | n/a (no losses) | 0.0 | 0.636 | +0.864 |
| Day Trader (M15) | 10 | 4 | 6 | 0.000 | -1.000 | 0.000 | 4.0 | -1.000 | 0.000 |
| Swing (H4) | 30 | 19 | 11 | 0.474 | 1.368 | 3.600 | 10.0 | 1.182 | +0.187 |

Baseline aggregate: Scalper 11 trades / 0.636 R expectancy; Day Trader 15 trades / -1.000 R; Swing 11 trades / 1.182 R. Results are gross R: spread, commission, slippage and swap are not modeled. Unresolved trades are reported separately and excluded from expectancy. The harness is reproducible: `backend/tests/test_agent_walk_forward.py` runs each agent twice and asserts identical metrics, baseline and fold boundaries.

### 16.4 Demo validation

- Run with `multi_agent_enabled=true`, `paper_autotrade=true`, `ctrader_autotrade=false` first.
- Then enable cTrader auto-trade on the demo account only.
- Verify: one position per symbol, correct SL/TP, audit trail, no duplicate orders, kill switch works.
- Live remains blocked until the operator explicitly arms it and the existing Live guard passes.

### 16.5 Regression

- `python -m pytest backend/tests -q` must pass.
- `npm --prefix frontend run build` must pass after UI changes.
- No new warnings in the engine loop.

---

## 17. Phases and acceptance criteria

### Phase 0 — Foundations (1–2 days)

- `agent_models.py` contracts.
- W1 support in adapter/client.
- Multi-timeframe snapshot helper with caching.
- Feature engine + unit tests.
- **Acceptance:** features pass fixtures; W1 bars load on demo; no runtime behaviour change.

### Phase 1 — Agents (3–5 days)

- Scalper, Day Trader, Swing.
- Deterministic proposals with entry/SL/TP.
- Replay harness and baseline metrics.
- **Acceptance:** each agent emits valid proposals on known setups and `no_trade` otherwise; replay metrics are reproducible.

### Phase 2 — Jev (2–3 days)

- Deterministic scorer.
- OpenRouter Jev Decisions API client, typed questions/answers, timeout, cache, circuit breaker.
- Calibration storage.
- **Acceptance:** deterministic verdict is stable; Jev failure always falls back; no secret leakage; Brier score tracked.

### Phase 3 — Orchestrator (2 days)

- Conflict rules and selection.
- Rejection audit.
- **Acceptance:** full conflict matrix passes; at most one proposal per symbol per cycle.

### Phase 4 — Risk Gate (2–3 days)

- HWM/drawdown, total/correlated exposure, per-agent budgets, kill switch.
- Equity snapshots.
- **Acceptance:** every hard limit has a test; kill switch blocks entries and persists state.

### Phase 5 — Engine integration (2–3 days)

- `multi_agent` branch.
- Execution handoff, deduplication, bar state.
- **Acceptance:** end-to-end paper cycle with mocks; exactly one order; existing modes unaffected.

### Phase 6 — Monitoring and UI (2–3 days)

- Metrics, performance tables, API, Trade panel.
- **Acceptance:** per-agent P&L and edge degradation visible; API returns consistent data.

### Phase 7 — Demo validation (≈1 week)

- Paper, then demo cTrader.
- Compare live-demo results with replay.
- **Acceptance:** no duplicate orders, correct protection, drawdown within limits, operator sign-off.

---

## 18. Risks and mitigations

| Risk | Mitigation |
|---|---|
| Overfitting agent rules | Walk-forward validation, out-of-sample windows, minimum sample sizes |
| Jev latency or invalid judgment | Deterministic-first, typed Choice/Score/Noul parsing, timeout, circuit breaker, code-owned downgrades, advisory-only mode |
| cTrader rate limits | Cache bars, throttle requests, batch per symbol, degrade gracefully |
| Duplicate orders | Deterministic `proposal_id`, unique DB constraint, existing `clientMsgId` idempotency |
| Stale/malformed data | Existing freshness/validation gates; agents return `no_trade` |
| Correlated exposure | Static groups in v1, rolling correlation in v2, hard cap |
| Kill switch too aggressive | Configurable threshold, explicit operator reset, protective exits allowed |
| Scope creep | v1 excludes trailing/partials/limit orders and Alpaca |
| Silent audit loss | Treat `SQLiteBusyError` conservatively; log incident; never execute without a durable decision record |

---

## 19. Open questions

1. Which symbols and sessions should each agent trade by default?
2. What risk per trade and daily loss limits do you want for the demo phase?
3. ~~Which OpenRouter model should be the default?~~ Resolved: pin
   `typesafe/jev-1.14`; `~typesafe/jev-latest` is an explicit opt-in to version
   drift. `typesafe/jev-router` is not the decision model.
4. Should news/event lockout be part of the Risk Gate in v1?
5. Do you want the UI panel in phase 6, or API-only first?
6. Should the Swing agent use W1 directly or D1/W1 aggregation?

---

## 20. Definition of done

The multi-agent system is considered complete when:

- All three agents produce deterministic, validated proposals.
- Jev deterministic scoring is calibrated and the optional Jev Decisions API layer is safe, price-free, and fallback-only when unavailable.
- The orchestrator resolves conflicts with tested rules.
- The Risk Gate enforces every hard limit and the kill switch.
- Execution is idempotent and one-position-per-symbol is guaranteed.
- Per-agent performance is stored and fed back.
- The full backend test suite passes.
- Demo cTrader validation shows no duplicate orders and correct protection.
- Documentation and roadmap evidence are updated.
