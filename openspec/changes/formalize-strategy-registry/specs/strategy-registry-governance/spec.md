# Spec Delta

## Purpose

Garantir que cada estratégia e detector tem uma definição versionada, causal e reproduzível, e que alterações materiais invalidam evidência antiga.

## ADDED Requirements

### Requirement: Versioned strategy definition

Cada estratégia ou detector SHALL ter uma `StrategyDefinition` com `strategy_id`, `version`, mercados, timeframes, sessões, parâmetros, warmup, condições necessárias, trigger causal, invalidação, construção de entry/stop/target, expiry, custos, política de conflito, reason codes e testes.

#### Scenario: Strategy without version

- **GIVEN** uma estratégia sem `version`
- **WHEN** o registry tenta carregá-la
- **THEN** o carregamento é recusado
- **AND** a estratégia não entra no runtime

#### Scenario: Detector uses future bars

- **GIVEN** um detector que usa uma barra com `close_time > decision_time`
- **WHEN** a validação de causalidade corre
- **THEN** o detector é rejeitado
- **AND** o motivo é registado

### Requirement: Composite version manifest

O projeto SHALL manter um manifesto composto que ligue `strategy+model+policy` a hashes SHA-256, parâmetros, universo, política de execução/risco, model IDs/revisões, prompts e calibração.

#### Scenario: Prompt changes

- **GIVEN** uma versão elegível com um prompt registado
- **WHEN** o prompt muda
- **THEN** a versão composta muda
- **AND** a evidência anterior deixa de ser válida para a nova versão

#### Scenario: Manifest reproducible

- **GIVEN** o mesmo código, parâmetros e modelos
- **WHEN** o manifesto é gerado duas vezes
- **THEN** os hashes coincidem
- **AND** a versão é reproduzível

### Requirement: Evidence invalidation on material change

Uma alteração material de código, parâmetros, modelo, prompt, calibração ou política SHALL invalidar a evidência relevante e manter a nova versão em shadow/paper até passar os gates.

#### Scenario: Source hash changes

- **GIVEN** uma estratégia `eligible` cujo SHA-256 muda
- **WHEN** a nova versão é registada
- **THEN** nasce `draft`
- **AND** não herda a evidência da versão anterior
- **AND** o histórico da versão anterior é preservado

#### Scenario: Paper version attempts Live

- **GIVEN** uma estratégia em `paper`
- **WHEN** se tenta executar contra conta Live
- **THEN** a nova entrada é negada, mesmo com arm ativo
- **AND** a proteção/saída de posições existentes continua disponível

### Requirement: Preserve single-strategy behavior

O registry SHALL preservar `sma_cross`, `rsi_reversal` e `breakout` e o comportamento das linhas single-strategy.

#### Scenario: Single-strategy regression

- **GIVEN** uma watchlist com uma estratégia single-strategy
- **WHEN** o registry é atualizado
- **THEN** a estratégia continua a executar como antes
- **AND** os testes de regressão passam
