# Spec Delta

## ADDED Requirements

### Requirement: Minimal isolated crypto module

O sistema SHALL adicionar um módulo Crypto com feature flag, API, UI e carteira isoladas; SHALL preservar Forex e Alpaca, sem introduzir microserviços ou orquestradores obrigatórios.

#### Scenario: Disabled crypto

- **GIVEN** Crypto desactivado
- **WHEN** o backend arranca
- **THEN** nenhum worker Crypto inicia e Forex/Alpaca mantêm o comportamento anterior.

### Requirement: Two read-only data providers

O MVP SHALL usar Binance Spot público e GMGN Solana read-only, com limites, identidade, freshness e falhas explícitas; fornecedores adicionais SHALL NOT ser dependências obrigatórias.

#### Scenario: Provider unavailable

- **GIVEN** GMGN devolve 429 ou Binance não responde
- **WHEN** o worker tenta consultar o mercado
- **THEN** aplica backoff, regista falha e bloqueia novas entradas sem dados suficientes
- **AND** não activa fornecedor pago ou inventa dados.

### Requirement: Causal and deterministic strategy agents

Os dois agentes SHALL usar playbooks versionados, dados disponíveis à data, setup único, entrada após confirmação, regras de saída e fixtures. IA SHALL ser opcional e não controlar execução.

#### Scenario: Repeated setup or future data

- **GIVEN** o mesmo setup em barras consecutivas e dados futuros acrescentados ao dataset
- **WHEN** se reavalia uma decisão
- **THEN** não há reentrada duplicada e a decisão causal anterior não muda.

### Requirement: Risk and cost realistic simulation

O simulador SHALL respeitar saldo, quantidade mínima, notional, steps, custos, exposição, drawdown, reservas e saída não garantida. SHALL distinguir simulação indicativa e execução validada.

#### Scenario: Insufficient funds or unsafe token

- **GIVEN** uma carteira de 1 USD abaixo do mínimo ou um token de segurança desconhecida
- **WHEN** surge uma proposta
- **THEN** rejeita a entrada com reason code
- **AND** não altera o saldo.

#### Scenario: Liquidity disappears

- **GIVEN** uma posição DEX simulada cujo pool perde liquidez
- **WHEN** se tenta sair
- **THEN** não inventa fill ao stop
- **AND** regista exposição e valuation incerta ou conservadora.

### Requirement: Paper mode and credential isolation

O MVP SHALL NOT ter live executor, carteira privada, assinatura blockchain ou credenciais de produção. Testnet opcional SHALL usar credenciais e host exclusivos de Testnet. Segredos SHALL permanecer locais e nunca chegar a Git, frontend, logs ou LLM.

#### Scenario: Production credential or URL

- **GIVEN** uma configuração Testnet com host de produção ou uma solicitação de execução real
- **WHEN** o motor valida o ambiente
- **THEN** rejeita a operação sem enviar pedido de trading a produção.

### Requirement: Reproducible honest research

Backtests SHALL usar dados causais, custos, baselines, split cronológico e evidência reproduzível; SHALL marcar DEX discovery NOT_RUN se faltar universo point-in-time e SHALL NOT apresentar paper ou 72h como prova de edge.

#### Scenario: Only surviving tokens available

- **GIVEN** histórico apenas de tokens sobreviventes
- **WHEN** se pede backtest de descoberta de lançamentos
- **THEN** declara INSUFFICIENT_EVIDENCE ou NOT_RUN e recolhe dados prospectivos.

### Requirement: Persistent worker and web UI

O sistema SHALL disponibilizar start/stop do worker local, checkpoint, journal e interface web integrada com saldo virtual, dados, custos, métricas e rejeições.

#### Scenario: Worker restarts after simulated fill

- **GIVEN** um fill simulado persistido
- **WHEN** o worker reinicia e recebe o mesmo evento
- **THEN** saldo e posição não são aplicados duas vezes.

### Requirement: Existing governance and staged scope

O sistema SHALL manter os gates G0–G6, não utilizar evidência Crypto para aprovar Forex e não promover capital real automaticamente. Backlog SHALL NOT impedir conclusão técnica do MVP.

#### Scenario: Technical validation passes

- **GIVEN** testes técnicos e paper de 72h concluídos
- **WHEN** se avalia elegibilidade real
- **THEN** o MVP permanece paper-only
- **AND** uma nova change e aprovação explícita são necessárias para qualquer live integration.
