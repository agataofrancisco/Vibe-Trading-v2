# Spec Delta

## Purpose

Estabelecer uma única autoridade financeira com reserva atómica, sizing correto e invariantes de concorrência, sem duplicar decisão de risco.

## ADDED Requirements

### Requirement: Single risk authorization contract

O sistema SHALL emitir uma autorização financeira única por intenção, com `policy_version`, conta, ambiente, símbolo, `snapshot_id`, `proposal_id`, quantity, `reservation_id`, expiry e reason codes, validada no boundary final de execução.

#### Scenario: Missing critical data

- **GIVEN** equity, exposição, spread ou estado de posição indisponível
- **WHEN** a autorização é pedida
- **THEN** a intenção é rejeitada
- **AND** nenhuma ordem é enviada

#### Scenario: Account changes before dispatch

- **GIVEN** uma autorização emitida para a conta A
- **WHEN** a conta ativa muda para B antes do dispatch
- **THEN** o candidato é invalidado
- **AND** a ordem não é enviada

### Requirement: Atomic risk reservation

O sistema SHALL reservar risco atomicamente antes do dispatch e SHALL liquidar ou libertar a reserva de forma idempotente.

#### Scenario: Two concurrent proposals

- **GIVEN** dois ciclos concorrentes para o mesmo orçamento global
- **WHEN** ambos pedem autorização
- **THEN** apenas um obtém reserva dentro do limite
- **AND** o total reservado não excede o orçamento

#### Scenario: Duplicate settle

- **GIVEN** uma reserva já liquidada
- **WHEN** o mesmo `reservation_id` é liquidado novamente
- **THEN** o risco não é debitado duas vezes
- **AND** o estado permanece consistente

#### Scenario: Partial fill

- **GIVEN** um fill parcial
- **WHEN** a reserva é ajustada
- **THEN** apenas o risco efetivo é consumido
- **AND** o remanescente é libertado ou mantido conforme a política

### Requirement: Correct instrument sizing

O sistema SHALL calcular quantidade com `loss_per_unit` específico do instrumento, incluindo `contract_multiplier`, conversão de moeda, custos e slippage, arredondando para baixo ao step do broker.

#### Scenario: XAUUSD is not FX

- **GIVEN** um stop em XAUUSD
- **WHEN** a quantidade é derivada
- **THEN** o cálculo usa o contrato e a conversão de XAUUSD
- **AND** não usa pip value FX

#### Scenario: Below minimum volume

- **GIVEN** uma quantidade calculada abaixo do volume mínimo
- **WHEN** a ordem é avaliada
- **THEN** a ordem é rejeitada
- **AND** não é arredondada para cima

### Requirement: Single application of multipliers

O sistema SHALL aplicar o multiplicador do Jev e o multiplicador do Risk Gate no máximo uma vez cada.

#### Scenario: Jev and Risk Gate both reduce

- **GIVEN** Jev `size_multiplier=0.5` e Risk Gate `size_multiplier=0.5`
- **WHEN** o risco final é calculado
- **THEN** o risco é reduzido por ambos uma única vez
- **AND** o bridge não aplica novamente

### Requirement: Independent kill switch

O kill switch SHALL bloquear novas entradas e SHALL permitir gestão protetora e saídas seguras de posições existentes.

#### Scenario: Kill switch with open position

- **GIVEN** uma posição aberta e o kill switch ativo
- **WHEN** o sistema tenta abrir nova entrada
- **THEN** a entrada é bloqueada
- **AND** a proteção e o close seguro da posição continuam disponíveis
