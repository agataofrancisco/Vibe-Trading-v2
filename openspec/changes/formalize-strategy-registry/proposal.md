# Proposal

## Why

Os agentes e as estratégias built-in existem, mas não há um contrato único que declare ID/versão, mercados, timeframes, sessões, parâmetros, warmup, trigger causal, invalidação, construção de entry/stop/target, expiry, custos, conflitos, reason codes e testes. Para MULTI, também falta um manifesto composto que ligue `strategy + model + policy` a uma versão imutável. Sem isso, uma alteração de código, prompt, calibração ou política pode herdar silenciosamente evidência antiga.

## What Changes

- Formalizar `StrategyDefinition` como contrato versionado para detectores e playbooks.
- Exigir que nenhuma estratégia ou detector não versionado entre no runtime.
- Criar um manifesto composto `strategy+model+policy` com hashes SHA-256, parâmetros, universo, execução, risco, model IDs, prompts e calibração.
- Garantir que alterações materiais invalidam evidência relevante e mantêm a nova versão em shadow/paper.
- Preservar `sma_cross`, `rsi_reversal`, `breakout` e o comportamento single-strategy.
- Registar a ausência de `backend/strategies_generated/` no repositório atual (não inventar o diretório).

**BREAKING:** nenhuma. As estratégias existentes são adaptadas de forma compatível.

## Capabilities

### New Capabilities

- `strategy-registry-governance`: contrato de estratégia versionada, manifesto composto e invalidação de evidência por hash.

### Modified Capabilities

Nenhuma.

## Impact

- **Código:** `backend/strategies/registry.py`, `backend/strategies/base.py`, `backend/strategies/deterministic.py`, `backend/agents/{scalper,day_trader,swing}.py`, `backend/services/strategy_lifecycle.py`.
- **Base de dados:** campos de versão/hash em `strategy_lifecycles` e evidência; sem migração destrutiva.
- **API:** expor versão e hash em `/api/agents/status` e `/api/strategies`.
- **Configuração:** manifesto por ambiente.
- **Operação:** impede promoção acidental de versões não revistas.
- **Documentação:** `docs/STRATEGY_LIFECYCLE.md`, `docs/MULTI_AGENT_PLAN.md`.
