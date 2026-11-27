# Spec Delta

## Purpose

Garantir que mutações são autenticadas e autorizadas, que o estado operacional é observável e que a UI não apresenta métricas fictícias.

## ADDED Requirements

### Requirement: Fail-closed authentication for mutations

O sistema SHALL exigir autenticação para mutações de produção e SHALL falhar fechado quando a autenticação não está configurada em produção.

#### Scenario: Production without API key

- **GIVEN** ambiente de produção sem chave configurada
- **WHEN** uma mutação é tentada
- **THEN** a mutação é recusada
- **AND** o arranque inseguro é registado

#### Scenario: Local development

- **GIVEN** ambiente local/demo explicitamente marcado como development
- **WHEN** uma mutação é tentada sem chave
- **THEN** o comportamento é permitido e registado como development-only

### Requirement: Role-based authorization

O sistema SHALL aplicar RBAC mínimo (`viewer`, `research`, `operator`, `admin`) com least privilege e audit de identidade.

#### Scenario: Viewer attempts mutation

- **GIVEN** um utilizador com papel `viewer`
- **WHEN** tenta executar uma ordem ou alterar configuração
- **THEN** a ação é negada
- **AND** a tentativa é auditada

### Requirement: Operational health and metrics

O sistema SHALL expor métricas e health por camada, distinguindo liveness, readiness, recovery-only e new-entry-ready.

#### Scenario: Stale market data

- **GIVEN** dados de mercado stale
- **WHEN** o health é consultado
- **THEN** o estado não é `new-entry-ready`
- **AND** o motivo é explícito

#### Scenario: Unknown metric

- **GIVEN** uma métrica indisponível
- **WHEN** o health é apresentado
- **THEN** o estado é `UNKNOWN`
- **AND** não é apresentado como saudável

### Requirement: Independent watchdog and alerts

O sistema SHALL ter um watchdog independente do runtime e alertas acionáveis com dedup.

#### Scenario: Runtime process dies

- **GIVEN** o processo do runtime morre
- **WHEN** o watchdog deixa de receber heartbeat
- **THEN** um alerta independente é emitido
- **AND** o restart não reenvia ordens antigas

### Requirement: Operational runbooks

O projeto SHALL manter runbooks para restart, reconnect, token expiry, partial fill, unknown order, orphan position, stop rejected, DB indisponível, disco cheio, model outage, account switch, kill switch, rollback e recuperação manual.

#### Scenario: Stop rejected

- **GIVEN** um stop rejeitado pelo broker
- **WHEN** o operador segue o runbook
- **THEN** deteta, bloqueia entradas, protege, reconcilia, escala e recupera
- **AND** a evidência é registada

### Requirement: Honest operator UI

A UI SHALL mostrar conta, modo, arm, kill switch, risco, exposição e health, e SHALL NOT apresentar score heurístico como probabilidade calibrada nem métricas fictícias.

#### Scenario: No data

- **GIVEN** ausência de dados
- **WHEN** a UI renderiza
- **THEN** mostra empty/stale
- **AND** não inventa valores

#### Scenario: Unverified P&L

- **GIVEN** P&L não verificado pelo broker
- **WHEN** a UI mostra o trade
- **THEN** indica que é não verificado
- **AND** não o apresenta como realizado
