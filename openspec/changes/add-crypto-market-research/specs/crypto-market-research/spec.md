# Spec Delta

## ADDED Requirements

### Requirement: Isolated crypto workspace

O sistema SHALL disponibilizar Crypto como módulo separado com feature flag, rotas, estratégia, carteira e dados próprios, preservando Forex/cTrader e Alpaca.

#### Scenario: Crypto disabled

- **GIVEN** Crypto desactivado
- **WHEN** a aplicação arranca e executa Forex
- **THEN** não inicia worker Crypto nem altera comportamento Forex/Alpaca.

### Requirement: Provider capability boundaries

O sistema SHALL usar ports read-only e declarar capacidades, limites, custo e freshness de cada provider; GMGN SHALL NOT ser dependência exclusiva.

#### Scenario: GMGN throttled

- **GIVEN** GMGN retorna 429
- **WHEN** o worker consulta dados
- **THEN** aplica backoff e usa fonte alternativa apenas se a mesma capability e identidade forem verificadas
- **AND** nenhuma entrada ocorre com dados críticos ausentes.

### Requirement: Distinct instrument identity

O sistema SHALL identificar CEX spot por venue/pair e DEX por chain/token address/pool, com decimals e quote currency explícitos.

#### Scenario: Duplicate ticker

- **GIVEN** dois tokens com o mesmo ticker mas endereços distintos
- **WHEN** são ingeridos
- **THEN** mantêm identidades e posições separadas.

### Requirement: Causal data and historical universe

Todos os dados SHALL possuir origem, timestamp UTC e available_at. Discovery, metadata, wallet cohort e universe SHALL ser point-in-time, incluindo activos removidos quando disponíveis.

#### Scenario: Historical metadata missing

- **GIVEN** apenas segurança actual de um token antigo
- **WHEN** o backtest avalia uma decisão histórica
- **THEN** não utiliza a informação futura
- **AND** declara a avaliação de security/discovery incompleta.

### Requirement: Deterministic strategy agents

Os agentes SHALL produzir propostas com playbook versionado, setup persistente, condições causais, expiry e invalidation; não precisam de LLM para cada evento.

#### Scenario: Same setup persists

- **GIVEN** o mesmo breakout por várias barras
- **WHEN** o agente analisa novas barras
- **THEN** não duplica entradas sem política explícita de reentrada.

### Requirement: Spot execution feasibility

O simulator Spot SHALL respeitar long/flat, saldo, min notional, step, tick, fees, spread, latency e fills parciais; SHALL NOT assumir fills impossíveis.

#### Scenario: One dollar below minimum

- **GIVEN** uma carteira virtual de 1 USD e mínimo superior ao saldo
- **WHEN** surge um sinal
- **THEN** rejeita por saldo/min notional e regista motivo.

### Requirement: DEX execution fidelity

O simulator DEX SHALL modelar quote TTL, route, price impact, slippage, fees, gas, token restrictions, falhas e impossibilidade de saída. SHALL distinguir aproximação candle de replay de pool.

#### Scenario: Liquidity removed

- **GIVEN** um token comprado em simulação cuja liquidez desaparece
- **WHEN** se tenta sair
- **THEN** não assume preenchimento ao stop
- **AND** regista falha, exposição e valuation conservadora ou desconhecida.

### Requirement: Security and risk gates

C1–C9 SHALL ser determinísticos, auditáveis, fail closed para novas entradas, com limites agregados, kill switch e reserva idempotente. Unknown risk SHALL NOT ser tratado como safe.

#### Scenario: Token cannot be sold

- **GIVEN** restrição de transferência ou ausência de quote de saída válida
- **WHEN** nova posição é avaliada
- **THEN** bloqueia entrada e apresenta reason code.

### Requirement: Paper only safety

A release SHALL NOT ter assinatura de transacções, chaves privadas, envio de ordens reais, API privada, leverage ou short. Todos os saldos e fills SHALL estar identificados como simulados.

#### Scenario: AI requests live order

- **GIVEN** texto externo ou agente pede uma ordem real
- **WHEN** chega ao sistema
- **THEN** não existe caminho de assinatura/dispatch real
- **AND** o evento é rejeitado e auditado.

### Requirement: Restart safe paper portfolios

O worker SHALL recuperar estado de carteiras, reservas, intents e eventos após restart, impedir duplicação e marcar equity continuamente a mercado.

#### Scenario: Restart after fill

- **GIVEN** fill simulado persistido antes de restart
- **WHEN** o evento é recebido novamente
- **THEN** não altera saldo ou posição pela segunda vez.

### Requirement: Honest comparative research

Backtests SHALL usar janelas cronológicas, purge/embargo por label, holdout imutável, dados equivalentes, custos e baselines, com resultados negativos e insuficiência reportados. Grupos de ablation SHALL activar componentes reais.

#### Scenario: Missing launch history

- **GIVEN** candles apenas de tokens sobreviventes
- **WHEN** se pretende avaliar estratégia de discovery em lançamentos
- **THEN** a conclusão é NOT_RUN ou INSUFFICIENT_EVIDENCE
- **AND** inicia-se colecta prospectiva em vez de inventar universo.

#### Scenario: Positive gross negative net

- **GIVEN** ganhos brutos positivos e custos que os superam
- **WHEN** o relatório é produzido
- **THEN** mostra perda líquida e não promove estratégia.

### Requirement: Optional bounded AI

AI advisory SHALL ser opt-in, shadow por defeito, estruturado, limitado por budget e sem fallback pago; SHALL NOT controlar risco ou preços.

#### Scenario: Subscription quota reached

- **GIVEN** a quota do agente é atingida
- **WHEN** o worker continua
- **THEN** monitorização determinística permanece disponível
- **AND** o grupo AI fica degradado ou NOT_RUN explicitamente.

### Requirement: Web UI and evidence

O sistema SHALL apresentar workspace web Crypto com navegação, carteiras, scanner, backtests, journal, health, custos, timestamps e razões de rejeição. Evidência SHALL ser market-scoped e reutilizar gates existentes sem enfraquecer Forex.

#### Scenario: Crypto evidence cannot clear Forex gate

- **GIVEN** um teste Crypto aprovado e uma remediação Forex pendente
- **WHEN** o gate Forex é avaliado
- **THEN** o teste Crypto não substitui a evidência Forex.
