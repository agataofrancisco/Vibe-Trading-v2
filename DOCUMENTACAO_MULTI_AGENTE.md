# DOCUMENTAÇÃO TÉCNICA — MULTI-AGENTE VIBE-TRADING v2

**Objetivo:** Este documento descreve, de forma completa e honesta, como funciona o sistema multi-agente de trading conectado à cTrader, como as tarefas fluem entre os componentes, como os cálculos são feitos e qual é o estado real de cada peça. Destinado a ser repassado a outro agente ou desenvolvedor que precise assumir ou auditar o código.

---

## 1. ESTADO ATUAL (RESUMO EXECUTIVO)

| Componente | Estado | Observação |
|------------|--------|------------|
| Agentes (scalper, day_trader, swing) | ✅ Implementado | Gera propostas a partir de OHLCV |
| Jev System One (determinístico) | ✅ Implementado | Filtro de probabilidade, coeficientes fixos |
| Jev Learning (PostgreSQL) | ⚠️ Implementado, não validado com banco real | Código pronto, fallback em memória; conexão com Aiven ainda não testada em produção |
| DeepSeek Analista | ⚠️ Implementado, desligado | `AGENT_ANALYST_ENABLED=0`, só roda em modo `hybrid` |
| Orchestrator | ✅ Implementado | Seleciona 1 proposta por símbolo/ciclo |
| Risk Gate | ✅ Implementado | Veto hard, reduz tamanho, pausa por perda |
| Backtest walk-forward (cTrader Demo) | ✅ Funcionou | Dados reais out-nov 2026, read-only, sem ordens reais |
| Live trading | ❌ Bloqueado por design | Multi-agent opt-in, desligado por padrão (`AGENT_MULTI_ENABLED=0`) |

**Conclusão:** O sistema está **funcionalmente completo para backtest walk-forward** (roda end-to-end: proposta → Jev → Orchestrator → Risk Gate → resolução com custos → gravação de outcome). Não está pronto para **live trading** e ainda falta validar a conexão real com o PostgreSQL Aiven.

---

## 2. ARQUITETURA DE ALTO NÍVEL

O sistema segue um pipeline linear e estrito. Nenhuma etapa é pulada.

```
MERCADO (cTrader Demo, read-only)
      │
      ▼
┌─────────────────┐
│  AGENTES        │  ← 3 agentes independentes (scalper, day_trader, swing)
│  (propostas)    │     Cada um analisa seu próprio timeframe
└─────────────────┘
      │
      ▼
┌─────────────────┐
│  JEV            │  ← System One: probabilidade, recommendation, size_multiplier
│  (score)        │     Nunca mexe em preços, stop ou target
└─────────────────┘
      │
      ▼
┌─────────────────┐
│  ORCHESTRATOR   │  ← Escolhe no máximo 1 proposta por símbolo/ciclo
│  (seleção)      │     Rejeita por qualidade, confiança, Jev, probabilidade
└─────────────────┘
      │
      ▼
┌─────────────────┐
│  RISK GATE      │  ← Veto final: aprovado / rejeitado / reduzido
│  (vetor)        │     Verifica equity, drawdown, perda diária, spread, orçamentos
└─────────────────┘
      │
      ▼
┌─────────────────┐
│  EXECUÇÃO       │  ← No backtest: resolvido contra barras futuras
│  (simulado)     │     Em live: bloqueado por arm/guard
└─────────────────┘
      │
      ▼
┌─────────────────┐
│  APRENDIZADO    │  ← Outcome gravado no PostgreSQL (jev_trade_outcomes)
│  JEV            │     recent_expectancy usado no próximo ciclo
└─────────────────┘
```

---

## 3. OS TRÊS AGENTES (quem gera as propostas)

Cada agente roda de forma independente, lê dados até o bar atual (nunca olha o futuro), e se encontrar um setup cria uma `TradeProposal` com: direção, entry, stop_loss, take_profit, confidence, quality_score, features e bar_timestamp.

### A. Scalper Agent
- **Timeframe:** M1 (fallback M5)
- **Alvo (RR):** 1.5
- **Sinais:** Liquidity Sweep, rejeição/martelo, engolfo (bullish/bearish), doji em suporte/resistência, FVG, Order Block, volume relativo
- **Filtros:** sessão London/NY, ATR entre 0.02% e 2%, spread dentro do limite
- **Cooldown:** 300 segundos (5 min)

### B. Day Trader Agent (o mais consistente nos testes)
- **Timeframe:** M15
- **Alvo (RR):** 2.5
- **Sinais:**
  - EMA 9/21 no H1 e EMA 50 no H4 alinhados na mesma direção
  - PO3 (Power of Three): acumulação → manipulação → distribuição
  - BOS/CHoCH (quebra de estrutura / mudança de caráter)
  - FVG (Fair Value Gap)
  - Padrões clássicos (recém-adicionados): triângulo (ascendente/descendente/simétrico), triplo topo/fundo, cabeça e ombro (e inverso), suporte e resistência com múltiplos toques
