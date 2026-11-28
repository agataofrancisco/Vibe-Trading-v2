# Design

## Context

Manter Python/FastAPI + React/Vite + armazenamento actual; criar módulo Crypto paper-only. Forex hardening tem prioridade sobre refactors partilhados; desenvolver crypto local/isoladamente em paralelo apenas sem alterações nos contratos críticos.

## Goals / Non-Goals

CEX spot líquido, DEX on-chain inicialmente Solana, expansão opcional para Base/BNB/Ethereum após contract tests. BTC/ETH/SOL e outros pares são universo de investigação, não recomendações. Sem perps, margin, shorts, wallet keys, signed tx, API privada de exchange ou ordens reais.

## Decisions

### D1 — Módulo e ports

Estrutura proposta a adaptar: backend/crypto/{domain,providers,data,features,strategies,agents,risk,execution,portfolio,research,api,storage}; backend/tests/crypto; frontend/src/pages/Crypto/; scripts/crypto_*; docs/research/crypto/. Rota /api/v1/crypto e /crypto. Feature flag crypto_enabled default false. Sem alterar AgentKey de Forex nem acoplar a broker.py. Usar interfaces MarketDataProvider, DiscoveryProvider, SecurityProvider, QuoteProvider, PaperExecutionModel, StrategyPlaybook, Clock, OutcomeStore; capabilities explícitas por adapter. Nenhum live executor no MVP. Dados externos nunca podem activar comandos de negociação.

InstrumentId inclui market_type, venue, chain_id, base_id, quote_id, pool_id quando DEX. CEX usa exchange + pair + spot. On-chain usa mint/contract address + chain + pool, não ticker. Decimal/fixed-point e unidades atómicas/decimals; moeda de conta e preço FX/stablecoin as-of. Distinguir token e pool, route e venue, CFD e spot. Versionar schemas e policy.

### D2 — Pipeline de dados

Discovery -> ingestão -> validação/normalização -> causal snapshot -> features -> playbook/setup -> oportunidade -> security/risk -> paper order -> simulated fill -> ledger/MTM -> outcomes/evidence.
Cada event tem event_time UTC, available_at, received_at, source, sequence, payload hash. Candle fechada antes da decisão, sem lookahead. Datasets raw/normalized separados, manifestos, checksum, gaps, paginação, cache, TTL, retry/backoff e quotas. Recolha batch para históricos e worker async independente para live read-only. CEX orderbook REST snapshot + WS diffs quando suportado, verificar sequence/reconnect; limitar pares. DEX snapshots de pool, trades/slots, lifecycle launch/migration/removal, security e wallets as-of. Reorg/finality, dedup e stale guard. Não preencher futuros nem usar scores actuais retroactivamente. Spot archive local Parquet/DuckDB apenas se justificado; SQLite para estado e ledger. Sem Airflow no MVP.

### D3 — Universo e agentes

Dois pipelines independentes: Spot CEX e On-chain DEX. Cada carteira identificada por market, venue, experiment, policy e mode. Universo Spot inicial BTC/USDT, ETH/USDT, SOL/USDT se disponíveis em fonte escolhida, ranking point-in-time de liquidez e listing/delisting para ampliar; stablecoins exigem depeg treatment. DEX inicial Solana, sem limite artificial ao número de tokens pesquisados mas quota e política de universe restritas; priorizar pools observáveis, não só trending sobreviventes.

| Responsabilidade | Método | LLM |
|---|---|---|
| Discovery/Collector | Universe, dados, quotas | Não |
| Spot Momentum Agent | Trend/breakout/cross-sectional | Não |
| Spot Reversion Agent | Mean-reversion condicionada a regime | Não |
| On-chain Lifecycle Agent | Launch/migration, liquidez, risco | Não |
| On-chain Flow Agent | Fluxos, wallet cohorts históricos | Não |
| Security Gate | Autoridades, transfer restrictions, concentração, exit feasibility | Não |
| Portfolio Allocator | Seleção simultânea e reservas | Não |
| Execution Simulator | Fill/fees/position lifecycle | Não |
| Research Analyst | Interpretação, propostas de experiências | Opcional |
| AI Advisor | Recomendações estruturadas shadow | Opcional |
| Supervisor | Agendamento, saúde e budget | Determinístico |

Agents em Python são componentes, não processos LLM. Reutilizar features puras e PlaybookContract apenas após validação. Cada agente produz hipótese com setup_id, confirmed_at, expiry, invalidation e evidência; sem entrada repetida por cooldown.

### D4 — Estratégias iniciais

Todas candidatas para paper/research, pré-registadas; não autorizar trades reais.

- S0 no-trade, S1 buy-and-hold do mesmo universo/capital/custos, S2 SMA simples com crossover explícito: baselines.
- S3 time-series momentum: ranking por retorno passado/volatilidade com janela configurada, tendência e rebalance periódico; sinal causal após barra fechada.
- S4 breakout de range: high/low rolling exclui barra actual; confirmação, expiry, stop/target com custo; sem compra por mero volume manipulado.
- S5 mean-reversion: desvio normalizado de referência móvel, filtro de regime e liquidez; sair por normalização/timeout/stop; sem short.
- S6 cross-sectional momentum: ranking de retornos passados no universo conhecido na data, top-k e rebalance, turnover e custos; comparar com equal-weight.
- D0 no-trade; D1 liquidity/age-filtered momentum pós-lançamento; D2 flow/wallet-following research após transacção observada e atraso modelado; D3 detectar e excluir eventos de risco. Não copiar wallets retrospectivamente escolhidas, não tratar insider como sinal privilegiado; wallet cohorts construídos só com histórico disponível.
- Market making/arbitragem/HFT apenas estudo posterior se book/tick, queue/latency e execução comprovados. Não prometer execução de stop em pool sem liquidez.

