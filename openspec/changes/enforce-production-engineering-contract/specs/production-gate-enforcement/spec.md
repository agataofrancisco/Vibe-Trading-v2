# Spec Delta

## Purpose

Tornar os gates G0–G6 sequenciais, verificáveis por máquina e impossíveis de contornar. Nenhum gate passa por contagem de tarefas, pela existência de código ou por uma declaração do agente.

## ADDED Requirements

### Requirement: Sequential gate definitions

O sistema SHALL avaliar os gates por esta ordem estrita: G0 Repository Integrity, G1 Quantitative Correctness, G2 Operational Safety, G3 Statistical Trading Edge, G4 Shadow & Demo Validation, G5 Production Release e G6 Live Eligibility. Um gate MUST NOT ser `PASS` se algum gate anterior não estiver em `PASS` para o mesmo commit e a mesma versão composta.

#### Scenario: G0 and G1 evidence

- **GIVEN** a definição dos gates
- **WHEN** G0 é avaliado
- **THEN** exige inventário, dependências pinadas, baseline de testes, OpenSpec strict, e `check_contract` e `check_task_evidence` sem violações
- **AND** G1 exige T001, T002, T019, T010, T011 e T020, o replay global como caminho de evidência e a consistência dos playbooks

#### Scenario: G2 and G3 evidence

- **GIVEN** a definição dos gates
- **WHEN** G2 é avaliado
- **THEN** exige T003, T004, T005, T006, T007, T008, T009, T012, T013, T014 e T018, mais dados cTrader reais read-only
- **AND** G3 exige Q1–Q12 em `PASS` e T015, T016 e T017

#### Scenario: G4 to G6 evidence

- **GIVEN** a definição dos gates
- **WHEN** G4 é avaliado
- **THEN** exige shadow em dados não vistos e Demo autorizado com fills, proteção, restart e reconciliação, com duração e amostra pré-aprovadas
- **AND** G5 exige auth/RBAC, isolamento Demo/Live, kill switch, audit durável, backup/restore, alertas, runbooks e rollback testados
- **AND** G6 exige aprovação humana explícita por conta, estratégia, versão, instrumentos, política de risco e cap de capital

#### Scenario: Skipping a gate

- **GIVEN** G2 em `FAIL`
- **WHEN** alguém pede a avaliação de G3
- **THEN** G3 fica `BLOCKED`, com o motivo `PREVIOUS_GATE_NOT_PASSED`

### Requirement: Gate verdict from evidence only

O veredicto de cada gate SHALL ser calculado por `scripts/evaluate_gates.py` a partir do registo de evidência, para o commit e a versão composta atuais. O veredicto MUST ser `PASS` só se todos os requisitos obrigatórios forem `PASS`. Qualquer `FAIL` dá `FAIL`. Qualquer `NOT_RUN`, `BLOCKED` ou `INSUFFICIENT_EVIDENCE` sem `FAIL` dá esse mesmo estado.

#### Scenario: Gate with one blocked requirement

- **GIVEN** todos os requisitos de G2 em `PASS` exceto o smoke test do provider de IA, em `BLOCKED` por falta de budget
- **WHEN** G2 é avaliado
- **THEN** G2 é `BLOCKED`
- **AND** o dossier nomeia a dependência e a ação necessária

#### Scenario: Manual override attempt

- **GIVEN** um ficheiro de dossier editado à mão para mostrar G3 `PASS`
- **WHEN** `evaluate_gates.py` corre
- **THEN** o veredicto recalculado substitui o valor editado
- **AND** a discrepância é registada como violação do contrato

### Requirement: Gate dossier per composite version

Cada avaliação SHALL produzir um dossier imutável com: gate, commit, versão composta (estratégia + modelo + política), lista de requisitos com estado e `evidence_id`, blockers, data e hash do dossier. Uma alteração material ao código, à configuração, ao modelo ou à política MUST invalidar os dossiers G1 e superiores dessa versão.

#### Scenario: Risk policy change after G3

- **GIVEN** uma versão com G3 `PASS`
- **WHEN** `risk_per_trade_pct` muda
- **THEN** os dossiers G3–G6 dessa versão ficam `INVALIDATED`

### Requirement: Live remains disarmed by default

Nenhuma tarefa, script, teste ou `apply` de change SHALL ativar negociação real, armar contas ou mudar `ctrader_autotrade` para Live. G6 MUST exigir uma aprovação humana registada fora do agente. Mesmo depois de G6, a release é instalada desarmada e o arm é uma ação explícita do operador.

#### Scenario: Agent attempts to arm

- **GIVEN** um agente de programação com todos os gates G0–G5 em `PASS`
- **WHEN** tenta armar a conta Live
- **THEN** a operação é recusada por falta de aprovação humana G6
- **AND** a tentativa é auditada

### Requirement: Readiness state vocabulary

O sistema SHALL usar estados de projeto distintos (`CODE_COMPLETE`, `OPERATIONALLY_READY`, `QUANTITATIVELY_VALIDATED`, `LIVE_ELIGIBLE`, `BLOCKED`) e MUST NOT derivar um a partir de outro. Por exemplo, `OPERATIONALLY_READY` não implica `QUANTITATIVELY_VALIDATED`.

#### Scenario: Operationally ready but not profitable

- **GIVEN** G0–G2 e G5 em `PASS` e G3 em `FAIL`
- **WHEN** o estado do projeto é reportado
- **THEN** o estado inclui `OPERATIONALLY_READY`
- **AND** exclui `QUANTITATIVELY_VALIDATED` e `LIVE_ELIGIBLE`
