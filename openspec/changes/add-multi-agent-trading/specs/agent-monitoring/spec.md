# Spec Delta

## Purpose

Registar propostas, decisões e resultados por agente, calcular métricas de performance e detetar degradação de edge para alimentar o Orchestrator e o Jev.

## ADDED Requirements

### Requirement: Persistência de propostas e decisões

O sistema SHALL persistir cada proposta, veredicto Jev, decisão do Orchestrator, decisão de risco e motivo de rejeição.

#### Scenario: Proposta registada

- **WHEN** um agente emite uma proposta
- **THEN** é criado um registo com símbolo, agente, timeframe, direção, níveis, scores, features e contexto

#### Scenario: Rejeição registada

- **WHEN** uma proposta é rejeitada
- **THEN** o registo contém o motivo e a fase em que foi rejeitada

### Requirement: Métricas por agente

O sistema SHALL calcular, por agente, trades, wins, losses, win rate, expectancy em R, profit factor, drawdown máximo em R, tempo médio de posição, slippage e Brier score.

#### Scenario: Fecho de posição

- **WHEN** uma posição multi-agente é fechada
- **THEN** as métricas diárias do agente são atualizadas com o resultado em R

#### Scenario: Consulta de performance

- **WHEN** o operador consulta a performance de um agente
- **THEN** o sistema devolve as métricas agregadas do período pedido

### Requirement: Deteção de degradação de edge

O sistema SHALL avaliar a expectancy numa janela móvel de 20 trades e SHALL reduzir ou desativar o agente quando a expectancy degrada.

#### Scenario: Expectancy negativa

- **WHEN** a expectancy é negativa com pelo menos 20 trades na janela
- **THEN** o size multiplier do agente é reduzido para 0.5 e é registado um incidente de warning

#### Scenario: Degradação severa

- **WHEN** a expectancy é inferior a -0.2R com pelo menos 20 trades na janela
- **THEN** o agente é desativado e é registado um incidente de erro

#### Scenario: Recuperação

- **WHEN** o agente acumula 10 trades positivos consecutivos ou o operador faz override
- **THEN** o agente pode voltar ao tamanho normal

### Requirement: Feedback para decisões

O Orchestrator e o Jev SHALL usar a performance recente do agente para ajustar o quality score e a probabilidade.

#### Scenario: Agente em degradação

- **WHEN** o agente está em degradação
- **THEN** as suas propostas recebem um multiplicador de performance inferior a 1.0

#### Scenario: Agente saudável

- **WHEN** o agente tem expectancy positiva na janela
- **THEN** o multiplicador de performance é 1.0

### Requirement: Calibração do Jev

O sistema SHALL comparar a probabilidade prevista pelo Jev com o resultado real e calcular Brier score por agente e por origem.

#### Scenario: LLM sem melhoria

- **WHEN** a camada LLM não melhora o Brier score após 50 amostras
- **THEN** a camada LLM fica em modo advisory-only

#### Scenario: Calibração determinística

- **WHEN** existem amostras suficientes
- **THEN** a tabela de calibração determinística é atualizada sem alterar preços de propostas

### Requirement: API de observabilidade

O sistema SHALL expor endpoints para status dos agentes, propostas recentes, performance e configuração.

#### Scenario: Status dos agentes

- **WHEN** o operador consulta `/api/agents/status`
- **THEN** recebe agentes ativos, modo Jev, último ciclo e resumo de performance

#### Scenario: Propostas recentes

- **WHEN** o operador consulta `/api/agents/proposals`
- **THEN** recebe propostas com veredicto, decisão e motivo de rejeição

### Requirement: Auditoria de kill switch

O sistema SHALL registar todos os eventos de kill switch com ator, motivo, timestamp e estado anterior.

#### Scenario: Kill switch automático

- **WHEN** o drawdown atinge o limite
- **THEN** o evento é registado com o drawdown calculado e o limite aplicado

#### Scenario: Reset manual

- **WHEN** o operador faz reset do kill switch
- **THEN** o reset é registado com ator e timestamp

### Requirement: Consistência de dados

O sistema SHALL garantir que propostas, decisões e resultados são correlacionáveis por `proposal_id` e que falhas de persistência não resultam em execução sem registo durável.

#### Scenario: SQLite ocupado

- **WHEN** a persistência falha por SQLite ocupado antes da execução
- **THEN** a execução é bloqueada e o incidente é registado

#### Scenario: Correlação completa

- **WHEN** uma proposta é executada e fechada
- **THEN** é possível seguir a cadeia proposta, decisão, intent, posição e resultado