Cada playbook deve documentar fórmula, inputs, lookback, warmup, trigger, stop/target/time exit, parâmetros e razão, custos, universe, regime, version/hash, setup identity, fixtures independentes positivas/negativas/boundary; ajustar apenas development, não holdout. Definir regras matemáticas exactas e pré-registar antes dos testes. Detector correcto não implica edge. Não combinar dezenas de indicadores sem ablation.

### D5 — Execução realista

Spot: long/flat, saldo não negativo, não vender activos inexistentes. Qty step, min qty, min notional, tick size, exchange fees maker/taker, spread, depth, partial fill, latency, rejects. Market fill consome book quando disponível; sem book, candle model conservador explicitamente aproximado. Limit order não assume fill por toque; queue model precisa dados. Ordem só após decisão. Sem leverage.
DEX: quote apenas read-only com amount, route, TTL, min out, price impact, taxas de pool/protocolo, network/priority fee, rent quando aplicável, token transfer fee, slippage e falha. Simular route quando dados permitem; historical quote não usar Jupiter actual. AMM/pool state por protocolo e época, bonding curve/migration quando observada; constant product não representa CLMM/DLMM. Se falta estado, marcar candle approximation ou unsupported, nunca inventar profundidade. Cancelar por stale quote ou risco excessivo. Saída pode falhar/ficar ilíquida; simular recovery, perda total ou valor marcado desconhecido, não fill ao stop garantido. Gas balance virtual separado e valorizado as-of; fees cobradas mesmo em falha quando modelo documenta.

### D6 — Segurança e gates

C1 data integrity/freshness; C2 instrument identity/listing/pool; C3 security on-chain (mint/freeze authority, transfer restrictions, honeypot/sellability, concentration, LP, wash flags; unknown não é safe); C4 setup validity/dedup; C5 venue feasibility (min notional/size, costs, round-trip quote, depth); C6 portfolio risk/available balance, exposure chain/token/venue, correlated group, max drawdown; C7 reservation and mode PAPER; C8 fill revalidation and reconciliation; C9 evidence and kill switch. Determinísticos, reason codes, log rejected opportunities. Fail closed em entradas; exits simulados continuam quando possível. Sem signer, private key, send/execute endpoints ou credenciais privadas. HTTP method/path allowlist, sandbox sem rede de escrita, prompt injection tratado como dados. Stops são intenção, não garantia. Não exigir stop em exchange real nesta release.

### D7 — Backtesting e investigação

Dois níveis: candle-only exploratório; event/quote/book/pool replay com cobertura e execução verificáveis. CEX ingestão de arquivos públicos, 12–24 meses como objectivo sujeito a dados; DEX pool candles para estratégias de tokens existentes; launch/Smart Money só com registry point-in-time incluindo falhas, migrations e delisted, trades/slots e metadata à época. Se faltam dados, NOT_RUN e collector prospectivo. Chronological UTC split, warmup, purge por label intervals, embargo, holdout imutável; block bootstrap IC, DSR/PBO se amostra permite, stress de fees/slippage/latency, drawdown e R/%/moeda separados. Mesmos snapshots/inputs e custos para comparação, versões, logs de todas tentativas, no-trade/buy-hold baseline. Comparar determinístico vs AI shadow com trace efectivo, não metadados. Registar evidence via registry existente, com namespace market e strategy; G0–G6/Q1–Q12 existentes mantêm autoridade, nenhum gate Forex passa com evidência Crypto. Não promover por win rate, número de trades ou retorno isolado.

### D8 — Paper trading, UI e custos

Worker 24/7 enquanto infra/Internet funcionarem; restart recovery, checkpoints, quotas e kill switch. Carteiras virtuais 1/5/10/25/50/100 USD-equivalentes; comparar por configuração idêntica. Rejeitar trades economicamente inviáveis, mostrar cash/gas reserve, fees e unrealized PnL. Não apresentar lucro ilustrativo como real. Experimento inicial 72h forward, depois horizonte maior se necessário; não prova edge. Web workspace /crypto com tabs Overview, Spot, On-chain Scanner, Token Details, Backtests, Paper Trading, Strategy Lab, Journal, Providers/Health. Charts candles/equity, filtro chain/venue/asset, motivo de rejeição, freshness, modo PAPER, budget, dados insuficientes. CLI para batch/diagnóstico, não interface única.

IA opcional read-only: provider interface para local CLI Claude/Codex se oficialmente permitido, OpenRouter opcional desactivado e sem fallback pago. Sem IA por tick; chamar apenas eventos agregados, limite diário, cache, structured output e timeout; falha não trava monitorização determinística. Cassettes para experimentos, não usar conhecimento futuro. Validar termos de subscrição antes de automação.

## Migration Plan

F0 auditoria e feasibility; F1 ports + isolamento; F2 CEX data/backtest; F3 paper e UI; F4 DEX discovery/quotes/security + collector; F5 DEX replay/validation; F6 AI shadow e evidence. Manter Forex hardening independente; não alterar código partilhado até P0 e paridade comprovados. Se houver conflito com changes existentes, documentar e pedir aprovação. Sem live nesta change.

## Risks / Trade-offs

Free API não garante disponibilidade/cobertura. CEX histórico não é book replay. DEX data de sobreviventes e preço não executável enviesam resultados. Tokens podem perder todo valor; flags não garantem segurança. Escolher poucos providers para MVP, expansão só após testes. A plataforma não determina rentabilidade isoladamente: dados, custos, execução, risco e edge são interdependentes.
