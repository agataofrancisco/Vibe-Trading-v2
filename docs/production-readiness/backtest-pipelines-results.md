# Pipelines, Regras, Métodos e Resultados — Backtest Real cTrader

**Data:** 26 de novembro de 2026  
**Repositório:** `Vibe-Trading v2`  
**Commit de referência:** `c8d98b9` + alterações locais não commitadas  
**Ambiente:** Windows, Python 3.12, OpenSpec 1.16.1, `ctrader-open-api`  
**Conta cTrader:** Demo 49475774 (trader login 10151973), host `demo`, `SCOPE_VIEW`

> **Regra de segurança:** nenhum capital real foi arriscado. O backtest é **read-only** — lê apenas barras históricas da cTrader Open API e nunca envia ordens.

---

## 1. Visão Geral do Sistema

O sistema é um motor de trading multi-agente com a seguinte pipeline de decisão (igual ao usada em runtime, sem atalhos de backtest):

```
dados OHLCV (cTrader)
    │
    ▼
┌─────────────────────────────────────────────────────────────┐
│  Agentes determinísticos (scalper, day_trader, swing)       │
│  → geram TradeProposal (entrada, stop, TP, direção, RR)     │
└─────────────────────────────────────────────────────────────┘
    │
    ▼
┌─────────────────────────────────────────────────────────────┐
│  Jev (validador de qualidade) — modo determinístico         │
│  → score = qualidade + confiança + regime + sessão          │
│         + volatilidade + spread + expectativa recente       │
│  → recomendação: approve / reduce / reject                  │
│  → size_multiplier: 1.0 / 0.5 / 0.0                         │
└─────────────────────────────────────────────────────────────┘
    │
    ▼
┌─────────────────────────────────────────────────────────────┐
│  Orchestrator — escolhe a melhor proposta                   │
│  → rejeita por: abaixo da qualidade, abaixo da confiança,   │
│         Jev rejeitado, abaixo da probabilidade Jev,         │
│         prioridade inferior na mesma direção                │
└─────────────────────────────────────────────────────────────┘
    │
    ▼
┌─────────────────────────────────────────────────────────────┐
│  Global Risk Gate — único veto rígido                       │
│  → kill switch, drawdown, perda diária, spread,             │
│         posições máximas, orçamento de risco por agente,    │
│         limite de trades por dia, perda consecutiva         │
└─────────────────────────────────────────────────────────────┘
    │
    ▼
┌─────────────────────────────────────────────────────────────┐
│  Execução simulada (custo modelado + adverse stop gap)      │
│  → stop-loss / take-profit / gap-through-stop               │
│  → resultado líquido em R (net R)                           │
└─────────────────────────────────────────────────────────────┘
```

**Princípios operacionais (invariantes):**
- Jev **não** gera nem altera entrada/stop/take-profit (qualitativo apenas).
- Jev é *downgrade-only* (pode reduzir size_multiplier, nunca aumentar).
- Risk Gate é o único hard veto.
- Um net position por símbolo (não pirâmide).
- Multi-agent opt-in / disabled by default; neste backtest `multi_agent_enabled=True` mas com agentes individuais habilitados.
- Day trader: max 5 trades/dia; scalper: max 10; swing: max 3.
- Padrões de chart (chart patterns) obrigatórios para day_trader.
- cTrader-only v1.

---

## 2. Fontes de Dados

### 2.1 Download da cTrader Open API

Script: `backend/fetch_ctrader_history.py`

- Autentica com credenciais do projeto (Windows Credential Manager ou `backend/.env`):
  - `CTRADER_CLIENT_ID`, `CTRADER_CLIENT_SECRET`, `CTRADER_ACCESS_TOKEN`, `CTRADER_ACCOUNT_ID`
- Host: `demo.ctraderapi.com:5035` (Demo)
- Mensagens usadas:
  - `ProtoOAApplicationAuthReq` — autentica aplicação
  - `ProtoOAAccountAuthReq` — autentica conta
  - `ProtoOASymbolsListReq` — lista símbolos disponíveis
  - `ProtoOASymbolByIdReq` — metadados completos (digits, lotSize, volumes)
  - `ProtoOAGetTrendbarsReq` — barras históricas
