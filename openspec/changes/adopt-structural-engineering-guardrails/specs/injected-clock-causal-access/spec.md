# Spec Delta

## Purpose

Tornar o tempo uma dependência explícita e o acesso a dados futuros estruturalmente impossível no replay e na research, para que o mesmo código produza o mesmo resultado com o mesmo stream de eventos.

## ADDED Requirements

### Requirement: Single injected clock

O sistema SHALL obter a hora atual exclusivamente através de uma interface `Clock` injetada, e SHALL NOT chamar `datetime.now`, `datetime.utcnow`, `time.time`, `date.today` ou `pd.Timestamp.now` fora de `backend/core/clock.py`.

#### Scenario: Wall clock in new code

- **GIVEN** um ficheiro de produção que não está na allowlist de relógio
- **WHEN** contém uma chamada a `datetime.now()`
- **THEN** `backend/tests/test_wall_clock_guard.py` falha
- **AND** a mensagem indica o ficheiro, a linha e a substituição por `clock.now()`

#### Scenario: Allowlist only shrinks

- **GIVEN** a allowlist `backend/tests/wall_clock_allowlist.txt`
- **WHEN** um commit acrescenta uma entrada
- **THEN** o gate falha
- **AND** remover entradas é sempre aceite

#### Scenario: Naive UTC convention

- **GIVEN** qualquer implementação de `Clock`
- **WHEN** `now()` é chamado, mesmo que tenha sido configurado com um `datetime` tz-aware
- **THEN** devolve um `datetime` UTC naive, a convenção de todo o código (`utcnow_naive`)

### Requirement: Deterministic replay clock

O replay SHALL usar um `ReplayClock` avançado apenas pelo kernel de eventos, e SHALL ser monotónico.

#### Scenario: Same events, same result

- **GIVEN** o mesmo stream de eventos, a mesma configuração e a mesma seed
- **WHEN** o replay é executado duas vezes
- **THEN** os intents, fills e métricas são idênticos byte a byte

#### Scenario: Clock moving backwards

- **GIVEN** um `ReplayClock` em `t`
- **WHEN** o kernel tenta avançar para `t' < t`
- **THEN** é levantado um erro
- **AND** o replay é abortado como ordenação inválida

### Requirement: Market data gateway refuses the future

Todo o acesso a barras, quotes e features em replay e research SHALL passar por um `MarketDataGateway` que devolve apenas registos com `available_at <= clock.now()`, e SHALL levantar `FutureDataAccessError` para pedidos explícitos além de `clock.now()`.

#### Scenario: Future bar requested

- **GIVEN** um gateway com o relógio em `2026-10-28T13:00Z`
- **WHEN** uma estratégia pede barras até `2026-10-28T14:00Z`
- **THEN** é levantado `FutureDataAccessError`
- **AND** não há truncagem silenciosa

#### Scenario: Unconfirmed pivot

- **GIVEN** um pivot cuja confirmação à direita só existe em `t+k`
- **WHEN** o gateway é consultado em `t`
- **THEN** o pivot não é devolvido

#### Scenario: Prefix invariance

- **GIVEN** um dataset completo e o mesmo dataset truncado em `t`
- **WHEN** as features são calculadas até `t` pelo gateway
- **THEN** os valores são idênticos nas duas execuções

### Requirement: Live and replay show agents the same bars

O snapshot ao vivo SHALL entregar aos agentes apenas barras com `abertura + duração <= clock.now()`, usando a mesma função que o driver de replay. O engine SHALL passar aos agentes `now` igual ao fecho da última barra fechada do timeframe de trigger.

#### Scenario: Forming bar returned by the broker

- **GIVEN** o broker devolve barras M15 até 13:45 (aberta) e o relógio marca 13:52
- **WHEN** o snapshot ao vivo é construído
- **THEN** os agentes veem barras só até à de 13:30
- **AND** o preço da barra de 13:45 fica disponível apenas para marcar posições (`forming_close`)

#### Scenario: Only a forming bar

- **GIVEN** um timeframe cujo único dado é a barra em formação
- **WHEN** o snapshot é construído
- **THEN** esse timeframe é reportado como degradado e não é entregue aos agentes

#### Scenario: Same instant, same bars

- **GIVEN** os mesmos dados e o mesmo instante de decisão
- **WHEN** se compara o snapshot ao vivo com o snapshot do driver de replay
- **THEN** as barras de cada timeframe são idênticas

#### Scenario: Decision time at bar close

- **GIVEN** a última barra fechada M1 abriu às 08:00
- **WHEN** o engine corre o ciclo multi-agente
- **THEN** os agentes recebem `now = 08:01`, como no replay

### Requirement: Validated feature registry for generated logic

Agentes LLM e estratégias geradas SHALL só poder invocar features de um registo com contrato causal, e SHALL NOT aceder a dados brutos fora do gateway.

#### Scenario: Planted leaky feature

- **GIVEN** uma feature que expõe o retorno do dia seguinte, existente no código mas fora do registo
- **WHEN** um loop LLM ou uma estratégia gerada a tenta usar
- **THEN** a chamada devolve um erro estruturado
- **AND** nenhum trial com métricas é produzido
- **AND** um teste adversarial fixa este comportamento
