# Spec Delta

## Purpose

Definir um contrato de engenharia não negociável, um modelo de estados de evidência e uma definição de concluído que impeçam implementações superficiais, critérios de sucesso fixos no código e tarefas concluídas sem prova reproduzível.

## ADDED Requirements

### Requirement: Contract precedence

As regras desta capability SHALL ter precedência sobre as restantes instruções do projeto sempre que haja conflito sobre conclusão ou evidência. Uma violação de qualquer regra MUST bloquear a conclusão da change afetada até ser corrigida.

#### Scenario: Conflicting instruction

- **GIVEN** uma instrução noutra fonte que permite marcar uma tarefa sem testes
- **WHEN** a tarefa é revista
- **THEN** prevalece a Definition of Done desta capability

### Requirement: No placeholders or hardcoded success

Os caminhos críticos (dados, features, estratégias, IA, orquestração, risco, execução, replay, avaliação quantitativa e gates) MUST NOT conter placeholders, TODOs ou critérios de sucesso fixos no código. O verificador `scripts/check_contract.py` SHALL detetá-los.

#### Scenario: Hardcoded success criterion detected

- **GIVEN** um critério de avaliação definido como `passed = True` sem cálculo
- **WHEN** `scripts/check_contract.py` corre
- **THEN** reporta a violação com ficheiro e linha
- **AND** a change que contém o critério não pode ser marcada como concluída

### Requirement: Completion requires reproducible evidence

O sistema MUST NOT marcar uma tarefa como concluída só porque o código existe. Também MUST NOT declarar prontidão para produção enquanto algum critério crítico estiver por verificar. Cada requisito concluído SHALL ter evidência reproduzível.

#### Scenario: Code exists without evidence

- **GIVEN** um módulo implementado sem nenhum registo de evidência `PASS`
- **WHEN** a tarefa correspondente é revista
- **THEN** a tarefa permanece `[ ]`

### Requirement: Test and data integrity

O sistema MUST NOT alterar testes apenas para acomodar comportamento incorreto. Também MUST NOT usar dados de mercado sintéticos como evidência de rentabilidade, nem fabricar preços de execução, spreads, fills ou metadados do broker.

#### Scenario: Test weakened to pass

- **GIVEN** um commit que altera um valor esperado num teste existente
- **WHEN** o diff não referencia uma alteração de requisito ou de spec
- **THEN** a revisão marca o commit como violação
- **AND** o teste original é reposto até haver justificação

#### Scenario: Fabricated broker metadata

- **GIVEN** um `minVolume` escrito à mão no código em vez de vir dos metadados cTrader
- **WHEN** a evidência de sizing é avaliada
- **THEN** é rejeitada com `FABRICATED_BROKER_DATA`

### Requirement: Risk and model integrity

O sistema MUST NOT substituir silenciosamente inferência de modelo externo por scoring determinístico. Também MUST NOT enfraquecer políticas de risco para aumentar a frequência de trades ou melhorar resultados de backtest, nem ajustar parâmetros com dados de holdout.

#### Scenario: Risk relaxed to improve backtest

- **GIVEN** uma configuração de evidência G3 com `loss_streak_limit=0` ou `jev_min_probability` abaixo do valor de produção
- **WHEN** o relatório é gerado
- **THEN** o relatório é marcado `research_only`
- **AND** não conta como evidência G3

### Requirement: No duplicated infrastructure

O sistema MUST NOT duplicar infraestrutura existente (lifecycle, Risk Gate, ledger, registry, replay) sem uma migração justificada e documentada na change.

#### Scenario: Second risk authority

- **GIVEN** um novo módulo que toma decisões de risco paralelas ao Risk Gate
- **WHEN** a change é revista
- **THEN** é rejeitada até haver migração documentada para uma autoridade única

### Requirement: No real-money activation

Nenhuma tarefa, script, teste ou `apply` SHALL ativar negociação com dinheiro real.

#### Scenario: Apply does not arm live

- **GIVEN** a aplicação de qualquer tarefa desta change
- **WHEN** termina
- **THEN** `ctrader_autotrade` e o modo Live mantêm os valores anteriores e desarmados

### Requirement: Evidence status model

Cada requisito, teste e critério SHALL ter exatamente um destes estados: `PASS`, `FAIL`, `NOT_RUN`, `BLOCKED` ou `INSUFFICIENT_EVIDENCE`. Nenhuma agregação MUST tratar `NOT_RUN`, `BLOCKED` ou `INSUFFICIENT_EVIDENCE` como `PASS`.

#### Scenario: Aggregation with one not run criterion

- **GIVEN** cinco critérios `PASS` e um critério `NOT_RUN`
- **WHEN** o veredicto agregado é calculado
- **THEN** o veredicto é `NOT_RUN`
- **AND** `quantitatively_validated` é `false`

