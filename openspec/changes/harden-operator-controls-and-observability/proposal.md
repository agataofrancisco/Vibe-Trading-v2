# Proposal

## Why

O guard `x-api-key` fica dormente quando `TRADEAGENT_API_KEY` está vazio, pelo que mutações de agente podem ficar sem autenticação. Não há RBAC, alertas acionáveis, watchdog independente nem runbooks completos para multi-agent. A UI mostra estado, mas não distingue sempre score heurístico de probabilidade calibrada nem garante que métricas não são fictícias. O brief v2.1 exige auth fail-closed, observabilidade e runbooks.

## What Changes

- Tornar autenticação obrigatória para mutações de produção, com falha fechada se a chave não estiver configurada.
- Adicionar RBAC mínimo (`viewer`, `research`, `operator`, `admin`), least privilege, audit de identidade e request ID.
- Definir métricas e health para broker/auth, heartbeat, quote age, gaps, reconciliação, posições desprotegidas, risco, reservas, execução, modelos, DB/outbox, disco e CPU/memória.
- Adicionar alertas acionáveis e um watchdog independente do runtime.
- Criar runbooks para restart, reconnect, token expiry, partial fill, unknown order, orphan position, stop rejected, DB indisponível, disco cheio, model outage, account switch, kill switch, rollback e recuperação manual.
- Garantir que a UI mostra conta/modo/arm/kill switch/risco/exposição/health e não apresenta métricas fictícias.
- Redigir segredos em logs e telemetria.

**BREAKING:** nenhuma para leitura; mutações passam a exigir auth quando configurada em produção. O comportamento local/demo sem chave é explicitamente `development-only`.

## Capabilities

### New Capabilities

- `operator-controls-observability`: autenticação fail-closed, RBAC, métricas, alertas, watchdog, runbooks e UI honesta.

### Modified Capabilities

Nenhuma.

## Impact

- **Código:** `backend/api/router.py`, `backend/services/{latency_observability,protection_health,reconciliation_health,error_incident_report}.py`, `frontend/src/pages/{SystemPage,DashboardPage}.tsx`, `frontend/src/components/AgentsPanel.tsx`.
- **Base de dados:** audit de identidade/request ID; sem migração destrutiva.
- **API:** autenticação e autorização; erros tipados.
- **Configuração:** `TRADEAGENT_API_KEY`, RBAC, thresholds de alerta.
- **Operação:** prontidão operacional e resposta a incidentes.
- **Documentação:** `docs/operations/`, `docs/ARCHITECTURE.md`.
