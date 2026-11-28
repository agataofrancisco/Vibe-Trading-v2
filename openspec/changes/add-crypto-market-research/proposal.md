# Proposal

## Why

A Vibe Trading já possui Forex/cTrader, integração Alpaca, agentes especializados, replay e evidência. A expansão Crypto exige mercados, dados e execução próprios: CEX spot com order book e DEX on-chain com pools, tokens e riscos distintos. GMGN não deve ser uma dependência exclusiva. A auditoria Forex identificou falhas de paridade, sizing, causalidade e ablation que não podem ser herdadas.

## What Changes

- Introduzir workspace Crypto na aplicação web existente, com backend Python/FastAPI e rotas isoladas.
- Criar dois laboratórios: Spot CEX (CCXT e históricos públicos) e On-chain DEX (GMGN, GeckoTerminal e cotação Jupiter na Solana).
- Definir contratos de instrumentos, fornecedores, sinais, setup, intenção, fills, risco e carteira com identidade por mercado/venue/chain/pool.
- Separar agentes por responsabilidade; apenas advisory e investigação precisam de LLM.
- Implementar backtesting causal, paper trading 24/7 enquanto a infra estiver disponível, benchmarking de estratégias e evidência de custos.
- Reutilizar componentes genéricos apenas após paridade e testes; respeitar a change harden-forex-quantitative-engine e os gates G0–G6 existentes.

Fora de âmbito nesta release: qualquer ordem real, wallets privadas, signing/broadcast, depósitos, leverage, margin, shorts, perps, arbitragem de execução real, MEV, HFT, Airflow obrigatório e refactor transversal não aprovado. Não assumir cobertura gratuita ilimitada. Não atrasar nem enfraquecer a remediação Forex.

## Capabilities

### New Capabilities

- `crypto-market-research`: pesquisa multi-mercado Crypto, adapters read-only, backtesting, agentes, simulação e workspace isolado.

### Modified Capabilities

Nenhuma capability arquivada é modificada directamente. Reconciliar com changes abertas e reutilizar contratos comprovados sem duplicar gates.

## Impact

Backend em backend/crypto/ (proposta lógica), frontend /crypto, armazenamento com namespace, testes e documentação. Sem alteração de implementação neste commit. Paper-only por desenho. A execução da CLI OpenSpec permanece pendente.