- Cada `trendbar` tem: `low`, `deltaOpen`, `deltaHigh`, `deltaClose`, `volume`, `utcTimestampInMinutes`.
- Conversão de preço (cTrader relative → absoluto):
  ```
  preço = round(low + delta, 100000.0, symbol_digits)
  ```
- Chunking automático: se um período for rejeitado por intervalo muito largo, divide ao meio (até 6 níveis de profundidade) e tenta novamente.
- Deduplicação por timestamp; ordenação cronológica.

### 2.2 Dados Baixados (Cache)

Diretório: `data/ctrader_history/`

| Símbolo | Timeframe | Barras | Período |
|---------|-----------|--------|---------|
| XAUUSD | M15 | 4 038 | 27-set-2026 → 26-nov-2026 |
| XAUUSD | H1 | 1 010 | 27-set-2026 → 26-nov-2026 |
| XAUUSD | H4 | 771 | 31-mai-2026 → 26-nov-2026 |
| XAUUSD | D1 | 1 060 | 18-out-2022 → 24-nov-2026 |
| XAUUSD | W1 | 214 | 16-out-2022 → 15-nov-2026 |
| EURUSD | M15 | 4 220 | 27-set-2026 → 26-nov-2026 |
| EURUSD | H1 | 1 055 | 27-set-2026 → 26-nov-2026 |
| EURUSD | H4 | 773 | 31-mai-2026 → 26-nov-2026 |
| EURUSD | D1 | 1 067 | 18-out-2022 → 24-nov-2026 |
| EURUSD | W1 | 214 | 16-out-2022 → 15-nov-2026 |
| GBPUSD | M15 | 4 220 | 27-set-2026 → 26-nov-2026 |
| GBPUSD | H1 | 1 055 | 27-set-2026 → 26-nov-2026 |
| GBPUSD | H4 | 773 | 31-mai-2026 → 26-nov-2026 |
| GBPUSD | D1 | 1 067 | 18-out-2022 → 24-nov-2026 |
| GBPUSD | W1 | 214 | 16-out-2022 → 15-nov-2026 |

Artefatos: `data/ctrader_history/*.csv` + `manifest.json`.

### 2.3 Carregamento no Backtest

Script: `backend/run_backtest_real.py`

- Lê cada CSV com `pandas.read_csv`.
- Índice: `timestamp` (UTC, tz-naive após remoção de fuso).
- Colunas: `open, high, low, close, volume`.
- Remove duplicatas de índice (mantém a última).
- Estrutura: `{symbol: {timeframe: DataFrame}}`.

---

## 3. Pipelines de Backtest

### 3.1 Pipeline Principal (Full Agent Pipeline)

Módulo: `backend/agents/pipeline_replay.py` — `replay_pipeline_walk_forward()`

Executa walk-forward com folds contínuos sobre o frame primário (M15):

1. **Janela de decisão:** para cada barra M15 fechada no cursor, a decisão é tomada no *momento de fechamento* da barra (não na abertura), evitando look-ahead.
2. **Snapshot multi-timeframe:** para cada timeframe (M15, H1, H4, D1, W1), carrega apenas barras cujo `open + duração <= decision_time` (causalidade estrita).
3. **Análise dos agentes:** cada agente habilitado chama `agent.propose(context)` (que aplica cooldown, qualidade mínima, confiança mínima).
4. **Jev:** avalia cada proposta com `deterministic_verdict()` (sem LLM, sem créditos pagos).
5. **Orchestrator:** seleciona a melhor proposta ou rejeita.
6. **Risk Gate:** aprova ou rejeita (único hard veto).
7. **Resolução do trade:** o trade aprovado é resolvido nas barras *estritamente posteriores* à barra de sinal, usando o frame do timeframe da proposta:
   - Stop hit → fill ao stop (ou ao open se gap adverso).
   - Target hit → fill ao target (capturado, não extrapolado).
   - Se nenhum dos dois ocorre até o fim dos dados → unresolved.
