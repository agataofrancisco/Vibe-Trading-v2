# Spec Delta

## Purpose

Coordenar a análise multi-timeframe, as propostas dos três agentes, o Jev e a resolução de conflitos por símbolo.

## ADDED Requirements

### Requirement: Snapshot multi-timeframe

O sistema SHALL construir um snapshot de mercado por símbolo com os timeframes M1, M5, M15, H1, H4, D1 e W1.

#### Scenario: Snapshot completo

- **WHEN** todas as barras necessárias estão disponíveis
- **THEN** o snapshot contém cada timeframe com barras ordenadas e timestamps válidos

#### Scenario: W1 indisponível no broker

- **WHEN** o broker rejeita o timeframe W1
- **THEN** o sistema agrega W1 a partir de D1 e regista a origem no contexto da análise

### Requirement: Contrato de proposta

Cada agente SHALL emitir zero ou mais `TradeProposal` com agente, símbolo, timeframe, direção, entrada, stop, alvo, RR, confiança, quality score e features.

#### Scenario: Proposta válida

- **WHEN** um agente deteta um setup completo
- **THEN** a proposta contém níveis de entrada, stop e alvo coerentes com a direção e um RR positivo

#### Scenario: Sem setup

- **WHEN** um agente não deteta um setup válido
- **THEN** não emite proposta e regista o motivo

### Requirement: Agente Scalper

O Scalper SHALL analisar M1, M5 e M15 e emitir propostas baseadas em doji, rejeição, engulfing e liquidity sweep.

#### Scenario: Sweep com rejeição

- **WHEN** há sweep de liquidez seguido de rejeição e engulfing na direção oposta
- **THEN** o Scalper emite uma proposta com stop além do extremo do sweep

#### Scenario: Spread excessivo

- **WHEN** o spread excede o limite configurado
- **THEN** o Scalper não emite proposta

### Requirement: Agente Day Trader

O Day Trader SHALL analisar M15, H1 e H4 e emitir propostas baseadas em Power of Three, manipulação, deslocamento, BOS + FVG e alinhamento de EMAs.

#### Scenario: Power of Three em distribuição

- **WHEN** a fase Power of Three é `distribution` com deslocamento e BOS
- **THEN** o Day Trader emite uma proposta na direção do deslocamento

#### Scenario: Conflito com EMA H4

- **WHEN** a direção proposta contradiz a EMA 50 no H4
- **THEN** o Day Trader não emite proposta

### Requirement: Agente Swing

O Swing SHALL analisar H4, D1 e W1 e emitir propostas baseadas em tendência 50/200, estrutura semanal, Power of Three em D1/W1 e pullback de qualidade.

#### Scenario: Pullback em tendência

- **WHEN** a tendência D1 está alinhada e o preço faz pullback a uma zona de suporte válida
- **THEN** o Swing emite uma proposta na direção da tendência

#### Scenario: Preço demasiado estendido

- **WHEN** o preço está a mais de 2.5 ATR da EMA 50 em D1
- **THEN** o Swing não emite proposta

### Requirement: Limiares por agente

O sistema SHALL aplicar limiares mínimos de quality score e confiança por agente antes de considerar uma proposta.

#### Scenario: Proposta abaixo do limiar

- **WHEN** o quality score ou a confiança ficam abaixo do limiar do agente
- **THEN** a proposta é rejeitada e o motivo é persistido

### Requirement: Jev determinístico

O Jev SHALL calcular uma probabilidade, confiança, recomendação e size multiplier para cada proposta usando um scorer determinístico.

#### Scenario: Proposta forte

- **WHEN** a probabilidade determinística é igual ou superior ao limiar
- **THEN** a recomendação é `approve` com size multiplier 1.0

#### Scenario: Proposta marginal

- **WHEN** a probabilidade fica entre os limiares de redução e aprovação
- **THEN** a recomendação é `reduce` com size multiplier 0.5

### Requirement: Jev com Decisions API

O Jev MAY enriquecer o veredicto através do Jev Decisions API do OpenRouter, enviando um `state` sem preços e `questions` tipadas (Choice, Score, Noul). O sistema SHALL funcionar sem ele e SHALL nunca gerar ou alterar preços de entrada, stop ou alvo.

#### Scenario: Jev indisponível

