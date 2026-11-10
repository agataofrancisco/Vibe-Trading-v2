# Spec Delta

## Purpose

Entregar propostas aprovadas ao execution engine existente com uma posição líquida por símbolo, idempotência e preservação dos guards de paper e cTrader.

## ADDED Requirements

### Requirement: Execução apenas de propostas aprovadas

O execution engine SHALL aceitar ordens multi-agente apenas quando a proposta foi aprovada pelo Risk Gate.

#### Scenario: Proposta aprovada

- **WHEN** o Risk Gate devolve `approved=true`
- **THEN** a proposta é convertida em análise executável e entregue ao caminho de execução existente

#### Scenario: Proposta rejeitada

- **WHEN** o Risk Gate devolve `approved=false`
- **THEN** nenhuma ordem é criada nem enviada ao broker

### Requirement: Posição líquida por símbolo

O sistema SHALL usar uma única posição líquida por símbolo para o modo multi-agente.

#### Scenario: Scalper e Swing no mesmo símbolo

- **WHEN** existe uma posição aberta no símbolo
- **THEN** novas propostas do mesmo símbolo são tratadas como update, flip ou rejeição, nunca como uma segunda posição independente

#### Scenario: Chave de posição multi-agente

- **WHEN** uma proposta é executada
- **THEN** a posição é registada com a chave de símbolo e timeframe `MULTI`, mantendo o timeframe real na análise e na auditoria

### Requirement: Idempotência de propostas

O sistema SHALL gerar um `proposal_id` determinístico e SHALL impedir a execução duplicada da mesma proposta.

#### Scenario: Reprocessamento do mesmo ciclo

- **WHEN** o mesmo ciclo é reprocessado com a mesma proposta
- **THEN** a proposta já executada não é executada novamente

#### Scenario: Proposta com o mesmo id

- **WHEN** já existe um registo com o mesmo `proposal_id`
- **THEN** o sistema reutiliza o registo e não cria uma nova ordem

### Requirement: Dimensionamento final

O execution engine SHALL aplicar o size multiplier do Risk Gate e o orçamento de risco do agente ao dimensionamento final.

#### Scenario: Redução de tamanho

- **WHEN** o Risk Gate devolve size multiplier 0.5
- **THEN** o tamanho final da ordem é metade do tamanho base calculado

#### Scenario: Orçamento do agente

- **WHEN** o agente tem um orçamento de risco inferior ao tamanho base
- **THEN** o tamanho é limitado pelo orçamento do agente

### Requirement: Preservação dos guards existentes

A execução multi-agente SHALL preservar os guards existentes de lifecycle, stops, conta, readiness, proteção, reconciliação e audit.

#### Scenario: Conta não pronta

- **WHEN** a conta cTrader não está autenticada, verificada ou pronta para execução
- **THEN** a ordem é diferida ou rejeitada conforme o comportamento existente

#### Scenario: Proteção não verificada

- **WHEN** o broker abre a posição mas não confirma stop e alvo
- **THEN** o fail-safe existente é aplicado

### Requirement: Spread e slippage

O execution engine SHALL verificar o spread antes da submissão e registar slippage entre preço pedido e preço preenchido.

#### Scenario: Spread acima do limite

- **WHEN** o spread no momento da execução excede o máximo configurado
- **THEN** a ordem é rejeitada e o motivo é registado

#### Scenario: Slippage registado

- **WHEN** a ordem é preenchida
- **THEN** a diferença entre preço pedido e preenchido é registada para métricas

### Requirement: Live trading guard

O sistema SHALL manter o requisito de arm explícito para execução em conta Live.

#### Scenario: Conta Live não armada

- **WHEN** a conta ativa é Live e não está armada pelo operador
- **THEN** nenhuma ordem multi-agente é enviada ao broker

#### Scenario: Conta Demo

- **WHEN** a conta ativa é Demo e os guards de execução estão satisfeitos
- **THEN** a ordem pode ser enviada ao broker

### Requirement: Auditoria de execução

O sistema SHALL registar a proposta, a decisão de risco, o intent, o resultado da execução e a posição resultante.

#### Scenario: Execução com sucesso

- **WHEN** uma ordem é aceite pelo broker
- **THEN** o registo liga `proposal_id`, intent, posição local e posição do broker