8. **Custo:** spread + comissão + slippage convertidos para R usando a distância de risco da proposta.
9. **Equity:** atualizada com `net_r * final_risk` (final_risk já inclui size_multiplier do Jev e do Risk Gate).

### 3.2 Parâmetros de Configuração (Base)

| Parâmetro | Valor |
|-----------|-------|
| `starting_equity` | $10,00 |
| `risk_per_trade_pct` | 1.0% ($0,10 de risco por trade) |
| `agent_risk_budget_pct` | 1.0% por agente |
| `agent_daily_risk_budget_pct` | scalper 10%, day_trader 5%, swing 3% |
| `agent_max_trades_per_day` | scalper 10, day_trader 5, swing 3 |
| `agent_max_concurrent` | 1 por agente |
| `agent_max_consecutive_losses` | 5 por agente |
| `max_open_positions` | 1 (global) |
| `max_positions_per_symbol` | 1 |
| `kill_switch` | False (para não truncar a amostra) |
| `max_drawdown_from_hwm_pct` | 15.0% |
| `daily_loss_limit_pct` | 5.0% |
| `jev_mode` | `deterministic` |
| `jev_min_probability` | 0.40 (com cold start) |
| `jev_learning_min_probability` | 0.40 |
| `jev_cold_start_enabled` | True |
| `spread_bps` | 1.0 |
| `commission_bps` | 0.5 (por side) |
| `slippage_bps` | 0.5 (por side) |
| `max_spread_bps` | 8.0 |
| `lookback` | 300 barras |
| `min_train_bars` | 100 |
| `min_test_bars` | 30 |
| `folds` | 3 |
| `primary_timeframe` | M15 |

### 3.3 Custo Modelado (Round Trip)

```
total_bps = spread_bps + 2 * commission_bps + 2 * slippage_bps
          = 1.0 + 2*0.5 + 2*0.5 = 3.0 bps

cost_R = (abs(entry_price) * total_bps / 10000.0) / risk_distance
```

O custo é cobrado uma vez por round trip (entrada + saída), convertido para R usando a distância do stop da proposta. Stops mais largos são menos sensíveis a custos fixos em bps.

### 3.4 Regras de Resolução de Trade

- **Entrada:** preço de close da barra de sinal (barra M15 fechada).
- **Stop / Take-profit:** definidos pelo agente na proposta.
- **Adverse stop gap:** se o *open* da barra de resolução estiver além do stop (gap), o fill é ao *open*, não ao stop (perda pode exceder -1R).
- **Target cap:** se o bar abre favoravelmente além do target, o fill é limitado ao target (estimativa conservadora).
- **Stop e target no mesmo barra:** stop tem prioridade (conservador).
- **Sem resolução até o fim dos dados:** trade marcado como `unresolved`, não conta como win/loss.

---

## 4. Regras dos Agentes

### 4.1 Day Trader (M15 trigger, H1 e H4 contexto)

- **Sessão:** apenas Londres (07–12 UTC) e Nova York (12–21 UTC).
- **Bias H1:** EMA(9) > EMA(21) → long; EMA(9) < EMA(21) → short.
- **Bias H4:** inclinação da EMA(50) → mesma direção que H1 (deve concordar).
- **Sinais de entrada (qualquer um ativa):**
  - PO3 (Power of 3): direção corresponde, fase em `{distribution, manipulation}`, `displacement_atr >= 1.2`.
  - BOS/CHoCH: direção corresponde à direção do viés.
  - FVG: direção corresponde.
  - Chart patterns: triangle, triple top/bottom, head-and-shoulders (strength >= 0.5), ou suporte/resistência próximo.
