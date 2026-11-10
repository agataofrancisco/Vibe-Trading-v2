# Proposal

## Why

O runtime atual executa uma única estratégia por linha `symbol:timeframe` e não consegue combinar scalping, day trading e swing no mesmo símbolo, nem resolver conflitos de direção ou aplicar risco por agente. Isto limita a qualidade das decisões e a proteção do capital. A ligação ao cTrader já existe, pelo que a lacuna está na camada de decisão multi-agente.

## What Changes

- Adicionar um modo opt-in `multi_agent` por linha da watchlist, sem alterar o comportamento das estratégias atuais.
- Introduzir um motor de features determinístico partilhado: ATR, EMA, doji, pavios, volume relativo, liquidez, estrutura, BOS/CHOCH, FVG, order block, premium/discount, Power of Three e sessão.
- Adicionar três agentes determinísticos:
  - **Scalper** (M1–M15): doji, rejeição, engulfing e liquidity sweep.
  - **Day Trader** (M15–H4): Power of Three, manipulação, deslocamento, BOS + FVG e EMAs 9/21/50.
  - **Swing** (H4–W1): tendência 50/200, estrutura semanal, Power of Three em D1/W1 e pullback de qualidade.
- Adicionar o **Jev**: scorer determinístico obrigatório e camada OpenRouter opcional para regime, qualidade relativa e conflito. O Jev nunca gera nem altera preços.
- Adicionar um **analista qualitativo** (DeepSeek) opcional que trabalha em conjunto com o Jev: Jev quantifica, DeepSeek contextualiza (summary, regime, conflito, flags de risco, recomendação advisory). Devolve apenas JSON estruturado, nunca gera preços e só pode rebaixar a decisão; o Risk Gate continua a ser o único veto.
- Adicionar um **Orchestrator** que seleciona no máximo uma proposta por símbolo por ciclo e resolve conflitos por prioridade de timeframe, com regras explícitas de override.
- Adicionar um **Risk Gate Global** com risco por trade, perda diária, drawdown desde high-water mark, exposição total e correlacionada, limites por agente, spread, cooldown e kill switch.
- Integrar a execução no caminho paper/cTrader existente, com uma posição líquida por símbolo, `proposal_id` determinístico e idempotência.
- Adicionar monitoring por agente: propostas, decisões, rejeições, P&L, expectancy em R, profit factor, drawdown, slippage, Brier score e deteção de degradação de edge.
- Adicionar suporte W1 ao adapter cTrader, com fallback de agregação a partir de D1.
- Adicionar configuração, endpoints de API e, numa fase posterior, painel de UI.

**BREAKING:** nenhuma. O modo multi-agente fica desativado por omissão e as linhas de estratégia única continuam a funcionar.

## Capabilities

### New Capabilities

- `market-feature-engine`: cálculo determinístico de features de price action, liquidez, estrutura, ICT e sessão, com garantias de dados insuficientes.
- `multi-agent-orchestration`: snapshot multi-timeframe, agentes Scalper/Day Trader/Swing, Jev e resolução de conflitos do Orchestrator.
- `agent-risk-gate`: porta única de risco global com limites duros, exposição, orçamentos por agente e kill switch.
- `agent-execution`: handoff de propostas aprovadas para o execution engine existente, com posição líquida por símbolo e idempotência.
- `agent-monitoring`: persistência de propostas/decisões, métricas por agente, deteção de degradação de edge e feedback para o Orchestrator/Jev.

### Modified Capabilities

Nenhuma. O projeto ainda não tem specs principais; todas as capacidades acima são novas.

## Impact

- **Código:** `backend/agents/*` (novo), `backend/domain/agent_models.py` (novo), `backend/domain/models.py`, `backend/services/engine.py`, `backend/services/risk_engine.py`, `backend/services/execution_engine.py`, `backend/adapters/ctrader.py`, `backend/ctrader_client.py`, `backend/storage/db.py`, `backend/storage/repositories.py`, `backend/api/router.py`.
- **Base de dados:** novas tabelas `agent_proposals`, `agent_decisions`, `agent_performance_daily` e `account_equity_snapshots`.
- **API:** novos endpoints `/api/agents/*`.
- **Configuração:** novos campos em `EngineConfig` e variáveis de ambiente, incluindo `OPENROUTER_API_KEY`, `OPENROUTER_MODEL`, `AGENT_JEV_MODE` e `AGENT_ANALYST_*`.
- **Dependências:** `httpx` já existe; não é necessária uma dependência nova para o OpenRouter.
- **Operação:** demo primeiro; live continua dependente do arm e dos guards existentes.
- **Documentação:** `docs/MULTI_AGENT_PLAN.md`, `docs/ARCHITECTURE.md` e `docs/TRADEAGENT_ROADMAP.md`.
