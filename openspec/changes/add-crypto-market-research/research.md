# Nota de âmbito — revisão MVP

Este documento conserva a pesquisa da proposta anterior para referência e decisões futuras. **Não define dependências obrigatórias da implementação.** Apenas Binance Spot e GMGN Solana são necessários; as restantes plataformas, agentes e métodos avançados ficam no backlog. Em caso de conflito, prevalecem proposal.md, design.md, tasks.md e spec.md da revisão actual. Consultar credential-setup.md para onboarding oficial actualizado.

---

# Pesquisa e auditoria de integração

Baseline inspeccionado: [1a2135f3](https://github.com/agataofrancisco/Vibe-Trading-v2/commit/1a2135f3a3701f0a0b11fdb0559118e1456123f4). Leitura estática dirigida, não suite integral nem testes de conectividade. Revalidar HEAD antes da implementação.

## Mapa do código actual

| Componente | Achado | Adaptação |
|---|---|---|
| backend/services/broker.py | Importa ctrader_client e adapter cTrader directamente | Não o transformar num switch global; introduzir ports Crypto separados |
| backend/domain/agent_models.py | AgentKey Literal scalper/day_trader/swing, TradeProposal long/short | CryptoAgentKey e contratos de spot long/flat próprios; partilhar apenas tipos neutros validados |
| backend/agents/{features,risk_gate,runtime,replay_pipeline,quant_evaluation}.py | Infra existente com pressupostos de Forex e findings da auditoria anterior | Reutilizar funções puras e contratos corrigidos; não copiar métricas/sizing sem testes |
| backend/strategies/contract.py | PlaybookContract existente | Versionamento e fixtures; identidade crypto por venue/chain |
| backend/evidence/registry.py e scripts/evaluate_gates.py | Evidência e G0–G6 | Reutilizar mecanismo e namespace de evidência por mercado; não declarar gate Forex PASS com teste Crypto |
| backend/services/alpaca_* | Integração adicional existente | Preservar e estudar boundary pattern |
| frontend/src/App.tsx e components/AppNav.tsx | Trade, Build & Test, System; sem rota Crypto | Lazy route /crypto e navegação própria, design system existente |
| backend/storage/db.py e repositories.py | Persistência existente | Tabelas/namespace isolados, migrations compatíveis, sem reusar chaves Forex |

## Fornecedores: responsabilidade, não ranking universal

| Provider | Papel | Limitação a verificar |
|---|---|---|
| [CCXT](https://github.com/ccxt/ccxt) / [Manual](https://github.com/ccxt/ccxt/wiki/Manual) | CEX spot market metadata, OHLCV, trades, books | Biblioteca livre; exchanges têm limites, cobertura, ToS e restrições regionais; sem keys privadas no MVP |
| [Binance Public Data](https://github.com/binance/binance-public-data) | Arquivos públicos diários/mensais, candles/trades | Checksum, gaps, unidade timestamp, delistings, não supor que acesso a histórico implica direito de negociar |
| [GMGN Skills](https://github.com/GMGNAI/gmgn-skills) / [API](https://docs.gmgn.ai/index/gmgn-agent-api) | Discovery, trending, smart money, holders, segurança, candles | Free 5/5 bucket segundo skill actual, pesos por rota; 1s Pro; verificar quota, chains e duração da chave demo |
| [GeckoTerminal](https://api.geckoterminal.com/docs/index.html) | Pool OHLCV multi-chain, validação complementar | Limites, granularidade e profundidade por plano/pool; não usar candles como fill garantido |
| [DEX Screener](https://docs.dexscreener.com/api/reference) | Pair discovery, snapshots, liquidez, cross-check | API pública não documenta histórico OHLCV; 300/min para endpoints de pares, outros limites distintos |
| [Jupiter](https://developers.jup.ag/) | Quote-only Solana, route/price impact, token metadata | API key gratuita conforme portal; não assinar ou submeter; distinguir quote indicativa de fill |
| [CoinGecko](https://www.coingecko.com/en/api) | Universo, metadata, preços agregados | Free demo limitado; não usar preço agregado para execução |
| [Birdeye](https://birdeye.so/data-api/pricing) | Alternativa on-chain multi-chain, OHLCV | Verificar endpoints realmente incluídos no free tier; opcional |
| [Helius](https://www.helius.dev/docs/getting-data) | Solana RPC, histórico e verificação | Créditos e métodos por plano; não depender de stream pago |
| [GoPlus](https://docs.gopluslabs.io/reference/api-overview) | Risco de token, segunda opinião | Segurança não garantida, flags e cobertura variam por chain |
| [cTrader markets](https://help.ctrader.com/trading-with-ctrader/markets/) | Crypto CFD, se disponível no broker | Produto distinto de spot; fora do MVP Crypto |

Benchmark local SHALL medir coverage, data age, p50/p95 latency, 429, quota, histórico, campo disponível, precisão de timestamps, consistência e custo estimado. Configurar quotas e circuit breakers; sem scraping para contornar limites, sem fallback pago. Nunca executar código de skills com permissões de carteira. Não é necessário instalar CLI como serviço obrigatório: API HTTP documentada quando possível, CLI read-only opcional subprocess sem shell e allowlist.

## Referências de engenharia

| Fonte | Padrão | Uso |
|---|---|---|
| https://github.com/nautechsystems/nautilus_trader | Event-driven core, adapters | Paridade replay/paper |
| https://nautilustrader.io/docs/latest/concepts/architecture/ | Component boundaries | Núcleo e relógio |
| https://github.com/freqtrade/freqtrade | Strategy, pairlist, dry-run, backtest | Baselines e leakage/recursive analysis |
| https://www.freqtrade.io/en/stable/lookahead-analysis/ | Teste de lookahead | Causalidade |
| https://github.com/hummingbot/hummingbot | Controllers/Executors/Connectors | Separação responsabilidades |
| https://github.com/nkaz001/hftbacktest | Book replay, queue e latency | Referência de realismo; HFT fora do MVP |
| https://github.com/tradingstrategy-ai/trade-executor | DEX research e position lifecycle | Pools, carteira |
| https://github.com/dexterm-xyz/dexterm | Paper, forward test e MCP read-only | UX/AI experimental; não copiar arming/override |
| https://github.com/kennethcudiadev/solana-bot-backtest | Bonding curve e AMM replay | Experimental, validar cobertura e placeholders |
| https://github.com/git-disl/MELT | Dataset de lançamentos de alto risco | Avaliar schema, licença, labels e viés |
| https://solana.com/developers/docs/tokenization/design/program-and-authority-design | Mint/freeze/Token-2022 | Segurança de token e capacidade de saída |

Verificar licenças, código efectivo, maturidade e versões antes de reutilização. Não instalar todos os frameworks nem copiar código incompatível. Preferir interfaces e testes próprios pequenos.

## Literatura e hipótese

- Liu/Tsyvinski, [Risks and Returns of Cryptocurrency](https://www.nber.org/papers/w24877): momentum temporal e atenção como hipóteses, não garantia.
- Liu/Tsyvinski/Wu, [Common Risk Factors in Cryptocurrency](https://www.nber.org/papers/w25882): factores mercado, tamanho e momentum; comparar com baseline de mercado.
- [Up or down? Short-term reversal, momentum, and liquidity effects](https://www.sciencedirect.com/science/article/pii/S1057521921002349): hipótese de reversal condicionada à liquidez.
- [Cryptocurrency anomalies and economic constraints](https://doi.org/10.1016/j.irfa.2024.103218): custos podem reduzir alpha substancialmente.
- [A Midsummer Meme's Dream](https://www.usenix.org/conference/usenixsecurity26/presentation/mongardini), [dataset](https://zenodo.org/records/17830944): manipulação em 34.988 tokens de Ethereum, BNB, Solana, Base; wash trading e inflação via pools. Não transformar manipulação em estratégia.
- [Meme Coin Factories](https://doi.org/10.1145/3830454.3846641): evidência de manipulação em pump.fun, incluindo wash trading e copycats; usar para defesa e exclusão.
- [PBO](https://escholarship.org/uc/item/4w1110bb) e [DSR](https://doi.org/10.2139/ssrn.2460551): controlar múltiplas tentativas e selecção.

Hipóteses pré-registadas no development, sem promessas de retorno. Segurança é filtro e não previsão de rentabilidade. Identificar tokens falhados/delistados e não apenas sobreviventes. Se universo histórico não estiver disponível, backtest discovery não é válido; iniciar collector prospectivo e forward test.