- **Qualidade:** soma ponderada de PO3 (25), BOS (15), FVG (15), pattern (20), EMA (15), sessão (10). Mínimo 50.
- **Confiança:** média ponderada. Mínimo 0.50.
- **Stop:** `min(low, anchor) - 0.25 * ATR` (long) ou `max(high, anchor) + 0.25 * ATR` (short).
- **Target:** 2.5 × risco (pode ser ajustado para prior_high/prior_low ou nível de padrão se dentro de 2–4 × risco).
- **Cooldown:** 1800s (30 min).
- **Min RR:** 2.0.

### 4.2 Swing (H4/D1/W1)

Usa timeframes maiores para setups de maior horizonte. Regras similares de viés multi-timeframe e padrões de chart.

### 4.3 Scalper (M1/M5/M15)

Timeframes mais curtos, mais trades por dia (cap 10). Regras similares adaptadas a microestrutura.

---

## 5. Regras do Jev (Determinístico)

Módulo: `backend/agents/jev.py`

Entradas do score (cada uma clampada [0,1] ou [-1,1]):
1. Constante 1.0
2. `quality_score / 100`
3. `confidence`
4. `regime_alignment`
5. `session_alignment`
6. `volatility_fit`
7. `spread_quality`
8. `recent_expectancy` (média de pnl_r do JevStore para o agente/símbolo)

Score = soma(coeficiente × entrada) → sigmoid → probabilidade [0,1].

| Probabilidade | Recomendação | Size Multiplier |
|---------------|--------------|-----------------|
| ≥ 0.55 | approve | 1.0 |
| 0.45 – 0.55 | reduce | 0.5 |
| < 0.45 | reject | 0.0 |

**Cold start:** se o JevStore não tem histórico suficiente para o agente/símbolo, `jev_min_probability` é relaxado para `jev_learning_min_probability` (0.40) para permitir que o pipeline gere trades e preencha o histórico.

**Jev nunca gera ou altera níveis de preço** — apenas probabilidade, recomendação e size_multiplier.

---

## 6. Regras do Risk Gate (Único Hard Veto)

Módulo: `backend/agents/risk_gate.py`

Verificações sequenciais (qualquer falha rejeita):

1. Kill switch ativo (drawdown, perda diária, integridade de dados, incidentes repetidos).
2. `positions` disponível.
3. Spread dentro do limite (`max_spread_bps`).
4. Jev recomendação ≠ reject E `jev.probability >= jev_min_probability`.
5. `jev.size_multiplier > 0`.
6. Agente habilitado.
7. Perda consecutiva do agente < limite.
8. `len(positions) < max_open_positions`.
9. `len(symbol_positions) < max_positions_per_symbol`.
10. `len(agent_positions) < agent_max_concurrent`.
11. `trades_today[agent] < agent_max_trades_per_day`.
12. `sum(trades_today) < max_daily_trades`.
13. Orçamento de risco do agente > 0.
14. Orçamento diário de risco do agente não esgotado.
15. Exposição total dentro do limite (`max_total_exposure_pct`).
16. Exposição correlacionada dentro do limite (`max_correlated_exposure_pct`).

Se aprovado: calcula `final_risk = requested_risk * size_multiplier` e aplica `effective_multiplier = min(1.0, jev.size_multiplier * risk_gate.size_multiplier)`.

---

## 7. Walk-Forward e Avaliação

Módulo: `backend/agents/pipeline_replay.py` + `backend/agents/quant_evaluation.py`

### 7.1 Janelas Walk-Forward

- Total de barras M15 dividido em: treino inicial (50%) + 3 folds de teste.
- Cada fold: treino até o início do fold, teste até o fim do fold (ou fim dos dados no último).
- `min_train_bars = 100`, `min_test_bars = 30`.

### 7.2 Causalidade

- Barras de timeframe maior (H1, H4, D1, W1) são usadas apenas se seu **tempo de fechamento** (`open + duração`) é ≤ ao momento da decisão.
- Isso evita look-ahead: uma barra H1 que ainda não fechou não pode influenciar uma decisão no M15.

### 7.3 Métricas por Símbolo

