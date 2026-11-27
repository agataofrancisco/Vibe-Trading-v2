# Proposal

## Why

As features e os agentes usam barras fechadas, mas o contrato atual não expõe `event_time`, `available_at`, `definition_version` nem `validity` por feature. Isto torna impossível provar, de forma sistemática, que o replay e o runtime não usam informação futura, e dificulta a auditoria de pivots, HTF incompleto e DST. O brief v2.1 exige dados point-in-time e testes de truncagem causal.

## What Changes

- Introduzir um contrato de snapshot imutável com `schema_version`, `snapshot_id`, `mode`, `symbol`, `as_of`, `trigger_timeframe`, quote bid/ask, `frames`, `feature_refs`, `data_quality` e `session`.
- Adicionar a cada feature `event_time`, `available_at`, `source_ids`, `definition_version`, `validity`, valor e unidade.
- Garantir que swings/pivots só ficam disponíveis após a confirmação à direita e que HTF em formação não é tratado como fechado.
- Centralizar sessões em IANA timezone (London, New York, UTC) com DST testado.
- Validar invariantes de OHLC, duplicação, out-of-order, gaps, clock skew, spread inválido e warmup insuficiente.
- Adicionar testes de truncagem causal (prefix invariance) e paridade entre cálculo integral e cálculo até `t`.

**BREAKING:** nenhuma. O contrato é aditivo e o runtime atual continua a funcionar com os campos existentes.

## Capabilities

### New Capabilities

- `market-data-causality`: snapshots point-in-time, disponibilidade causal de features, sessões/DST e validação de qualidade de dados.

### Modified Capabilities

Nenhuma.

## Impact

- **Código:** `backend/services/market_data.py`, `backend/services/market_bar_validation.py`, `backend/agents/snapshot.py`, `backend/agents/features.py`, `backend/smc_features.py`.
- **Base de dados:** possibilidade de persistir hashes de snapshot; sem migração obrigatória na primeira fase.
- **API:** o snapshot pode ser exposto em `/api/agents/proposals` com metadados de causalidade.
- **Configuração:** TTL de snapshot e timezone por sessão.
- **Operação:** melhora a auditabilidade e reduz risco de leakage.
- **Documentação:** `docs/ARCHITECTURE.md`, `docs/MULTI_AGENT_PLAN.md`.