- **Filtros:** sessão London/NY, H1 e H4 alinhados
- **Cooldown:** 1800 segundos (30 min)

### C. Swing Agent
- **Timeframe:** H4
- **Alvo (RR):** 4.0
- **Sinais:** EMA 50/200 no D1 (tendência longo prazo), estrutura semanal (W1) não contrária, pullback para EMA/FVG/Order Block/PO3 no H4
- **Cooldown:** 86400 segundos (1 dia)

---

## 4. PIPELINE DE DECISÃO — PASSO A PASSO

### Passo 1: Agentes geram propostas
Cada agente recebe o `MarketSnapshot` (OHLCV de vários timeframes até o bar atual). Se achar setup, retorna `TradeProposal`. Se não, retorna `None`.

### Passo 2: Jev avalia cada proposta
O Jev (TypeSafe System One) recebe a proposta + um `JevContext` e retorna:
- `probability` (0.0 a 1.0)
- `recommendation` (`approve`, `reduce`, `reject`)
- `size_multiplier` (1.0, 0.5 ou 0.0)

**Regras críticas do Jev:**
- **Não recebe preços de entrada para decidir.** Isso evita look-ahead bias.
- Recebe contexto construído a partir de features do bar atual: regime_alignment, session_alignment, volatility_fit, spread_quality, recent_expectancy.
- Cálculo: `sigmoid(-2.2 + 1.5*qualidade + 1.2*confiança + 0.5*regime + 0.3*sessão + 0.3*volatilidade + 0.2*spread + 0.6*recent_expectancy)`
- Coeficientes são **fixos/hardcoded** no código (não há otimização automática ainda).

### Passo 3: Orchestrator seleciona no máximo 1
Se múltiplos agentes propuseram para o mesmo símbolo, o Orchestrator escolhe apenas um. Critérios de desempate (prioridade decrescente):
1. Timeframe mais alto (H4 > M15 > M1)
2. Rank do agente (swing > day_trader > scalper)
3. Qualidade do setup
4. Confiança
5. Probabilidade do Jev

Rejeita se:
- Qualidade abaixo do mínimo do agente
- Confiança abaixo do mínimo
- Jev recomendou `reject`
- Probabilidade do Jev abaixo de `jev_min_probability` (padrão 0.55; 0.40 em cold-start)
- Já existe posição aberta neste símbolo
- Ultrapassou limite de trades por dia

### Passo 4: Risk Gate (vetor final)
Pode **aprovar**, **rejeitar** ou **reduzir o tamanho** da proposta. Verifica:
- Equity > 0
- Drawdown < 8% do HWM (máximo; pode ser ajustado para 100 no backtest para não truncar amostra)
- Perda diária < 2% (máximo; pode ser ajustado para 50 no backtest)
- Kill switch não ativo
- Spread dentro do limite (8 bps padrão)
- Jev não recomendou `reject` e probabilidade acima do mínimo
- Agente não em pause por perdas consecutivas (máx. 2-3, configurável)
- Não excede posição aberta por símbolo (máx. 1)
- Não excede trades por dia por agente
- Orçamento de risco do agente não esgotado (scalper 0.5%, day 1.0%, swing 1.5%)
- Exposição total e correlacionada dentro dos limites

### Passo 5: Resolução do trade (backtest)
Resolvido contra barras futuras completas:
- Stop atingido: `pnl_r = -1.0` (ou pior se gap adverso na abertura)
- Alvo atingido: `pnl_r = +RR` (capped no alvo, sem crédito gap favorável)
- Ambos tocados no mesmo bar: stop vence (conservador)
- Trade não fechado no período: `unresolved` (não entra nas métricas)

### Passo 6: Aprendizado Jev (pós-trade)
Grava no PostgreSQL (`jev_trade_outcomes`): agente, símbolo, pnl_r, probabilidade Jev, recomendação, multiplicador, data/hora de fechamento.
Na próxima decisão, `recent_expectancy` = média de `pnl_r` dos últimos 50 trades fechados **antes** deste bar. Sem vazamento de futuro.

---

## 5. CÁLCULOS E FÓRMULAS

### Tamanho da posição (risco)
```
risco_por_trade_pct = agent_risk_budget_pct[agente]
  scalper = 0.5%, day_trader = 1.0%, swing = 1.5%

requested_risk = equity * (risco_por_trade_pct / 100) * jev.size_multiplier
final_risk     = requested_risk * risk_gate.size_multiplier   # pode ser reduzido ainda mais
```

