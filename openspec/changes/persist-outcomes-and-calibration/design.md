# Design

## Context

`jev_db.py` tem `JevStore` e `JevTradeOutcome` com fallback em memória. O SQLite é o ledger operacional. O PostgreSQL Aiven é dedicado a outcomes/analytics. `confidence_calibration.py` já existe. O que falta é durabilidade e calibração.

## Goals / Non-Goals

**Goals:**

- Nenhum outcome perdido ou duplicado.
- `recent_expectancy` causal e isolado.
- Calibração reproduzível e versionada.

**Non-Goals:**

- Migrar todo o ledger para PostgreSQL.
- Treinar modelos no runtime.
- Auto-promover coeficientes.

## Decisions

### 1. Outbox durável

Toda escrita de outcome passa por SQLite (outbox) e é replicada para PostgreSQL; o estado é `PENDING`, `SENT`, `FAILED`.

**Porquê:** um outage do Aiven não pode perder outcomes.

### 2. Identidade de outcome

Chave por `environment + account + broker_position_id/deal_id + close_sequence`; dedup idempotente.

**Porquê:** evita duplicação em retries e fechos parciais.

### 3. Maturação explícita

Um outcome só fica `available_at` quando o trade fecha e os custos são conhecidos. `recent_expectancy` filtra por `available_at <= decision_at`.

**Porquê:** evita leakage e contaminação de folds.

### 4. Calibração temporal

Platt/isotonic apenas com amostra suficiente, validação temporal e regularização; holdout intocado.

**Porquê:** o brief proíbe calibrar no holdout e inferir significância com 10/50 trades.

### 5. Sem auto-promoção

A calibração gera uma versão candidata; a promoção exige change, replay, shadow e aprovação.

**Porquê:** TA-05 e TA-10.

## Architecture

```mermaid
flowchart LR
  T[Closed trade] --> OB[(SQLite outbox)]
  OB -->|replicate| PG[(PostgreSQL outcomes)]
  PG --> Q[recent_expectancy]
  Q --> J[Jev context]
  PG --> CAL[Calibration]
  CAL --> CAND[Candidate version]
  CAND -->|review| PROMO[Promotion]
```

## Failure handling

- PostgreSQL indisponível → manter outbox `PENDING`; não bloquear proteção; bloquear novas entradas se o modo exigir memória.
- Duplicado → ignorar; registar.
- Outcome imaturo → não usar.
- Calibração insuficiente → `insufficient_evidence`.

## Risks / Trade-offs

| Risco | Mitigação |
|---|---|
| Outbox cresce | Retenção e compactação |
| Duplicação | Chave única e idempotência |
| Contaminação de folds | Filtro `available_at` e namespace |
| Overfitting de calibração | Validação temporal e regularização |

## Migration Plan

1. Criar tabelas e outbox.
2. Migrar `jev_trade_outcomes` existentes com dedup.
3. Ativar replicação.
4. Implementar calibração offline.
5. Só depois permitir que a calibração influencie decisões, em shadow.

**Rollback:** manter SQLite como fonte; desativar replicação.

## Open Questions

- Qual a retenção de outcomes (meses)?
- Quem aprova a versão de calibração?
