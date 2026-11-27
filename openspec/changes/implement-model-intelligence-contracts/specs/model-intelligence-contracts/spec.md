# Spec Delta

## Purpose

Separar score local, Jev externo e analista qualitativo, com modos explícitos, composição monotónica e política de falha segura.

## ADDED Requirements

### Requirement: Distinct intelligence components

O sistema SHALL distinguir `LocalScorer`, `JevDecisionProvider` e `ReasoningProvider`, com contratos, rótulos e métricas separados.

#### Scenario: Local score is not win probability

- **GIVEN** um score local calculado pela sigmoid
- **WHEN** é apresentado na API ou UI
- **THEN** é rotulado como score heurístico
- **AND** não é apresentado como probabilidade de lucro

#### Scenario: Jev uses typed questions

- **GIVEN** uma chamada ao Jev externo
- **WHEN** o request é construído
- **THEN** usa o Decisions API com perguntas tipadas
- **AND** não usa `/chat/completions`

### Requirement: Versioned Jev question contract

O sistema SHALL usar um conjunto de perguntas Jev versionado, com IDs, tipos, domínio e rubricas, e SHALL rejeitar respostas inválidas ou vencidas.

#### Scenario: Invalid category

- **GIVEN** uma resposta Jev com uma categoria fora do domínio
- **WHEN** a resposta é validada
- **THEN** é rejeitada
- **AND** o fallback aprovado é usado ou a entrada é bloqueada

#### Scenario: Stale response

- **GIVEN** uma resposta associada a outro `snapshot_id`
- **WHEN** a resposta chega
- **THEN** não é reutilizada para a proposta atual

### Requirement: Analyst is price-free and downgrade-only

O analista SHALL receber estado sem preços absolutos, conta ou segredos, SHALL devolver JSON strict e SHALL apenas reter, reduzir, abster-se ou emitir rejeição advisory, nunca fazer upgrade.

#### Scenario: Analyst tries to upgrade

- **GIVEN** uma proposta rejeitada pelo score local
- **WHEN** o analista devolve `RETAIN`
- **THEN** a proposta continua rejeitada
- **AND** não há upgrade

#### Scenario: Analyst invents a price

- **GIVEN** uma resposta do analista com um campo de preço
- **WHEN** a resposta é validada
- **THEN** o campo é ignorado/rejeitado
- **AND** nenhum preço é usado

### Requirement: Explicit intelligence modes

O sistema SHALL suportar modos explícitos `DETERMINISTIC`, `JEV_SHADOW`, `ANALYST_SHADOW`, `HYBRID_SHADOW`, `JEV_ACTIVE`, `ANALYST_ACTIVE` e `HYBRID_ACTIVE`, e SHALL NOT permitir que shadow influencie execução.

#### Scenario: Shadow mode

- **GIVEN** o modo `HYBRID_SHADOW`
- **WHEN** uma proposta é avaliada
- **THEN** as avaliações são registadas
- **AND** a execução usa apenas o baseline determinístico

#### Scenario: Active mode without approval

- **GIVEN** um modo `*_ACTIVE` sem evidência aprovada
- **WHEN** o runtime arranca
- **THEN** o modo ativo é recusado
- **AND** permanece em shadow/deterministic

### Requirement: Monotonic composition

O sistema SHALL compor fatores de forma monotónica, com `risk_multiplier <= 1`, aplicação única por fator e sem melhorar um hard reject.

#### Scenario: Strong disagreement

- **GIVEN** score local `approve` e analista `REJECT_ADVISORY`
- **WHEN** a composição corre
- **THEN** a ação final é `reduce` ou `reject`
- **AND** nunca `approve`

#### Scenario: Missing provider

- **GIVEN** o provider de IA indisponível
- **WHEN** o modo ativo exige o provider
- **THEN** novas entradas dependentes são bloqueadas
- **AND** a proteção de posições existentes continua