- **WHEN** o OpenRouter falha, expira ou devolve uma resposta inválida
- **THEN** o sistema usa o veredicto determinístico e marca a origem como `fallback`

#### Scenario: Jev disponível

- **WHEN** o OpenRouter devolve respostas Choice/Score/Noul válidas dentro do timeout
- **THEN** o código compõe probabilidade, confiança, recomendação e size multiplier, e regista `signals`, modelo, latência e origem

#### Scenario: Estado sem preços

- **WHEN** o cliente envia o `state` para o Jev
- **THEN** `entry`, `stop_loss` e `take_profit` não estão presentes, e chaves de preço numa resposta são ignoradas

#### Scenario: Jev aprova mas os checks falham

- **WHEN** a Choice é `approve` mas `state_sufficient` ou `direction_supported` é inferior a 0.30
- **THEN** o código faz downgrade para `reject`; se regime, execução ou reward-to-risk estiverem fracos, faz downgrade para `reduce`

### Requirement: Analista qualitativo (DeepSeek) em modo hybrid

Em modo `hybrid`, o sistema MAY chamar um analista qualitativo opcional (`AGENT_ANALYST_ENABLED=1`) para enriquecer o veredicto com contexto narrativo e flags de risco. O analista SHALL devolver apenas JSON estruturado, SHALL nunca gerar ou alterar preços de entrada, stop ou alvo, e SHALL ser advisory: o código MAY usá-lo apenas para rebaixar a ação e o Risk Gate SHALL continuar a ser o único veto.

#### Scenario: Analista disponível e confirma

- **WHEN** o analista devolve JSON válido com recomendação `approve` e sem flags high
- **THEN** a ação composta do `hybrid` mantém a recomendação e `analyst` fica registado no veredicto

#### Scenario: Analista recomenda reject

- **WHEN** o analista devolve `recommendation=reject` e o híbrido estava `approve`
- **THEN** o código rebaixa para `reduce` (não veta diretamente) e regista o downgrade

#### Scenario: Flag de risco high

- **WHEN** o analista devolve pelo menos uma flag `severity=high`
- **THEN** a ação fica limitada a `reduce`

#### Scenario: Estado sem preços

- **WHEN** o cliente envia o estado para o analista
- **THEN** `entry`, `stop_loss` e `take_profit` não estão presentes, e chaves de preço numa resposta são ignoradas

#### Scenario: Analista indisponível

- **WHEN** o analista falha, expira ou devolve JSON inválido (mesmo com retry)
- **THEN** o veredicto `hybrid` (determinístico + Jev) é preservado e `analyst_fallback:<motivo>` é registado

### Requirement: Seleção única por símbolo

O Orchestrator SHALL selecionar no máximo uma proposta por símbolo por ciclo.

#### Scenario: Múltiplas propostas elegíveis

- **WHEN** dois agentes emitem propostas elegíveis para o mesmo símbolo
- **THEN** apenas uma é selecionada e as restantes são rejeitadas com motivo

### Requirement: Prioridade de timeframe

O Orchestrator SHALL priorizar o timeframe mais alto em caso de conflito de direção.

#### Scenario: Swing contra Scalper

- **WHEN** o Swing propõe long e o Scalper propõe short no mesmo símbolo
- **THEN** a proposta do Swing tem prioridade

#### Scenario: Override de timeframe menor

- **WHEN** o timeframe menor tem quality score igual ou superior a 75 e probabilidade Jev igual ou superior a 0.70
- **THEN** o Orchestrator pode autorizar a direção do timeframe menor, registando o override

### Requirement: Bloqueio do Scalper

O Orchestrator SHALL bloquear o Scalper quando existe uma posição aberta de Day Trader ou Swing na direção oposta.

#### Scenario: Posição Swing contrária

- **WHEN** existe uma posição Swing long aberta e o Scalper propõe short
- **THEN** o Scalper é rejeitado independentemente do score

### Requirement: Auditoria de rejeições

O sistema SHALL persistir cada proposta rejeitada com o motivo da rejeição.

#### Scenario: Rejeição por conflito

- **WHEN** uma proposta é rejeitada por conflito de direção
- **THEN** o registo contém o símbolo, agente, timeframe, direção e motivo `conflict_with_higher_timeframe`
