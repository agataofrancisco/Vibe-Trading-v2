# Spec Delta

## Purpose

Ter um único motor de eventos partilhado por backtest, walk-forward, shadow e runtime, para que a evidência e a execução corram o mesmo código e os motores redundantes deixem de divergir.

## ADDED Requirements

### Requirement: One event kernel

O sistema SHALL ter exatamente um kernel de eventos (`GlobalReplayEngine`), e todos os caminhos que produzem intents ou métricas (backtest, walk-forward, ablation, shadow) SHALL usá-lo. Só os adaptadores de dados e de broker variam por modo.

#### Scenario: Redundant engine reintroduced

- **GIVEN** o kernel único
- **WHEN** um módulo novo implementa o seu próprio loop de eventos sobre barras para produzir trades
- **THEN** o contrato `import-linter` ou a revisão de não-delegação falha
- **AND** o módulo tem de ser reescrito como adaptador do kernel

#### Scenario: Same core in replay and runtime

- **GIVEN** a mesma sequência de eventos fornecida pelo adaptador de replay e por um adaptador de runtime simulado
- **WHEN** ambos correm o pipeline
- **THEN** os intents produzidos são idênticos

### Requirement: Golden parity before removal

Nenhum motor existente SHALL ser removido sem um teste golden que fixe os resultados do kernel numa fixture determinística e um catálogo das diferenças face ao motor antigo, cada uma explicada.

#### Scenario: Unexplained difference

- **GIVEN** o kernel e `pipeline_replay` na mesma fixture
- **WHEN** existe uma diferença de trades não catalogada
- **THEN** a remoção é bloqueada

#### Scenario: Known defect difference

- **GIVEN** a diferença "fill no close do sinal" em `pipeline_replay`
- **WHEN** é catalogada como defeito do motor antigo
- **THEN** a diferença é aceite
- **AND** o golden fixa o comportamento do kernel

### Requirement: Redundant engines retired

`pipeline_replay.py` SHALL ser removido, e quem o usava SHALL passar a usar `run_agent_replay`. Os módulos que não são motores de eventos (`confluence_replay.py`, cohort de decisões gravadas) mantêm-se. Os diagnósticos que o kernel ainda não suporta (`walk_forward.py` e `replay.py`, agente contra estratégia clássica) SHALL ficar numa lista que só encolhe, e o resultado deles SHALL NOT contar como evidência.

#### Scenario: Evidence script after migration

- **GIVEN** `backend/run_backtest_real.py`
- **WHEN** é executado
- **THEN** usa `run_agent_replay` dentro de `evaluate_candidate`
- **AND** não importa `pipeline_replay`

#### Scenario: Shared pieces extracted

- **GIVEN** o modelo de custos e o estado de carteira que viviam em `pipeline_replay.py`
- **WHEN** o motor é removido
- **THEN** existem uma única vez em `backend/agents/replay_state.py`, sem cópia

### Requirement: Ablation arms run the real pipeline

O `QuantEvaluator` SHALL correr cada braço de ablation com os agentes reais através do kernel. Um braço que precise de um modelo externo sem cliente configurado SHALL ficar `BLOCKED`, e SHALL NOT correr, ser registado ou ser apresentado como resultado. Se o braço primário estiver `BLOCKED`, o veredicto SHALL ser `BLOCKED`.

#### Scenario: DeepSeek arm without client

- **GIVEN** o grupo primário F (Jev + DeepSeek) sem clientes configurados
- **WHEN** a avaliação corre
- **THEN** o holdout de F tem `state = BLOCKED`
- **AND** P1–P8 ficam `BLOCKED` e `quantitatively_validated` é falso

#### Scenario: Agents are consulted

- **GIVEN** o braço A
- **WHEN** corre
- **THEN** as métricas vêm do driver de agentes (incluem `decisions` e `orchestrator_rejected`)

### Requirement: Orchestrator rejections are observable

O driver do kernel SHALL registar cada proposta rejeitada pelo orchestrator, com os motivos, e SHALL expor a contagem por motivo nas métricas.

#### Scenario: Jev threshold too high

- **GIVEN** `jev_min_probability = 0.99`
- **WHEN** a replay corre
- **THEN** não há trades
- **AND** `metrics.orchestrator_reasons.below_jev_probability > 0`