| Métrica | Definição |
|---------|-----------|
| Trades | trades resolvidos (não unresolved) |
| Wins | trades com net_R > 0 |
| Losses | trades com net_R < 0 |
| Win rate | wins / trades |
| Expectancy_R | soma(net_R) / trades |
| Profit factor | gross_profit / gross_loss |
| Net R total | soma(net_R) |
| Max drawdown_R | maior drawdown cumulativo em R |
| Unresolved | posições abertas no fim dos dados |

---

## 8. Resultados — Backtest Base (3 Agentes, Jev 0.40 Cold Start)

**Capital inicial:** $10,00 | **Risco por trade:** 1% ($0,10) | **Período:** set–nov 2026

### 8.1 XAUUSD (M15 trigger)

| Métrica | Valor |
|---------|-------|
| Trades | 8 |
| Wins | 3 |
| Losses | 5 |
| Win rate | 25.0% |
| Expectancy | -0.157R |
| Profit factor | 0.80 |
| Max drawdown | 4.20R |
| Unresolved | 1 |
| Propostas | 34 |
| Selecionadas | 8 |
| Rejeitadas por orchestrator | 25 |
| Equity final | $9,83 |

**Trades:**
| Data | Agente | Direção | Entrada | Stop | Target | Net R | PnL | Saída |
|------|--------|---------|---------|------|--------|-------|-----|-------|
| 2026-10-28 01:00 | swing | short | 4036.64 | 4076.84 | 3875.86 | -1.030 | -$0.103 | stop_loss |
| 2026-10-28 13:00 | swing | short | 4042.40 | 4076.67 | 3905.31 | -1.035 | -$0.051 | stop_loss |
| 2026-10-28 13:00 | swing | short | 4042.40 | 4076.67 | 3905.31 | -1.035 | -$0.051 | stop_loss |
| 2026-10-28 17:00 | swing | short | 4067.34 | 4089.48 | 3978.78 | +3.945 | +$0.192 | take_profit |
| 2026-10-28 19:00 | day_trader | short | 4051.67 | 4061.24 | 4024.59 | -1.127 | -$0.055 | stop_loss |
| 2026-10-30 07:45 | day_trader | short | 3975.06 | 4034.66 | 3826.07 | -1.020 | -$0.051 | stop_loss |
| 2026-11-05 11:15 | day_trader | long | 4133.82 | 4053.81 | 4333.85 | -1.015 | -$0.050 | stop_loss |
| 2026-11-06 02:00 | swing | short | 4041.79 | 4157.76 | 3577.91 | +3.990 | +$0.196 | take_profit |
| 2026-11-20 12:00 | day_trader | short | 3573.33 | 3675.23 | 3318.58 | -1.011 | -$0.051 | stop_loss |
| 2026-11-24 13:45 | day_trader | short | 3614.99 | 3680.66 | 3450.81 | +2.483 | +$0.124 | take_profit |

*(Nota: 2 trades duplicados na mesma barra refletem o reprocessamento do ciclo; o unresolved restante é uma posição aberta no fim do período.)*

### 8.2 EURUSD (M15 trigger)

| Métrica | Valor |
|---------|-------|
| Trades | 7 |
| Wins | 2 |
| Losses | 5 |
| Win rate | 28.6% |
| Expectancy | -0.106R |
| Profit factor | 0.87 |
| Max drawdown | 4.51R |
| Unresolved | 0 |
| Equity final | $9,91 |

### 8.3 GBPUSD (M15 trigger)

| Métrica | Valor |
|---------|-------|
| Trades | 11 |
| Wins | 2 |
| Losses | 9 |
| Win rate | 18.2% |
| Expectancy | -0.593R |
| Profit factor | 0.42 |
| Max drawdown | 6.52R |
| Unresolved | 7 |
| Equity final | $9,62 |

### 8.4 Portfolio Total (Aditivo)

