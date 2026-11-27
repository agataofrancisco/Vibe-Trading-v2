# Spec Delta

## Purpose

Validar o sistema em shadow, paper e Demo autorizada, com fault injection e evidência honesta, antes de qualquer decisão de release.

## ADDED Requirements

### Requirement: Shadow validation on unseen data

O sistema SHALL executar shadow em dados não vistos, sem ordens, registando decisões, rejeições, discordância e métricas, sem influenciar execução.

#### Scenario: Shadow does not execute

- **GIVEN** o modo shadow
- **WHEN** uma proposta é aprovada
- **THEN** nenhuma ordem é enviada
- **AND** a decisão é registada

#### Scenario: Shadow compared to baseline

- **GIVEN** shadow e baseline determinístico
- **WHEN** são comparados
- **THEN** usam os mesmos dados e custos
- **AND** as diferenças são reportadas

### Requirement: Paper validation with auto-trade disabled

O sistema SHALL validar em paper local com `multi_agent_enabled=true` e `ctrader_autotrade=false`, verificando uma posição por símbolo, SL/TP, journal, rejeições e isolamento.

#### Scenario: One position per symbol

- **GIVEN** duas propostas para o mesmo símbolo
- **WHEN** o paper executa
- **THEN** apenas uma posição líquida é criada
- **AND** a segunda é rejeitada/auditada

#### Scenario: Unexecuted proposal budget

- **GIVEN** uma proposta selecionada mas não executada
- **WHEN** o orçamento diário é calculado
- **THEN** não consome orçamento
- **AND** o estado é consistente

### Requirement: Authorized Demo validation

O sistema SHALL executar Demo apenas com autorização explícita, observando uma posição naturalmente qualificada, sem fabricar exposição.

#### Scenario: No qualified position

- **GIVEN** ausência de posição naturalmente qualificada
- **WHEN** a validação Demo é planeada
- **THEN** o estado é `BLOCKED_EXTERNAL`
- **AND** não é criada exposição artificial

#### Scenario: Demo order lifecycle

- **GIVEN** uma posição Demo autorizada
- **WHEN** a ordem é executada
- **THEN** o fill, SL/TP, reconciliação e close seguro são verificados
- **AND** não há ordens duplicadas

### Requirement: Fault injection and recovery

O sistema SHALL ser testado com falhas de rede, clock, DB, provider, broker, shutdown, ordering e concorrência.

#### Scenario: Restart with open position

- **GIVEN** uma posição protegida e um restart
- **WHEN** o sistema regressa
- **THEN** reconcilia antes de novas entradas
- **AND** a proteção permanece

#### Scenario: Broker disconnect

- **GIVEN** uma desconexão do broker
- **WHEN** o sistema deteta
- **THEN** alerta e mantém a proteção broker-side
- **AND** não promete controlo de mercado durante a desconexão

### Requirement: Honest test evidence

O projeto SHALL produzir `docs/production-readiness/tests-evidence.md` com PASS/FAIL/NOT_RUN, comandos, commit, ambiente e artefactos.

#### Scenario: Test not run

- **GIVEN** um teste que não foi executado
- **WHEN** o relatório é escrito
- **THEN** o estado é `NOT_RUN`
- **AND** não é contado como aprovado

### Requirement: Safe rollback with open position

Desativar MULTI com posição aberta SHALL devolver 409/guard equivalente e SHALL exigir flatten/reconcile autorizado, sem fechar implicitamente.

#### Scenario: Rollback with MULTI open

- **GIVEN** uma posição MULTI aberta
- **WHEN** o operador desativa MULTI
- **THEN** a operação devolve 409/guard
- **AND** a gestão protetora continua
- **AND** não há flatten implícito
