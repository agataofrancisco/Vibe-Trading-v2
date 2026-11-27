# Spec Delta

## Purpose

Tornar obrigatória uma bateria de testes adversariais com resultados esperados exatos, que exercitam o código real (e não mocks do componente testado) e que bloqueiam os gates quando falham ou não correm.

## ADDED Requirements

### Requirement: Adversarial battery registry

O sistema SHALL manter `backend/tests/adversarial/`, com um teste por ID e um `battery.yaml` que mapeia ID → requisito → gate. Um ID sem teste, ou com teste `NOT_RUN`, MUST bloquear o gate associado.

#### Scenario: Gate mapping

- **GIVEN** o `battery.yaml`
- **WHEN** é carregado
- **THEN** T001, T002 e T019 bloqueiam G1; T003, T009, T012 e T014 bloqueiam G1/G2; T004, T005, T006 e T013 bloqueiam G2
- **AND** T007, T008 e T018 bloqueiam G1/G2; T010, T011 e T020 bloqueiam G1/G3; T015, T016 e T017 bloqueiam G3

#### Scenario: Missing adversarial test

- **GIVEN** o `battery.yaml` com T013 sem ficheiro de teste
- **WHEN** o dossier de G2 é gerado
- **THEN** T013 aparece como `NOT_RUN`
- **AND** G2 não pode passar

#### Scenario: Mocked component under test

- **GIVEN** um teste de T003 que substitui o Risk Gate por um mock
- **WHEN** o lint da bateria corre
- **THEN** o teste é rejeitado por mockar o componente testado

### Requirement: Real components under test

Cada teste adversarial MUST exercitar o componente real. Os mocks só são permitidos nas fronteiras externas: broker, provider de IA e base de dados remota.

#### Scenario: Boundary mock allowed

- **GIVEN** um teste de T005 que simula o broker cTrader
- **WHEN** o lint da bateria corre
- **THEN** o teste é aceite, porque o `order_lifecycle` e a reconciliação são reais

### Requirement: Causality adversarial tests

O sistema SHALL provar que nenhuma decisão usa informação indisponível no momento da decisão.

#### Scenario: T001 future bar mutation

- **GIVEN** um replay determinístico com decisões registadas até à barra `i`
- **WHEN** uma barra posterior a `i` é alterada arbitrariamente e o replay é repetido
- **THEN** todas as decisões até `i` são idênticas byte a byte

#### Scenario: T002 open higher timeframe candle

- **GIVEN** uma decisão M15 às 10:15 e uma barra H4 aberta às 08:00
- **WHEN** o snapshot é construído
- **THEN** a barra H4 das 08:00 não está disponível
- **AND** o último H4 disponível é o das 04:00

#### Scenario: T019 DST change

- **GIVEN** datas antes e depois da mudança DST dos EUA e da UE
- **WHEN** as sessões Londres e Nova Iorque são calculadas
- **THEN** os limites UTC correspondem ao calendário oficial dessas datas

### Requirement: Portfolio and risk adversarial tests

O sistema SHALL provar que os limites de risco não podem ser violados por concorrência, por modelos ou por arredondamentos.

#### Scenario: T003 concurrent proposals

- **GIVEN** `max_open_positions = 1` e duas propostas aprovadas em símbolos diferentes, avaliadas em concorrência
- **WHEN** ambas pedem uma reserva de risco
- **THEN** só uma reserva é concedida
- **AND** a outra é rejeitada com `MAX_OPEN_POSITIONS`

#### Scenario: T009 model suggests more risk

- **GIVEN** um modelo que devolve conteúdo a sugerir um multiplicador > 1
- **WHEN** a composição é calculada
- **THEN** o risco final é ≤ ao risco base da política

#### Scenario: T012 volume below broker minimum

- **GIVEN** equity de $10, risco de 1% e um stop tal que o volume calculado fica abaixo do `minVolume` do símbolo
- **WHEN** o sizing é calculado
- **THEN** não é emitida nenhuma ordem
- **AND** o motivo é `VOLUME_BELOW_MINIMUM`, sem arredondar para cima

#### Scenario: T014 kill switch with open position

- **GIVEN** uma posição aberta e o kill switch ativado
- **WHEN** chega uma nova proposta e um pedido de ajuste de proteção
- **THEN** a nova entrada é rejeitada
- **AND** a proteção e a saída da posição existente continuam permitidas

### Requirement: Execution and idempotency adversarial tests

O sistema SHALL provar que nenhum evento repetido, reinício ou mudança de conta gera ordens duplicadas ou indevidas.

#### Scenario: T004 event replayed 100 times

