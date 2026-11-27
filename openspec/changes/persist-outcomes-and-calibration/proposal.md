# Proposal

## Why

`backend/agents/jev_db.py` grava outcomes fechados em PostgreSQL e usa fallback em memória. Isto não é durabilidade: um outage perde outcomes, e não há outbox, dedup, maturação nem calibração. O `recent_expectancy` é uma feature, não treino. Sem um ledger durável e uma calibração versionada, o Jev não pode “aprender” de forma auditável e o sistema não pode provar que a aprendizagem melhora o resultado.

## What Changes

- Formalizar o outcome fechado com `open_at`, `close_at`, `available_at`, P&L/R líquido, risco inicial real, custos, model version e label.
- Implementar outbox durável SQLite→PostgreSQL, idempotente, com replay após outage.
- Deduplicar por identidade de execução/posição/outcome; consolidar fechos parciais.
- Garantir que `recent_expectancy` usa apenas `available_at <= decision_at` e não mistura folds/símbolos/agentes/modos/versões.
- Implementar calibração do score local e de probabilidades de evento com labels definidos, validação temporal e regularização.
- Reportar Brier, log loss, reliability, ECE e amostras por bin; sem auto-promoção.
- Isolar por ambiente, conta pseudonimizada, estratégia/agente/modelo/config e experimento.

**BREAKING:** nenhuma. O fallback em memória continua apenas como degradação explícita, nunca como evidência de produção.

## Capabilities

### New Capabilities

- `outcome-persistence-calibration`: ledger durável de outcomes, outbox, dedup, maturação e calibração versionada.

### Modified Capabilities

Nenhuma.

## Impact

- **Código:** `backend/agents/jev_db.py`, `backend/storage/{db,repositories,agent_repositories}.py`, `backend/services/confidence_calibration.py`, `backend/agents/performance.py`.
- **Base de dados:** tabelas de outcomes, outbox e calibração; migrações reversíveis.
- **API:** expor estado do outbox, maturação e calibração.
- **Configuração:** `DATABASE_URL`, retenção, TLS e timeouts.
- **Operação:** perda de outcomes deixa de ser silenciosa.
- **Documentação:** `docs/MULTI_AGENT_PLAN.md`, `docs/DECISION_AND_SIZING_FOUNDATION.md`.
