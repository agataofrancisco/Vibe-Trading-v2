# Spec Delta

## Purpose

Garantir que código gerado é tratado como untrusted, isolado ou bloqueado, e que a promoção para o runtime confiável é governada e auditável.

## ADDED Requirements

### Requirement: Generated code is untrusted

O sistema SHALL tratar código gerado como untrusted e SHALL NOT importá-lo no processo com segredos, broker ou acesso a rede.

#### Scenario: Auto-save to trusted registry

- **GIVEN** código gerado guardado automaticamente
- **WHEN** o runtime tenta carregá-lo
- **THEN** o carregamento é recusado
- **AND** é exigida revisão e promoção

#### Scenario: Generated code reaches broker

- **GIVEN** código gerado sem promoção
- **WHEN** se tenta executar
- **THEN** não tem acesso ao broker
- **AND** não tem credenciais

### Requirement: OS-level sandbox or explicit block

O sistema SHALL executar código gerado num sandbox com isolamento de SO (sem rede, non-root, FS read-only, temp efémero, limites de CPU/memória/PID/tempo) ou SHALL bloquear a execução arbitrária.

#### Scenario: Sandbox unavailable

- **GIVEN** um host sem isolamento de SO
- **WHEN** se tenta executar código gerado
- **THEN** a execução é recusada
- **AND** não há fallback in-process

#### Scenario: Resource exhaustion

- **GIVEN** código que excede CPU, memória, PIDs ou tempo
- **WHEN** o sandbox deteta
- **THEN** o processo é terminado
- **AND** o incidente é auditado

### Requirement: Lifecycle preservation

O sistema SHALL preservar `draft → backtested → validated → paper → eligible` e `retired`, com evidência por versão.

#### Scenario: Hash changes

- **GIVEN** uma versão elegível
- **WHEN** o SHA-256 do código muda
- **THEN** a nova versão nasce `draft`
- **AND** não herda evidência

#### Scenario: Paper to Live

- **GIVEN** uma estratégia em `paper`
- **WHEN** se tenta executar em Live
- **THEN** a nova entrada é negada
- **AND** a proteção de posições existentes continua

### Requirement: Auditable promotion

Cada promoção SHALL registar operador, motivo, SHA-256, janela, métricas e política versionada.

#### Scenario: Promotion without record

- **GIVEN** uma promoção sem registo
- **WHEN** o runtime valida a versão
- **THEN** a versão não é elegível
- **AND** a promoção é recusada

### Requirement: HOLD and FLAT semantics

O sistema SHALL distinguir `HOLD` (não fecha) de `FLAT` (intenção explícita de saída com pathway determinístico).

#### Scenario: HOLD does not close

- **GIVEN** um sinal `HOLD`
- **WHEN** o runtime processa
- **THEN** nenhuma posição é fechada
- **AND** nenhuma ordem é criada

#### Scenario: FLAT without pathway

- **GIVEN** um sinal `FLAT`
- **WHEN** não existe pathway determinístico de saída
- **THEN** o sinal é rejeitado
- **AND** o motivo é auditado
