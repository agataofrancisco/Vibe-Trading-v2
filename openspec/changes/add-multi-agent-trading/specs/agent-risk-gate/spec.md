# Spec Delta

## Purpose

Aplicar uma porta única de risco global antes de qualquer ordem multi-agente, protegendo o capital contra perdas excessivas, concentração e exposição correlacionada.

## ADDED Requirements

### Requirement: Porta única de risco

O sistema SHALL submeter todas as propostas multi-agente ao Risk Gate Global antes da execução.

#### Scenario: Proposta aprovada

- **WHEN** uma proposta cumpre todos os limites
- **THEN** o Risk Gate devolve `approved=true` com size multiplier

#### Scenario: Proposta rejeitada

- **WHEN** uma proposta viola qualquer limite duro
- **THEN** o Risk Gate devolve `approved=false` com o motivo e nenhuma ordem é enviada

### Requirement: Risco por trade e perda diária

O Risk Gate SHALL impor o risco máximo por trade e o limite de perda diária configurados.

#### Scenario: Limite de perda diária atingido

- **WHEN** a perda realizada do dia atinge o limite configurado
- **THEN** novas entradas são bloqueadas até ao dia seguinte ou a um reset explícito

#### Scenario: Risco por trade excedido

- **WHEN** o risco calculado da proposta excede o máximo por trade
- **THEN** a proposta é reduzida ou rejeitada

### Requirement: Drawdown desde high-water mark

O Risk Gate SHALL persistir snapshots de equity e calcular o drawdown a partir do high-water mark da conta.

#### Scenario: Drawdown dentro do limite

- **WHEN** o drawdown atual é inferior ao limite configurado
- **THEN** novas entradas continuam permitidas

#### Scenario: Drawdown acima do limite

- **WHEN** o drawdown atinge ou excede o limite configurado
- **THEN** o kill switch é ativado, novas entradas são bloqueadas e o evento é registado

### Requirement: Exposição total e correlacionada

O Risk Gate SHALL limitar a exposição total e a exposição por grupo de correlação.

#### Scenario: Exposição total excedida

- **WHEN** a nova ordem faria a exposição total exceder o máximo
- **THEN** a ordem é reduzida ou rejeitada

#### Scenario: Concentração em USD

- **WHEN** a nova ordem faria a exposição ao grupo USD exceder o máximo correlacionado
- **THEN** a ordem é rejeitada com o grupo identificado no motivo

### Requirement: Limites de posições e trades

O Risk Gate SHALL impor o número máximo de posições abertas, posições por símbolo e trades por dia.

#### Scenario: Máximo de posições abertas

- **WHEN** o número de posições abertas atinge o máximo
- **THEN** novas entradas são rejeitadas

#### Scenario: Máximo de trades diários

- **WHEN** o número de trades do dia atinge o máximo global
- **THEN** novas entradas são rejeitadas

### Requirement: Orçamento por agente

O Risk Gate SHALL impor risco máximo, trades por dia e posições concorrentes por agente.

#### Scenario: Orçamento do Scalper excedido

- **WHEN** o risco aberto atribuído ao Scalper atinge o seu orçamento
- **THEN** novas propostas do Scalper são rejeitadas ou reduzidas

#### Scenario: Agente desativado

- **WHEN** um agente está desativado na configuração
- **THEN** todas as suas propostas são rejeitadas

### Requirement: Spread e cooldown

O Risk Gate SHALL rejeitar propostas quando o spread excede o máximo configurado ou quando o símbolo está em cooldown.

#### Scenario: Spread excessivo

- **WHEN** o spread atual excede o máximo em basis points
- **THEN** a proposta é rejeitada

#### Scenario: Cooldown ativo

- **WHEN** o símbolo fechou uma posição dentro da janela de cooldown
- **THEN** novas entradas nesse símbolo são rejeitadas

### Requirement: Kill switch

O sistema SHALL bloquear novas entradas quando o kill switch está ativo, permitindo apenas exits e gestão de proteções.

#### Scenario: Kill switch manual

- **WHEN** o operador ativa o kill switch
- **THEN** todas as novas entradas são bloqueadas imediatamente

#### Scenario: Exit durante kill switch

- **WHEN** existe uma posição aberta e o kill switch está ativo
- **THEN** o sistema continua a permitir o fecho e a atualização de stop/alvo

### Requirement: Contrato de decisão de risco

O Risk Gate SHALL devolver uma decisão com `approve`, `reduce` ou `reject`, size multiplier, motivos e detalhes.

#### Scenario: Decisão de redução

- **WHEN** a proposta é válida mas excede ligeiramente um limite de exposição
- **THEN** o Risk Gate devolve `reduce` com um size multiplier entre 0 e 1

### Requirement: Fail closed

O Risk Gate SHALL falhar de forma conservadora quando faltam dados de conta, equity, exposição ou spread.

#### Scenario: Equity indisponível

- **WHEN** não é possível obter a equity da conta
- **THEN** novas entradas são rejeitadas e o motivo é registado

### Requirement: Auditoria de risco

O sistema SHALL persistir cada decisão de risco, os snapshots de equity e os eventos de kill switch.

#### Scenario: Decisão persistida

- **WHEN** o Risk Gate toma uma decisão
- **THEN** a decisão, os limites avaliados e os motivos ficam disponíveis para auditoria
