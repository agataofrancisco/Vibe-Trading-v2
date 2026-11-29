# Spec Delta

## Purpose

Impedir a degradação arquitetural típica do desenvolvimento assistido por IA (camadas violadas, ficheiros gigantes, duplicação) com verificações determinísticas no CI que só permitem melhorar.

## ADDED Requirements

### Requirement: Layer contracts

O CI SHALL verificar, por AST de todos os imports (incluindo os de dentro de funções), que os módulos puros (`domain`, `core`, estratégias, features, estatística) não importam I/O, rede nem SDKs de broker, que os SDKs de broker só são importados atrás da fronteira de broker, e que nenhum módulo abaixo da API importa `backend.api`.

#### Scenario: Domain imports adapter

- **GIVEN** `backend/domain/models.py`
- **WHEN** importa `backend.adapters.ctrader`
- **THEN** `test_architecture_layers.py` falha
- **AND** a mensagem indica o módulo, o import proibido e a ação de reparação

#### Scenario: Broker SDK outside adapters

- **GIVEN** um módulo em `backend/services/`
- **WHEN** importa `ctrader_open_api` ou o SDK Alpaca
- **THEN** o gate falha

### Requirement: Agent decision modules stay off I/O

Os módulos de decisão em `backend/agents/` SHALL NOT importar `services`, `storage`, `adapters`, `api` nem `ctrader_client`. Os módulos *shell* que orquestram I/O SHALL estar listados com o motivo, numa lista que só encolhe.

#### Scenario: Agent reaches for storage

- **GIVEN** `backend/agents/orchestrator.py`
- **WHEN** importa `backend.storage.repositories`
- **THEN** o gate falha e pede para passar o valor a partir do chamador

### Requirement: File size budget with ratchet

Ficheiros novos SHALL ter no máximo 500 linhas. Ficheiros existentes acima do limite SHALL estar num baseline com o tamanho atual e SHALL NOT crescer acima dele.

#### Scenario: Large file grows

- **GIVEN** `backend/services/execution_engine.py` com baseline de 2375 linhas
- **WHEN** um commit o leva a 2400 linhas
- **THEN** o gate falha
- **AND** o repair hint sugere extrair a lógica nova para um módulo próprio

#### Scenario: Large file shrinks

- **GIVEN** um ficheiro reduzido abaixo do seu baseline
- **WHEN** `python scripts/code_budgets.py --update` corre
- **THEN** o baseline é atualizado para o novo valor e nunca para cima

### Requirement: Duplication ratchet

O CI SHALL medir blocos duplicados de 8 ou mais linhas significativas em código de produção e SHALL falhar quando aparece um bloco duplicado que não está registado no baseline.

#### Scenario: Copy-paste added

- **GIVEN** um baseline de duplicação
- **WHEN** um commit duplica um bloco de 12 linhas entre dois serviços
- **THEN** o gate falha com os dois locais identificados

### Requirement: Actionable failures

Cada gate SHALL correr localmente com o mesmo comando do CI e SHALL imprimir, por falha, o ficheiro, a regra e a ação de reparação esperada.

#### Scenario: Agent self-repair

- **GIVEN** um agente de IA cujo código viola um contrato de camadas
- **WHEN** corre `python -m pytest backend/tests/test_architecture_layers.py backend/tests/test_code_budgets.py`
- **THEN** recebe a regra violada e a ação de reparação
- **AND** o resultado é determinístico (o mesmo input produz o mesmo output)
