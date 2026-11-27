# Spec Delta

## Purpose

Garantir que a prontidão de produção é avaliada por evidência reproduzível, com um mapa de requisitos, uma baseline testável e uma decomposição de changes com dependências e gates.

## ADDED Requirements

### Requirement: Audit artifact with requirement traceability

O projeto SHALL manter `docs/production-readiness/00-audit.md` com um inventário de componentes e uma matriz que liga cada requisito do brief a estado, evidência, delta e gate.

#### Scenario: Requirement without implementation

- **GIVEN** um requisito do brief sem implementação localizável
- **WHEN** a auditoria é produzida
- **THEN** o requisito é classificado `MISSING`
- **AND** o delta necessário e o gate afetado são registados

#### Scenario: Module exists but test not executed

- **GIVEN** um módulo que implementa parcialmente um requisito
- **WHEN** não existe execução de teste nesta sessão
- **THEN** o estado é `PARTIAL` ou `NOT_RUN`
- **AND** não é apresentado como `VERIFIED`

### Requirement: Reproducible baseline evidence

O projeto SHALL registar cada comando de baseline com comando exato, commit, ambiente, resultado e duração, distinguindo `PASS`, `FAIL` e `NOT_RUN`.

#### Scenario: Test suite not run

- **GIVEN** um comando de baseline que não foi executado
- **WHEN** o relatório é escrito
- **THEN** o estado é `NOT_RUN`
- **AND** nenhuma conclusão de qualidade depende desse comando

#### Scenario: Test suite fails

- **GIVEN** um comando de baseline que falhou
- **WHEN** o relatório é escrito
- **THEN** o output integral e a falha preexistente são registados
- **AND** a falha não é ocultada nem o teste enfraquecido

### Requirement: Change decomposition and dependency DAG

O projeto SHALL manter `docs/production-readiness/01-roadmap.md` com a lista de changes, dependências, ordem, critérios de saída e gates G0–G6.

#### Scenario: Apply out of order

- **GIVEN** uma change cujas dependências não estão `CODE_COMPLETE`
- **WHEN** se tenta aplicá-la
- **THEN** a aplicação é bloqueada
- **AND** o roadmap indica a dependência em falta

### Requirement: Pre-registered quantitative protocol

O projeto SHALL manter `docs/production-readiness/02-quant-protocol.md` com label, split cronológico, ablation, custos, métricas, thresholds e testes de leakage fixados antes do holdout.

#### Scenario: Threshold changed after results

- **GIVEN** resultados observados no holdout
- **WHEN** se propõe alterar um threshold de passagem
- **THEN** é criada uma nova versão do protocolo com justificação
- **AND** o resultado anterior não é reescrito como sucesso

#### Scenario: Sample too small

- **GIVEN** menos de 300 oportunidades resolvidas
- **WHEN** se avalia a elegibilidade quantitativa
- **THEN** o estado permanece `DEMO/SHADOW`
- **AND** nenhuma alegação de rentabilidade é feita
