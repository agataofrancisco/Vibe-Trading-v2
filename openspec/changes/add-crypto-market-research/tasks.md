# Tasks — MVP (12 tarefas)

Todas pendentes. A versão de 55 tarefas foi substituída por esta lista; backlog.md não bloqueia o MVP. Não alterar a change Forex nem reutilizar caminhos quantitativos defeituosos. Cada tarefa deve ter testes/evidência e não apenas ficheiros.

## 0. Preparação

- [ ] 0.1 Auditar HEAD, AGENTS.md, changes abertas, broker.py, agent_models, replay, storage, frontend e credential_store; escolher componentes puros reutilizáveis e namespace isolado; registar baseline, dependências, risco de regressão e validar esta OpenSpec.
- [ ] 0.2 Validar Binance public market data e GMGN demo/pessoal read-only, limites/cobertura/termos/rede; fixar versão de SDK/CLI e manifest; configurar segredos locais conforme credential-setup.md, sem saldo real nem provider pago.

## 1. Motor mínimo

- [ ] 1.1 Criar módulo Crypto pequeno com feature flag, ports read-only Binance/GMGN, instrumentos por identidade real, timestamp UTC/available_at, cache/rate limit/retry/freshness; testar provider outage, 429, malformed data e ticker collision.
- [ ] 1.2 Implementar Spot Agent momentum long/flat com fórmula, parâmetros, setup/expiry/stop/exit e fixtures independentes, universo inicial BTC/ETH/SOL se disponíveis; baseline no-trade/buy-hold.
- [ ] 1.3 Implementar On-chain Agent Solana discovery + liquidity/security/momentum, thresholds pré-registados, setup idempotente; rejeitar unknown security, dados stale e liquidez insuficiente; persistir candidatos e observações para forward data.
- [ ] 1.4 Implementar risk manager único Crypto com saldo/reservas, quantidade mínima/step/notional, custos, exposure/drawdown, dedup, kill switch e reason codes; testar saldo $1/$5/$10 e risco desconhecido.
- [ ] 1.5 Implementar paper engine e ledger persistente, uma carteira por mercado/experimento, 1/5/10 virtuais, fills conservadores, taxas/slippage/gas conforme mercado, MTM, restart/idempotência; DEX indicativo quando quote não disponível, sem garantir saída. Nenhum live executor.

## 2. Validação e interface

- [ ] 2.1 Implementar backtest Spot com dados públicos cacheados, causalidade, warmup, split cronológico, holdout e custos; DEX apenas se histórico point-in-time adequado, senão NOT_RUN + collector prospectivo; verificar paridade de decisão e métricas financeiras.
- [ ] 2.2 Integrar /crypto e /api/v1/crypto na aplicação existente, tabs Binance/GMGN, scanner, backtest, paper start/stop, saldo, PnL/fees, journal, rejeições, freshness/health; labels PAPER/RESEARCH/TESTNET; sem Live.
- [ ] 2.3 Implementar worker contínuo local com start/stop, lock, checkpoint e recovery; demonstrar restart sem duplicar fills. IA não obrigatória; se experimentada, apenas shadow, quota, timeout e logs redacted.
- [ ] 2.4 Validar opcionalmente protocolo Binance Spot Testnet com conta virtual e chaves exclusivas Testnet, host fixo e autorização do operador; sem endpoints privados de produção. Se não configurado, marcar NOT_RUN e não bloquear paper local.
- [ ] 2.5 Executar regressão Forex/Alpaca, testes Crypto e UI, OpenSpec strict; correr forward paper 72h quando operador local o iniciar, guardar resultados/gaps/comandos/manifesto e limitações, comparar baselines quando possível. Não declarar conclusão da observação antes de terminar. G0–G6 intactos, sem Live, sem afirmação de lucro validado; pedir revisão antes de arquivar.
