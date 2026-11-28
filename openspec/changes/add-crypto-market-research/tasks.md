# Tasks

Todas pendentes. Executar depois de identificar dependências com harden-forex-quantitative-engine; não duplicar ou enfraquecer correcções. Paper-only.

## 0. Auditoria e feasibility

- [ ] 0.1 Ler AGENTS.md, arquitectura, Forex hardening e changes abertas; fixar commit e inventário de contratos.
- [ ] 0.2 Mapear broker.py, agent_models, replay, evidence, storage, frontend e integração Alpaca; classificar reusable/isolated/blocked.
- [ ] 0.3 Inspeccionar referências, versões, licenças e código real; produzir benchmark de patterns.
- [ ] 0.4 Testar endpoints públicos CCXT/archive, GMGN, GeckoTerminal, DEX Screener e Jupiter quote-only; registar cobertura, quotas, termos, custo e limitações.
- [ ] 0.5 Verificar disponibilidade regional, endpoints e autenticação gratuita; sem credenciais privadas nem paid fallback.
- [ ] 0.6 Escolher CEX histórico inicial, chain Solana e providers mínimos com ADR; explicitar alternativas.

## 1. Contratos e isolamento

- [ ] 1.1 Criar namespace backend/crypto e flags disabled por defeito, API e storage isolados.
- [ ] 1.2 Definir InstrumentId, capabilities, event clock, Decimal/unidades, fonte, snapshot, setup, signal, intent, fill, position, outcome.
- [ ] 1.3 Criar ports read-only discovery/data/security/quote e simulator; impedir endpoints de escrita e signing.
- [ ] 1.4 Reutilizar somente contratos puros com testes de paridade; separar AgentKey Crypto.
- [ ] 1.5 Adicionar migrations reversíveis e namespace evidence/experiment; provar ausência de regressão Forex/Alpaca.
- [ ] 1.6 Implementar rate limiter, TTL/cache, retries/backoff, circuit breaker, schema validation e freshness.

## 2. CEX Spot research

- [ ] 2.1 Integrar CCXT read-only, market metadata e historical OHLCV com paginação; validar step/min notional.
- [ ] 2.2 Integrar arquivo Binance público ou alternativa acessível, checksums, timestamp e gaps.
- [ ] 2.3 Criar registry point-in-time de pares, listing/delisting e ranking causal; não usar universo actual retroactivamente.
- [ ] 2.4 Implementar candle replay conservador e interface book replay, com custo e nível de fidelidade.
- [ ] 2.5 Implementar playbooks baselines S0–S2, depois S3–S6 pré-registados e fixtures; sem tuning holdout.
- [ ] 2.6 Implementar portfolio replay global com MTM, reservations, deterministic ordering e multi-pair.
- [ ] 2.7 Testar causalidade, recursive/warmup, prefix invariance, gap e no fill on signal close.
- [ ] 2.8 Testar min qty/notional, fees, partial/reject, spread, no negative balance, stablecoin depeg.
- [ ] 2.9 Executar backtest exploratory e reportar limites, sem afirmar rentabilidade.

## 3. Paper engine e interface

- [ ] 3.1 Implementar live read-only market polling/WS com reconnect e sequence quando suportado.
- [ ] 3.2 Criar worker separado e restart recovery; idempotent intent/fill/ledger, kill switch.
- [ ] 3.3 Criar carteiras de 1/5/10/25/50/100 virtuais, reservas e custos; rejeitar operações abaixo de mínimos.
- [ ] 3.4 Implementar C1–C9 e reason codes, exposição agregada, drawdown MTM, no short/leverage.
- [ ] 3.5 Adicionar rotas /crypto e /api/v1/crypto, navegação e UI existente; não alterar Forex UI.
- [ ] 3.6 Criar Overview, Spot, Backtests, Paper, Journal e Provider Health com badges PAPER e freshness.
- [ ] 3.7 Testar restart, provider outage, quota 429, malformed data e isolamento entre carteiras.
- [ ] 3.8 Executar forward paper 72h se infra disponível; registar gaps e não inferir edge.

