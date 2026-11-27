# Design

## Context

`backend/services/market_data.py` já tem cache, validação e frescura. `backend/agents/snapshot.py` constrói snapshots multi-timeframe. `backend/agents/features.py` e `backend/smc_features.py` calculam indicadores e padrões. O que falta é um contrato explícito de causalidade e testes que o provem.

## Goals / Non-Goals

**Goals:**

- Tornar `available_at` explícito em cada feature e snapshot.
- Provar ausência de look-ahead com truncagem causal.
- Tratar DST e sessões de forma determinística.
- Falhar fechado quando a qualidade de dados é insuficiente.

**Non-Goals:**

- Adicionar ticks/L2 ou feeds pagos.
- Substituir o cache existente.
- Introduzir um novo broker.

## Decisions

### 1. `available_at` por feature, não só por barra

Cada feature declara quando ficou disponível. Uma swing high com N barras à direita só é usável após a confirmação.

**Porquê:** uma barra fechada pode conter uma feature que só é conhecida mais tarde.

**Alternativas:** assumir que toda a barra fechada está disponível — rejeitado por leakage em pivots.

### 2. Snapshot imutável com hash

O snapshot é construído uma vez por ciclo, com `snapshot_id` e hash; propostas referenciam-no.

**Porquê:** evita mutação retrospetiva e permite auditoria.

### 3. Validação fail-closed

Se `low > open`, NaN, duplicação, out-of-order ou warmup insuficiente, o timeframe é marcado inválido e os agentes que dependem dele não emitem proposta.

**Porquê:** o brief proíbe fabricar dados ou tratar dados incertos como válidos.

### 4. Sessões em IANA timezone

London/New York/UTC com `zoneinfo`; DST testado com datas de transição.

**Porquê:** labels de sessão inferidos de strings são frágeis.

### 5. Truncagem causal como teste de regressão

Para cada feature, calcular até `t` e comparar com o cálculo integral truncado em `t`. Sinais já disponíveis têm de coincidir.

**Porquê:** vectorização pode esconder look-ahead.

## Architecture

```mermaid
flowchart LR
  BARS[cTrader bars] --> VAL[Validate OHLC/gaps/dupes]
  VAL --> SNAP[Immutable snapshot]
  SNAP --> FEAT[Features with available_at]
  FEAT --> AG[Agents]
  AG --> PROP[Proposals reference snapshot_id]
  SNAP --> HASH[Snapshot hash]
```

## Failure handling

- Timeframe inválido → agentes dependentes `no_trade`; registar motivo.
- Dados stale → `no_trade`; não reutilizar snapshot antigo para nova proposta.
- Broker indisponível → snapshot parcial; preservar posições e proteção.

## Risks / Trade-offs

| Risco | Mitigação |
|---|---|
| Custo de calcular `available_at` em todas as features | Cache por barra e por definição |
| Compatibilidade com features existentes | Campos opcionais com default conservador |
| DST mal testado | Fixtures de transição e timezone explícita |
| Snapshot demasiado grande | Referências por ID e hash, não cópia profunda |

## Migration Plan

1. Adicionar o contrato aditivo e testes.
2. Migrar features para preencher `available_at`.
3. Ativar validação fail-closed por configuração.
4. Reexecutar replay e comparar resultados antes/depois.

**Rollback:** desativar a validação estrita e manter os campos; nenhum dado histórico é reescrito.

## Open Questions

- Qual o TTL de snapshot por timeframe?
- O operador aceita que warmup insuficiente bloqueie o agente em vez de degradar?
