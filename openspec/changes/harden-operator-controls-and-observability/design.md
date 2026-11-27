# Design

## Context

`backend/api/router.py` tem `_require_agent_mutation_key`, dormente quando `TRADEAGENT_API_KEY` está vazio. `latency_observability.py`, `protection_health.py`, `reconciliation_health.py` e `error_incident_report.py` já recolhem parte do estado. A UI tem `AgentsPanel`, `SystemPage` e `DashboardPage`.

O que falta é fail-closed, RBAC, alertas e runbooks.

## Goals / Non-Goals

**Goals:**

- Nenhuma mutação de produção sem auth.
- Estado operacional visível e honesto.
- Alertas independentes do processo.
- Runbooks executáveis.

**Non-Goals:**

- Publicar FastAPI diretamente sem proteção.
- Introduzir um serviço pago novo.
- Mostrar P&L não verificado como real.

## Decisions

### 1. Auth fail-closed em produção

Se o ambiente é produção e a chave não está configurada, o arranque de mutações é recusado.

**Porquê:** GAP-08.

### 2. RBAC mínimo

Quatro papéis, least privilege, audit de identidade e request ID.

**Porquê:** o brief exige RBAC conforme necessidade.

### 3. Watchdog independente

Um supervisor/heartbeat externo alerta se o processo morrer; o processo morto não pode alertar por si.

**Porquê:** 22.8 e TA-15.

### 4. Métricas por camada

Broker, dados, risco, execução, modelos, DB/outbox e host. Liveness ≠ readiness ≠ new-entry-ready.

**Porquê:** health não significa estratégia rentável.

### 5. UI honesta

Distinguir score heurístico, classificação e probabilidade calibrada; mostrar `NO_TRADE`, stale e incidentes.

**Porquê:** evitar falsa confiança.

### 6. Dry-run sem efeitos

Dry-run não muta broker nem portfolio.

**Porquê:** o brief exige dry-run por defeito.

## Architecture

```mermaid
flowchart LR
  UI[Trade/Build/System] --> API[API auth+RBAC]
  API --> ENG[Engine]
  ENG --> MET[Metrics/health]
  MET --> ALERT[Alerting]
  WATCH[External watchdog] --> ALERT
  ALERT --> OPS[Operator]
  ENG --> AUD[(Audit log)]
```

## Failure handling

- Auth ausente em produção → recusar mutação.
- Watchdog perde heartbeat → alerta independente.
- Métrica indisponível → `UNKNOWN`, não “ok”.
- UI sem dados → empty/stale, não dummy.

## Risks / Trade-offs

| Risco | Mitigação |
|---|---|
| Bloquear operação local | Modo development explícito |
| Alert fatigue | Dedup e rate limit, sem esconder P0 |
| Custo de observabilidade | Métricas locais |
| Complexidade RBAC | Quatro papéis mínimos |

## Migration Plan

1. Adicionar auth fail-closed atrás de ambiente.
2. Adicionar RBAC.
3. Adicionar métricas/alertas.
4. Adicionar runbooks.
5. Atualizar UI.

**Rollback:** manter auth em modo compatível apenas em development; produção nunca fica sem auth.

## Open Questions

- Qual o mecanismo de watchdog disponível no host?
- Quem são os operadores/admin iniciais?