## 4. On-chain DEX e GMGN

- [ ] 4.1 Implementar GMGN read-only adapter, discovery/trending, candles, holder/wallet metadata com available_at; CLI opcional allowlist.
- [ ] 4.2 Implementar GeckoTerminal pool OHLCV, DEX Screener snapshots e cross-check de identity/liquidity.
- [ ] 4.3 Integrar Jupiter quote-only (sem signer/broadcast), custos, route, impact, TTL e round-trip feasibility.
- [ ] 4.4 Avaliar Birdeye, Helius/RPC, GoPlus e CoinGecko como opcionais, sem assumir cobertura gratuita.
- [ ] 4.5 Implementar token/pool registry causal, lifecycle launch/migration/remove, decimals e slot/finality.
- [ ] 4.6 Implementar security gate determinístico, flags unknown, mint/freeze/transfer fee/restrictions, concentration, liquidity e exit feasibility.
- [ ] 4.7 Criar collector prospectivo para tokens falhados e removidos, snapshots e wallet cohort as-of, sem scraping.
- [ ] 4.8 Testar symbol collision, pool migration, reorg/dedup, rug/illiquid exit, price impact, stale quote e malformed data.
- [ ] 4.9 Adicionar On-chain Scanner/Token Details, chain/pool address, risco, source timestamp e rejeições à UI.

## 5. DEX research e validação quantitativa

- [ ] 5.1 Implementar DEX simulator por tipo de pool suportado, taxas, network fee, gas reserve, transfer fees, failed swaps e impossibilidade de saída.
- [ ] 5.2 Definir níveis de fidelidade candle vs event replay; bloquear afirmações de launch/copy backtest sem histórico point-in-time.
- [ ] 5.3 Avaliar MELT e dataset USENIX, licença, labels e representatividade; separar deteção de risco de edge.
- [ ] 5.4 Formalizar D0–D3 e fixtures; testar histórico wallet-following com delay e cohort causal, sem survivor bias.
- [ ] 5.5 Pré-registar universo, estratégia, custos, horizonte, splits e critérios; manter holdout imutável.
- [ ] 5.6 Executar walk-forward, purge/embargo, baseline no-trade/buy-hold, ablation real e stress de custo.
- [ ] 5.7 Reportar net expectancy, PF, equity, drawdown %, R, currency, IC, censored, rejeições, turnover, fees e failure rate.
- [ ] 5.8 Executar block bootstrap, DSR/PBO quando aplicável, registar todas tentativas e insuficiência de dados.
- [ ] 5.9 Comparar portfolios pequenos e horizontes; separar viabilidade de rentabilidade; não declarar edge sem critérios satisfeitos.

## 6. IA, governança e fecho

- [ ] 6.1 Implementar advisory provider opcional, structured outputs, invocation budget, timeout, cache, cassettes e fallback explícito.
- [ ] 6.2 Validar CLI/termos de subscrição; sem paid API, sem invocar LLM em cada tick.
- [ ] 6.3 Testar prompt injection, preço inventado, risco negado e impossibilidade de rede de escrita/signing.
- [ ] 6.4 Comparar baseline vs AI shadow nos mesmos snapshots e custos, traces efectivos; sem promoção automática.
- [ ] 6.5 Registar evidência market-scoped com G0–G6/Q1–Q12 sem duplicar gates; não promover Forex com teste Crypto.
- [ ] 6.6 Executar contract tests, integration, regressão Forex/Alpaca, frontend build e strict OpenSpec.
- [ ] 6.7 Entregar relatório, ADR de providers, resultados negativos, limitações, rollback e runbook.
- [ ] 6.8 Confirmar que Crypto continua paper-only e live desarmado; pedir revisão antes de arquivar.
