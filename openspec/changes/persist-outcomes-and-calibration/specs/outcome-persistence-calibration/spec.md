# Spec Delta

## Purpose

Garantir que outcomes fechados são duráveis, deduplicados, causalmente disponíveis e usados numa calibração versionada que nunca se auto-promove.

## ADDED Requirements

### Requirement: Durable outcome ledger

O sistema SHALL persistir cada outcome fechado com `open_at`, `close_at`, `available_at`, P&L/R líquido, risco inicial real, custos, model version e label.

#### Scenario: Unclosed trade

- **GIVEN** um trade ainda aberto
- **WHEN** o ledger é consultado
- **THEN** o trade não é contado como win/loss
- **AND** é reportado como unresolved/censored

#### Scenario: Partial close

- **GIVEN** um fecho parcial
- **WHEN** o outcome é consolidado
- **THEN** a quantidade residual e os custos são refletidos
- **AND** não é criado um outcome duplicado

### Requirement: Idempotent outbox replication

O sistema SHALL replicar outcomes de SQLite para PostgreSQL através de um outbox durável e idempotente, com replay após indisponibilidade.

#### Scenario: PostgreSQL unavailable

- **GIVEN** o PostgreSQL indisponível
- **WHEN** um trade fecha
- **THEN** o outcome fica `PENDING` no outbox local
- **AND** não é perdido
- **AND** é replicado quando o serviço regressa

#### Scenario: Duplicate replication

- **GIVEN** o mesmo outcome enviado duas vezes
- **WHEN** o PostgreSQL processa
- **THEN** apenas uma linha é criada
- **AND** a duplicação é registada

### Requirement: Causal recent expectancy

O sistema SHALL calcular `recent_expectancy` apenas com outcomes cujo `available_at` é anterior ou igual ao `decision_at`, sem misturar folds, símbolos, agentes, modos ou versões.

#### Scenario: Future outcome

- **GIVEN** um outcome que fecha depois da decisão
- **WHEN** `recent_expectancy` é calculado
- **THEN** esse outcome é excluído
- **AND** não há leakage

#### Scenario: Mixed versions

- **GIVEN** outcomes de versões diferentes
- **WHEN** a expectativa é calculada
- **THEN** apenas a versão relevante é usada
- **AND** a mistura é reportada se inevitável

### Requirement: Versioned calibration

O sistema SHALL calibrar com labels definidos, dados point-in-time, validação temporal e regularização, reportando Brier, log loss, reliability e ECE.

#### Scenario: Insufficient sample

- **GIVEN** uma amostra insuficiente para calibrar
- **WHEN** a calibração é tentada
- **THEN** o resultado é `insufficient_evidence`
- **AND** nenhum threshold é alterado

#### Scenario: Calibration candidate

- **GIVEN** uma calibração válida
- **WHEN** é produzida
- **THEN** gera uma versão candidata
- **AND** não é promovida automaticamente

### Requirement: No auto-reactivation after edge degradation

Um agente desativado por degradação de edge SHALL NOT ser reativado automaticamente; a requalificação SHALL usar evidência shadow separada e aprovação explícita, e outcomes simulados SHALL NOT contar como trades broker fechados.

#### Scenario: Disabled agent

- **GIVEN** um agente desativado por expectancy negativa
- **WHEN** o sistema continua a operar
- **THEN** o agente não cria novos trades próprios
- **AND** pode recolher evidência em shadow separado
- **AND** não é reativado em Live sem aprovação

#### Scenario: Simulated outcome

- **GIVEN** um outcome de replay ou simulação
- **WHEN** a performance do agente é calculada
- **THEN** não é contado como trade broker fechado
- **AND** a origem é registada
