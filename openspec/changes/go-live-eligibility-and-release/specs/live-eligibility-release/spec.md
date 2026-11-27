# Spec Delta

## Purpose

Garantir que a passagem para capital real é uma decisão humana, baseada em evidência por gate, com release desarmada, limites explícitos, suspensão e rollback.

## ADDED Requirements

### Requirement: Gate dossier with evidence

O projeto SHALL manter `GO_LIVE_REPORT.md` com evidência por gate G0–G6, incluindo comando, resultado, data, commit e artefacto, e SHALL usar `NOT_RUN` ou `BLOCKED` quando não há execução.

#### Scenario: Missing gate evidence

- **GIVEN** um gate sem evidência reproduzida
- **WHEN** o dossier é avaliado
- **THEN** o gate é `NOT_RUN` ou `BLOCKED`
- **AND** a release não é elegível

#### Scenario: Claim without artifact

- **GIVEN** uma afirmação de aprovação sem artefacto
- **WHEN** o dossier é revisto
- **THEN** a afirmação não é aceite
- **AND** o gate permanece aberto

### Requirement: Release installed disarmed

A release SHALL instalar-se desarmada, com `LIVE_ARMED=false`, auto-trade desligado e kill switch ativo, e o arm SHALL ser volátil.

#### Scenario: Restart after arm

- **GIVEN** uma release armada
- **WHEN** o processo reinicia
- **THEN** a release volta desarmada
- **AND** não envia novas entradas Live até novo arm explícito

#### Scenario: Fresh install

- **GIVEN** uma instalação nova
- **WHEN** o sistema arranca
- **THEN** nenhuma ordem Live é enviada
- **AND** o estado é desarmado

### Requirement: Human approval external to the agent

O arm Live SHALL exigir aprovação humana registada com identidade, timestamp, janela, instrumentos, cap de capital e política de risco, e o agente SHALL NOT se auto-aprovar.

#### Scenario: Agent attempts self-approval

- **GIVEN** um pedido de arm originado pelo agente
- **WHEN** não existe aprovação humana válida
- **THEN** o arm é recusado
- **AND** a tentativa é auditada

#### Scenario: Approval expired

- **GIVEN** uma aprovação fora da janela
- **WHEN** o arm é tentado
- **THEN** o arm é recusado
- **AND** o sistema permanece desarmado

### Requirement: No live order to prove readiness

A aceitação SHALL usar Demo, shadow e fault injection, e SHALL NOT enviar uma ordem Live para demonstrar que o sistema funciona.

#### Scenario: Acceptance test attempts live order

- **GIVEN** um teste de aceitação
- **WHEN** tenta enviar uma ordem Live
- **THEN** o teste é recusado
- **AND** a evidência é obtida em Demo/shadow

### Requirement: Suspension and rollback

O sistema SHALL suspender entradas e desarmar perante incidente P0 ou critério definido, mantendo proteção e reconciliação, e SHALL permitir rollback para a release anterior.

#### Scenario: Unprotected position

- **GIVEN** uma posição sem proteção verificada
- **WHEN** o sistema deteta
- **THEN** novas entradas são suspensas
- **AND** a proteção/close seguro é acionado
- **AND** o incidente é registado

#### Scenario: Rollback with open position

- **GIVEN** uma posição Live aberta
- **WHEN** se faz rollback
- **THEN** a posição é gerida/reconciliada
- **AND** não é fechada implicitamente

### Requirement: Material change invalidates eligibility

Uma alteração material de código, conta, modelo, prompt, estratégia, calibração, política de risco ou configuração SHALL invalidar a elegibilidade e desarmar a release.

#### Scenario: Model changes after approval

- **GIVEN** uma release aprovada
- **WHEN** o modelo ou prompt muda
- **THEN** a elegibilidade é invalidada
- **AND** a release é desarmada
- **AND** é exigida nova aprovação

### Requirement: Restricted rollout and no profit guarantee

O rollout SHALL começar com o menor tamanho, universo limitado e limites conservadores, e o projeto SHALL NOT declarar rentabilidade garantida.

#### Scenario: First live window

- **GIVEN** a primeira janela Live aprovada
- **WHEN** o sistema opera
- **THEN** usa o menor tamanho e o universo aprovado
- **AND** os resultados são revistos na janela definida

#### Scenario: Profit claim

- **GIVEN** um pedido para declarar o sistema rentável
- **WHEN** não existe evidência G3 aprovada
- **THEN** a alegação é recusada
- **AND** o estado permanece não comprovado

### Requirement: Acceptance scenario coverage

O dossier SHALL mapear cada cenário TA-01…TA-15 do brief a uma spec/teste executado no SHA exato, com `PASS`, `FAIL` ou `BLOCKED`, e SHALL NOT aceitar cobertura apenas documental.

#### Scenario: TA without executed test

- **GIVEN** um cenário TA sem teste executado no SHA atual
- **WHEN** o dossier é avaliado
- **THEN** o cenário é `BLOCKED`
- **AND** a release não é elegível

#### Scenario: Historical CI on an older SHA

- **GIVEN** CI verde num SHA anterior
- **WHEN** o SHA atual divergiu
- **THEN** a evidência é marcada como histórica
- **AND** os testes são reexecutados no SHA atual antes de `PASS`

