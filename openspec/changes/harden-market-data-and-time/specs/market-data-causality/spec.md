# Spec Delta

## Purpose

Garantir que snapshots, features e sessões são point-in-time, causalmente disponíveis e validados antes de alimentar agentes, risco ou replay.

## ADDED Requirements

### Requirement: Point-in-time snapshot contract

O sistema SHALL construir um snapshot imutável por símbolo e ciclo, com `schema_version`, `snapshot_id`, `mode`, `symbol`, `as_of`, `trigger_timeframe`, quote bid/ask com `available_at`, frames por timeframe, `feature_refs`, `data_quality` e `session`.

#### Scenario: Snapshot references closed bars only

- **GIVEN** barras M15 fechadas até `as_of`
- **WHEN** o snapshot é construído
- **THEN** cada frame declara `last_closed_at` e `status`
- **AND** nenhuma barra com `close_time > as_of` é incluída

#### Scenario: Snapshot is immutable

- **GIVEN** um snapshot publicado para um ciclo
- **WHEN** uma proposta é avaliada
- **THEN** a proposta referencia o `snapshot_id`
- **AND** o snapshot não é mutado retrospetivamente

### Requirement: Causal feature availability

Cada feature SHALL declarar `event_time`, `available_at`, `source_ids`, `definition_version` e `validity`, e SHALL NOT ser usada antes de `available_at`.

#### Scenario: Unconfirmed swing high

- **GIVEN** uma swing high que exige N barras de confirmação à direita
- **WHEN** ainda não existem N barras fechadas após o extremo
- **THEN** a feature não está disponível
- **AND** os agentes não a usam para gerar proposta

#### Scenario: Incomplete higher timeframe

- **GIVEN** uma barra H4 em formação
- **WHEN** o agente lê o contexto H4
- **THEN** a barra em formação é excluída
- **AND** o último H4 fechado é usado

### Requirement: Session and DST correctness

O sistema SHALL calcular sessões com timezones IANA e SHALL tratar transições DST de forma determinística.

#### Scenario: DST transition

- **GIVEN** uma data de transição DST em London ou New York
- **WHEN** a sessão é calculada
- **THEN** o resultado corresponde ao horário local real
- **AND** não há deslocamento de uma hora

#### Scenario: Market closed

- **GIVEN** mercado fechado ou símbolo suspenso
- **WHEN** o agente tenta analisar
- **THEN** devolve `no_trade` com motivo explícito

### Requirement: Data quality fail-closed

O sistema SHALL validar OHLC, NaN/Inf, duplicação, out-of-order, gaps, clock skew, volume e spread, e SHALL falhar fechado quando a qualidade é insuficiente.

#### Scenario: Invalid OHLC

- **GIVEN** uma barra com `low > open`
- **WHEN** a validação corre
- **THEN** o timeframe é marcado inválido
- **AND** os agentes dependentes não emitem proposta

#### Scenario: Insufficient warmup

- **GIVEN** menos barras do que o warmup mínimo
- **WHEN** o agente analisa
- **THEN** devolve `no_trade`
- **AND** não usa indicadores parcialmente calculados

### Requirement: Causal truncation parity

O sistema SHALL provar, por teste, que o cálculo de features até `t` coincide com o cálculo integral truncado em `t`.

#### Scenario: Prefix invariance

- **GIVEN** uma série completa e um corte em `t`
- **WHEN** as features são recalculadas apenas com dados até `t`
- **THEN** os valores já disponíveis coincidem com os da série completa
- **AND** nenhuma feature futura aparece no resultado