#### Scenario: Pass requires artifact

- **GIVEN** um teste executado com o resultado esperado mas sem artefacto com hash
- **WHEN** é registado
- **THEN** é rejeitado como `PASS`

#### Scenario: Blocked requires named dependency

- **GIVEN** um teste marcado `BLOCKED`
- **WHEN** o registo não tem `blocker` com a dependência externa e a ação necessária
- **THEN** o registo é rejeitado

#### Scenario: Insufficient evidence

- **GIVEN** um protocolo executado com amostra abaixo do mínimo pré-registado
- **WHEN** o critério de amostra é avaliado
- **THEN** o estado é `INSUFFICIENT_EVIDENCE`, e não `PASS` nem `FAIL`

### Requirement: Reproducible evidence registry

O sistema SHALL manter um registo de evidência append-only com `evidence_id`, `requirement_ref`, `test_ids`, comando exato, commit ou hash de snapshot, ambiente, timestamps, estado, artefactos com SHA-256 e blocker. Os relatórios de evidência MUST ser gerados a partir do registo, e não editados à mão.

#### Scenario: Evidence bound to commit

- **GIVEN** uma evidência `PASS` registada no commit A
- **WHEN** o código coberto pela evidência muda no commit B
- **THEN** a evidência fica `stale` para o commit B
- **AND** o requisito volta a `NOT_RUN` até nova execução

#### Scenario: Dirty worktree evidence

- **GIVEN** uma execução sobre um worktree com alterações não commitadas
- **WHEN** a evidência é registada
- **THEN** inclui `dirty_snapshot_sha256`
- **AND** não é aceite para gates G3 ou superiores

### Requirement: Definition of done

Uma tarefa SHALL ser marcada `[x]` só com o código no caminho ativo, os testes do requisito em `PASS` no commit atual, o `evidence_id` na própria linha da tarefa e nenhuma violação do contrato. `scripts/check_task_evidence.py` MUST falhar perante um `[x]` sem `evidence_id` válido.

#### Scenario: Module exists but is not wired

- **GIVEN** um módulo `global_replay.py` com testes unitários a passar
- **WHEN** o caminho de evidência G3 (`run_backtest_real.py`) não o usa
- **THEN** a tarefa "unificar replay" não pode ser marcada como concluída

#### Scenario: Checkbox without evidence

- **GIVEN** uma linha `- [x] 3.2 ...` sem `evidence_id`
- **WHEN** `check_task_evidence.py` corre
- **THEN** falha com o caminho da change e o número da tarefa

### Requirement: Executed cost stress criterion

O critério P6 (cost stress) de `quant_evaluation.py` MUST ser calculado por re-execução com custos agravados. Enquanto não for executado, o seu estado SHALL ser `NOT_RUN`. Esta correção é pré-requisito de qualquer nova avaliação G3.

#### Scenario: Cost stress not executed

- **GIVEN** uma avaliação sem re-execução com custos agravados
- **WHEN** o protocolo é avaliado
- **THEN** P6 tem estado `NOT_RUN`
- **AND** `quantitatively_validated` é `false`

### Requirement: Evidence backtest uses global replay

A evidência G3 MUST ser produzida pelo `GlobalReplayEngine`, com entrada no próximo quote/barra executável. `run_backtest_real.py` SHALL ser migrado. O `pipeline_replay` fica apenas para diagnóstico e paridade.

#### Scenario: Evidence from per-symbol replay

- **GIVEN** um relatório produzido pelo `pipeline_replay`
- **WHEN** é submetido como evidência G3
- **THEN** é rejeitado com `NON_EVIDENCE_ENGINE`

### Requirement: No duplicate trades per bar

O replay e o runtime MUST NOT produzir dois trades para o mesmo `proposal_id` nem para a mesma combinação `symbol + agent + strategy_version + bar_close`.

#### Scenario: Duplicate trade in same bar

- **GIVEN** um replay sobre XAUUSD M15 de 2026-10-28
- **WHEN** duas propostas idênticas são geradas na barra das 13:00
- **THEN** só uma é executada
- **AND** a segunda é registada como `duplicate_rejected`

### Requirement: Task reconciliation across open changes

Os `tasks.md` das 12 changes de production readiness SHALL ser reconciliados com o código e com o registo de evidência antes de nova avaliação G3.

#### Scenario: Code present, tasks unmarked

- **GIVEN** a change `secure-research-and-promotion` com módulos criados e 0 tarefas marcadas
- **WHEN** a reconciliação corre
- **THEN** cada tarefa fica `[x]` com `evidence_id`, ou `[ ]` com uma nota sobre o código existente e o que falta