### Custo em R (modelo "claro")
```
total_bps  = spread_bps + 2 * commission_bps + 2 * slippage_bps
cost_price = entry_price * total_bps / 10000
cost_r     = cost_price / risco_do_stop
pnl_net_r  = pnl_bruto_r - cost_r
```
Exemplo XAUUSD: spread 1.0 + comissão 0.3×2 + slippage 0.5×2 = 2.6 bps totais.

### Métricas agregadas
```
expectancy_r      = soma(pnl_net_r) / numero_de_trades
win_rate          = trades_vencedores / total_trades
profit_factor     = gross_profit_r / gross_loss_r
max_drawdown_r    = maior queda da curva cumulativa de R
```

### Gestão de risco por agente
| Agente | Risco/trade | Risco diário máx. | Trades/dia |
|--------|-------------|-------------------|------------|
| Scalper | 0.5% | 2.5% | 10 |
| Day Trader | 1.0% | 1.5% | 5 |
| Swing | 1.5% | 1.5% | 1 |

---

## 6. O DEEPSEEK ANALISTA (outro modelo)

Está implementado, mas **desligado por padrão** (`AGENT_ANALYST_ENABLED=0`).

- Só roda em modo `hybrid` (não em `deterministic` nem `llm`).
- Modelo: `deepseek/deepseek-v4.1-flash-1017` via OpenRouter (`POST https://openrouter.ai/api/v1/chat/completions`).
- Retorna JSON estrito com: resumo, regime, risk flags, recomendação (`approve`/`reduce`/`reject`).
- **Advisory only:** só pode **downgrade** (aprovar → reduzir), nunca **upgrade** (rejeitar → aprovar).
- Nunca gera ou altera preços, stop, target ou instruções de ordem.
- O código compõe Jev + Analyst e toma a decisão final.
- O Risk Gate continua sendo o único veto hard.

---

## 7. PIPELINE DE BACKTEST (`scripts/backtest_multi_agent_pipeline.py`)

Roda o pipeline completo sobre dados históricos da cTrader Demo (read-only, nunca coloca ordens):

```
1. Conecta à cTrader Demo (conta 49475774, ler apenas)
2. Baixa dados M1/M5/M15/H1/H4/D1/W1 para os símbolos escolhidos
3. Para cada símbolo, roda walk-forward:
   - Divide dados em folds (treino/teste sequenciais)
   - Para cada bar no período de teste:
     a. Agentes analisam snapshot até aquele bar
     b. Jev avalia (modo determinístico padrão, sem custo de API)
     c. Orchestrator escolhe 1 proposta
     d. Risk Gate aprova/rejeita/reduz
     e. Se aprovado, trade resolvido contra barras futuras
     f. Resultado (pnl_r) gravado no PostgreSQL para Jev aprender
     g. Avança para próximo bar (pula enquanto posição estiver aberta)
4. Reporta: trades, win rate, expectancy líquido, bruto, custo médio, profit factor, drawdown, equity final
```

### CLI disponível
```
--symbols, --agents, --primary, --step, --folds, --bars
--jev-mode (deterministic|hybrid|llm)
--analyst (requer hybrid)
--spread-bps, --commission-bps, --slippage-bps
--enforce-kill-switch
--loss-streak-limit
--jev-min-probability
--starting-equity
--output
```

### Resultados de referência (day_trader, M15, cTrader Demo, out-nov 2026)
Comando:
```bash
python scripts/backtest_multi_agent_pipeline.py \
  --agents day_trader --primary M15 --step 2 --folds 3 \
  --bars 5000 --loss-streak-limit 0 --jev-min-probability 0.40
```

| Símbolo | Trades | Win Rate | Net exp_R | Gross exp_R | Profit Factor | Max DD_R | Retorno equity |
|---------|--------|----------|-----------|-------------|---------------|----------|----------------|
| XAUUSD | 7 | 57.1% | +0.971 | +1.000 | 3.23 | 3.0 | +6.73% |
| EURUSD | 6 | 33.3% | +0.133 | +0.167 | 1.19 | 4.1 | +1.07% |
| GBPUSD | 4 | 50.0% | +0.688 | +0.750 | 2.29 | 2.1 | +2.02% |

**Observação:** Swing e scalper não mostraram sinal consistente neste período (scalper sem amostra suficiente em FX; swing negativo em todos os símbolos).

---

## 8. ARQUIVOS PRINCIPAIS

### Criados neste ciclo
| Arquivo | Função |
|---------|--------|
| `backend/agents/pipeline_replay.py` | Motor de replay full pipeline (walk-forward, um evento por vez, custo, Jev+Orchestrator+Risk Gate) |
| `backend/agents/jev_db.py` | Loja PostgreSQL para outcomes do Jev (com fallback em memória) |
| `backend/tests/test_agent_pipeline_replay.py` | Testes de unidade do replay |
| `scripts/backtest_multi_agent_pipeline.py` | CLI para rodar backtest na cTrader Demo |

