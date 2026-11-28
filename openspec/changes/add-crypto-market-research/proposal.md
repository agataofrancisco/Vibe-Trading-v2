# Proposal — Vibe Crypto MVP

## Why

A Vibe Trading já tem Forex/cTrader, Alpaca, backend Python/FastAPI, React e persistência. A proposta anterior de 55 tarefas era demasiado abrangente para validar duas hipóteses iniciais. Esta revisão substitui o âmbito de implementação anterior por um MVP de 12 tarefas; preserva a investigação como referência e backlog. A change harden-forex-quantitative-engine mantém-se intacta.

## What Changes

- Dois fornecedores: Binance Spot (dados públicos, CCXT ou HTTP simples) e GMGN (Solana, consultas read-only).
- Dois agentes determinísticos: Spot Agent com momentum; On-chain Agent com descoberta de tokens, liquidez, risco e momentum.
- Uma função de decisão por estratégia, gestor de risco, simulador e journal persistente; reutilizar componentes existentes apenas quando demonstrada a sua correcção e compatibilidade.
- Backtest Spot com dados públicos; DEX backtest exclusivamente exploratório se houver histórico adequado, caso contrário collector prospectivo e paper forward.
- Carteiras virtuais independentes de 1/5/10 USD-equivalentes, UI /crypto integrada, health, métricas e execução local de 72h como teste técnico.
- Binance Spot Testnet opcional para validar protocolo de ordens com dinheiro virtual; não confundir com paper sobre dados reais.
- IA opcional em shadow, desactivada por defeito; sem dependência de LLM no ciclo contínuo.
- Segredos locais e separação explícita de ambientes. Sem integração de conta real nesta change.

Fora de âmbito: ordens reais, wallets privadas/signing, perps, margem, short, leverage, multi-chain, fornecedores adicionais (Jupiter, GeckoTerminal, DEX Screener etc.), Airflow, microserviços, LLM multi-agent, ML, smart money avançado, tick/orderbook replay avançado e arbitragem. Backlog não é requisito de MVP. Sem APIs pagas ou fallback pago.

## Capabilities

### New Capabilities

- `crypto-market-research`: MVP isolado de investigação e paper trading Binance + GMGN.

### Modified Capabilities

Nenhuma. Reutilizar contratos existentes comprovados sem duplicar G0–G6 nem interferir com Forex/Alpaca.

## Impact

Backend/crypto, API /api/v1/crypto, frontend /crypto, persistência e testes. Só documentação nesta revisão. Validar OpenSpec localmente. Nenhuma estratégia será promovida para capital real por concluir esta change.