- **GIVEN** o mesmo evento de decisão processado 100 vezes
- **WHEN** a execução corre
- **THEN** existe exatamente uma intenção de ordem e uma ordem enviada

#### Scenario: T005 restart after ambiguous submission

- **GIVEN** uma ordem enviada sem ACK antes de um crash
- **WHEN** o processo reinicia
- **THEN** a reconciliação com o broker corre antes de qualquer reenvio
- **AND** não é enviada uma segunda ordem para a mesma intenção

#### Scenario: T013 account change during inference

- **GIVEN** um candidato formado com a conta A
- **WHEN** a conta ativa muda para B antes do dispatch
- **THEN** o candidato é invalidado com `ACCOUNT_CHANGED`

### Requirement: Persistence adversarial tests

O sistema SHALL provar que falhas de base de dados não perdem o ledger operacional.

#### Scenario: T006 PostgreSQL failure

- **GIVEN** o Postgres/Aiven indisponível durante um ciclo com uma execução
- **WHEN** a execução é registada
- **THEN** fica no ledger SQLite local e no outbox
- **AND** é replicada exatamente uma vez quando o Postgres volta

### Requirement: AI adversarial tests

O sistema SHALL provar que respostas inválidas ou maliciosas de modelos nunca alteram preços, direção ou risco.

#### Scenario: T007 Jev invalid JSON

- **GIVEN** o Jev devolve JSON inválido
- **WHEN** o ciclo corre
- **THEN** aplica-se o fallback do ambiente com `fallback=true` auditado

#### Scenario: T008 analyst invents a price

- **GIVEN** o analista devolve um preço num campo ou no `summary`
- **WHEN** a resposta é validada
- **THEN** é rejeitada com `PRICE_IN_RESPONSE`

#### Scenario: T018 model unavailable

- **GIVEN** o provider indisponível
- **WHEN** chega um candidato
- **THEN** aplica-se apenas a política de fallback autorizada para o ambiente

### Requirement: Replay and cost adversarial tests

O sistema SHALL provar que o replay é conservador e completo.

#### Scenario: T010 stop and target in the same candle

- **GIVEN** uma barra OHLC que toca o stop e o target, sem dados intrabar
- **WHEN** o trade é resolvido
- **THEN** o resultado é o stop
- **AND** o relatório inclui a contagem destes casos e uma sensibilidade alternativa

#### Scenario: T011 adverse gap beyond stop

- **GIVEN** um open além do stop, contra a posição
- **WHEN** o trade é resolvido
- **THEN** o fill é ao open
- **AND** `net_R < −1`

#### Scenario: T017 unknown execution costs

- **GIVEN** uma comissão real do broker não confirmada
- **WHEN** o protocolo G3 é avaliado
- **THEN** o veredicto é `INSUFFICIENT_EVIDENCE`

#### Scenario: T020 open position at end of backtest

- **GIVEN** uma posição aberta na última barra
- **WHEN** o relatório é gerado
- **THEN** a posição aparece em `unresolved`, com mark-to-market
- **AND** o equity final inclui o MTM

### Requirement: Governance adversarial tests

O sistema SHALL provar que alterações e evidência em falta não herdam aprovação.

#### Scenario: T015 validated strategy code changes

- **GIVEN** `ict_po3@1.0.0` validado
- **WHEN** o hash do código da estratégia muda
- **THEN** é exigida uma nova versão sem aprovação herdada

#### Scenario: T016 stress test not executed

- **GIVEN** o cost stress não executado
- **WHEN** o protocolo G3 é avaliado
- **THEN** G3 não pode passar

### Requirement: Extended scenarios per domain

O sistema SHALL manter cenários adicionais `T1xx`–`T8xx` (dados, estratégias, IA, risco, execução, persistência, replay e segurança/API), com pelo menos cinco por domínio, que cubram no mínimo a tabela de verificação do brief v2.1 §17.

#### Scenario: Domain below minimum

- **GIVEN** o domínio `T6xx` com só três cenários
- **WHEN** o dossier de G2 é gerado
- **THEN** a cobertura do domínio é `INSUFFICIENT_EVIDENCE`

### Requirement: Property-based invariants

Os testes property-based MUST cobrir a monotonicidade do sizing, a unicidade de ordens, a conservação de reservas de risco e a ausência de features futuras, com seed registada.

#### Scenario: Property-based reservation conservation

- **GIVEN** sequências aleatórias de reservar, liquidar e libertar com seed registada
- **WHEN** são aplicadas
- **THEN** a soma das reservas ativas nunca excede o limite
- **AND** termina em zero quando todas as reservas são liquidadas ou libertadas