### Modificados
| Arquivo | Mudança |
|---------|---------|
| `backend/agents/jev.py` | `jev_context_for_proposal` aceita `jev_store` e `decision_now`; coeficiente `recent_expectancy` elevado para 0.6 |
| `backend/agents/runtime.py` | Wrapper mantendo compatibilidade com `_jev_context_for_proposal` |
| `backend/agents/day_trader.py` | Adicionou detecção de triângulo, triplo topo/fundo, cabeça-ombro, suporte/resistência; thresholds baixados (quality 60→50, confidence 0.55→0.50) |
| `backend/agents/features.py` | Adicionou `detect_support_resistance`, `detect_triangle`, `detect_triple_top_bottom`, `detect_head_and_shoulders`, `_clamp` |
| `backend/agents/orchestrator.py` | Campo `jev_min_probability_override` para cold-start |
| `backend/domain/models.py` | Campos `jev_learning_min_probability`, `jev_cold_start_enabled`; defaults de trades/dia atualizados (scalper 8→10, day 3→5) |
| `backend/.env` e `.env.example` | `DATABASE_URL` (PostgreSQL Aiven) e parâmetros de aprendizado Jev |
| `backend/requirements.txt` | `psycopg2-binary` |

---

## 9. CONFIGURAÇÃO AMBIENTE (`.env`)

```ini
# Multi-Agent
AGENT_MULTI_ENABLED=0
AGENT_JEV_MODE=deterministic
AGENT_ANALYST_ENABLED=0

# Jev Learning (PostgreSQL)
DATABASE_URL=postgres://avnadmin:...@pg-....g.aivencloud.com:14089/defaultdb?sslmode=require
JEV_LEARNING_MAX_SAMPLES=50
JEV_LEARNING_MIN_SAMPLES=10
JEV_LEARNING_MIN_PROBABILITY=0.40
JEV_COLD_START_ENABLED=True

# cTrader
CTRADER_ACCOUNT_ID=49475774
CTRADER_HOST_TYPE=demo
```

---

## 10. O QUE FALTA PARA "COMPLETAMENTE COMPLETO"

1. **Validar conexão real com PostgreSQL Aiven** — o código tem fallback em memória, mas ainda não foi testado contra o banco de produção com a `DATABASE_URL` fornecida.
2. **Calibrar coeficientes do Jev** — atualmente fixos (`-2.2`, `1.5`, `1.2`, etc.). Sem dados suficientes no banco, o `recent_expectancy` não influencia muito ainda.
3. **Ligar o DeepSeek analista** — requer `AGENT_ANALYST_ENABLED=1` e `--jev-mode hybrid`; ainda não testado no pipeline de backtest.
4. **Executar suíte de testes completa** — `pytest backend/tests -q -k agent` passa; a suíte inteira (>1000 testes) não foi reexecutada após as últimas mudanças nos padrões de chart.
5. **Live trading** — continua bloqueado por design (opt-in, requer arm/guard explícito; `multi_agent_enabled=False` por padrão).

---

## 11. COMO RODAR

```bash
# 1. Instalar dependências
pip install -e ".[dev]" -e ".[broker]"

# 2. Configurar .env (já contém DATABASE_URL e credenciais cTrader)

# 3. Rodar testes de agent
pytest backend/tests -q -k agent

# 4. Rodar backtest full pipeline (exemplo)
python scripts/backtest_multi_agent_pipeline.py \
  --agents day_trader \
  --primary M15 \
  --step 2 \
  --folds 3 \
  --bars 5000 \
  --loss-streak-limit 0 \
  --jev-min-probability 0.40 \
  --output docs/research/resultado.json
```

---

## 12. RESUMO DE UMA LINHA (para entregar a outro agente)

> O sistema é um pipeline walk-forward de três agentes (scalper/day_trader/swing) que geram propostas em M1/M15/H4, avaliadas por um Jev determinístico (filtro de probabilidade, não de preço), selecionadas por um Orchestrator (1 por símbolo) e validadas por um Risk Gate (vetor/tamanho). Trades são resolvidos com custo de spread/comissão/slippage em R, e outcomes fechados são gravados em PostgreSQL para o Jev calcular `recent_expectancy` sem vazamento de futuro. Está funcional para backtest em cTrader Demo; live trading permanece desligado.

---

**Última atualização:** 26 de novembro de 2026  
**Repositório:** Vibe-Trading v2  
**Conta cTrader Demo:** 49475774 (trader login 10151973)