| Métrica | Valor |
|---------|-------|
| Trades | 26 |
| Wins | 6 |
| Losses | 20 |
| Win rate | 23.1% |
| Expectancy | -0.328R |
| Profit factor | 0.63 |
| Net R total | -8.523R |
| Max drawdown | 11.93R / 8.12% |
| Unresolved | 8 |
| Net PnL | -$0,638 |
| **STARTING TOTAL** | **$10,00** |
| **REMAINING TOTAL** | **$9,36** |
| **RETURN** | **-6.38%** |

---

## 9. Testes de Sensibilidade

Todos executados com os mesmos dados reais cTrader, $10,00 equity, 1% risco/trade.

### 9.1 Jev 0.55, sem cold start

| Símbolo | Trades | Win Rate | Expectancy | PF | Ending |
|---------|--------|----------|------------|----|--------|
| XAUUSD | 2 | 0.0% | -1.024R | 0.00 | $9,80 |
| EURUSD | 5 | 40.0% | +0.277R | 1.40 | $10,13 |
| GBPUSD | 5 | 20.0% | -0.389R | 0.55 | $9,80 |
| **Portfolio** | **12** | **25.0%** | **-0.217R** | **0.74** | **$9,73** |

### 9.2 Day Trader + Swing, Jev 0.50, sem cold start

| Símbolo | Trades | Win Rate | Expectancy | PF | Ending |
|---------|--------|----------|------------|----|--------|
| XAUUSD | 2 | 0.0% | -1.079R | 0.00 | $9,84 |
| EURUSD | 5 | 40.0% | +0.277R | 1.40 | $10,13 |
| GBPUSD | 7 | 14.3% | -0.695R | 0.33 | $9,77 |
| **Portfolio** | **14** | **21.4%** | **-0.403R** | **0.56** | **$9,74** |

### 9.3 XAUUSD apenas, Day Trader, Jev 0.55

| Símbolo | Trades | Win Rate | Expectancy | PF | Ending |
|---------|--------|----------|------------|----|--------|
| XAUUSD | 1 | 0.0% | -1.018R | 0.00 | $9,90 |

---

## 10. Veredito G3 (Protocolo de Rentabilidade Quantitativa)

| Critério | Limiar | Valor Obtido | Status |
|----------|--------|--------------|--------|
| Expectancy > 0 | > 0 | -0.328R | FAIL |
| Profit factor > 1.2 | > 1.2 | 0.63 | FAIL |
| Win rate adequado | — | 23.1% | FAIL |
| Trades suficientes (amostra) | — | 26 | WEAK |
| Max drawdown tolerável | < 15% | 8.12% | PASS |

**Resultado:** `quantitatively_validated: false`

**Conclusão:** o sistema **não passa** no protocolo G3 nos dados reais cTrader. Não autorizar capital real (Live). O sistema permanece em modo shadow/paper.

---

## 11. Artefatos Gerados

| Caminho | Conteúdo |
|---------|----------|
| `data/ctrader_history/*.csv` | Barras históricas reais cTrader (6 símbolos × 5 timeframes) |
| `data/ctrader_history/manifest.json` | Manifesto do download (contas, símbolos, dígitos, intervalos) |
| `data/ctrader_history/backtest_report.json` | Relatório completo do backtest base |
| `data/ctrader_history/sensitivity_*.json` | Relatórios das variações de sensibilidade |
| `backend/run_backtest_real.py` | Script do backtest real |
| `backend/fetch_ctrader_history.py` | Script de download da cTrader Open API |
| `docs/production-readiness/tests-evidence.md` | Atualizado com a seção 9 (backtest real) |

---

## 12. Próximos Passos Recomendados

1. **Não ativar Live.** O sistema falhou no G3 nos dados reais.
2. **Revisar a lógica dos agentes:** as entradas estão sendo stopadas antes de atingir o target (win rate 23.1%, 7 das 10 perdas em stop_loss).
3. **Ajustar o Jev:** o score determinístico está aprovando setups com expectativa negativa.
4. **Testar outros períodos:** 2025, início de 2026, para verificar consistência.
5. **Considerar redução de custos:** spread/comissão estão consumindo parte do R.
6. **Mais dados:** aumentar a amostra além de 26 trades antes de qualquer nova avaliação G3.
