# Design

## Context

Baseline original: commit 1a2135f3. Revisão MVP sobre 993f5084, que continha a proposta de 55 tarefas. Respeitar AGENTS.md e a remediação Forex. Não alterar código partilhado com findings P0 pendentes; usar implementação isolada pequena quando necessário.

## Goals / Non-Goals

Através de dois providers e duas estratégias, obter dados reais, experimentar sem dinheiro, demonstrar comportamento previsível, contabilizar custos, observar resultados numa UI existente. Não garantir lucro, executar trades reais nem transformar o backend em arquitectura multi-serviço.

## Decisions

### D1 — Estrutura pequena

Proposta lógica (adaptar ao projecto): backend/crypto/{models.py, providers/, strategies/, engine.py, risk.py, paper.py, research.py, storage.py, api.py}; backend/tests/crypto/; frontend/src/pages/Crypto/. Uma interface mínima de leitura de mercado, implementações Binance/GMGN; sem plugin framework genérico. Usar FastAPI, React/Vite e armazenamento existente com namespace crypto, migração reversível e feature flag disabled. broker.py permanece cTrader; não alargar AgentKey Forex indiscriminadamente. Um worker async ou processo local simples com start/stop, locking, checkpoint e health; não usar Airflow/Redis/Celery por defeito.

### D2 — Providers e credenciais

Binance: escolher CCXT ou HTTP directo (um só); exchangeInfo, klines, ticker/bookTicker, histórico público data.binance.vision; polling de candles fechadas e preço executável indicativo. Sem API key para dados públicos. Testnet opcional, credenciais exclusivamente TESTNET, host testnet.binance.vision hardcoded/allowlist, nenhum fallback para produção. Testnet usa livro/mercado e saldo virtuais próprios, sujeito a resets; não é prova de rentabilidade em mercado real.

GMGN: API/CLI oficial read-only, Solana apenas, trending, token info/security, kline, liquidity e preços quando disponíveis. CLI opcional com versão fixada, subprocess sem shell e allowlist de comandos de leitura; não instalar skills de execução no worker. Chave demo apenas smoke test; pessoal para uso continuado. Validar quotas, campos, plano, IPv4/rede e timestamps. Não pedir wallet, seed phrase nem GMGN_PRIVATE_KEY para MVP; se endpoints de quote/swap estiverem bloqueados pelo plano, registar indisponível, sem upgrade automático nem provider adicional. Sem quote de saída validada, mostrar simulação indicativa/não executável; nunca declarar saída garantida.

Variáveis propostas (adaptar à configuração local, placeholders apenas): CRYPTO_ENABLED=false, CRYPTO_MODE=paper, GMGN_API_KEY, BINANCE_TESTNET_API_KEY, BINANCE_TESTNET_API_SECRET (só se usar HMAC Testnet). Guardar no gestor de credenciais existente ou ficheiro .env local ignorado, ACL restrita, nunca no Git, frontend, logs, prompts ou parâmetros HTTP expostos. Não carregar credenciais reais no MVP; nenhuma operação real disponível. Ver credential-setup.md.

### D3 — Fluxo e dois agentes

Read-only market data -> normalização/validação causal -> estratégia -> risk check -> paper fill -> posição/ledger -> UI/journal. Identidade instrumento: venue/pair spot, chain/mint/pool DEX; timestamps UTC/available_at, fonte e unidades precisas. Idempotência por setup/order/fill, não repetir setup durante cooldown; rejeição explícita, warmup, freshness, polling conservador, rate limit/backoff, timeout e stop de novas entradas quando falha provider. Reutilizar lógica pura apenas com testes de paridade.

Spot Agent: universo inicial BTC/USDT, ETH/USDT, SOL/USDT se listados. Uma hipótese momentum simples, por exemplo retorno passado de N barras, confirmação por média móvel, saída por perda de tendência/stop/time expiry. Definir fórmula, parâmetros, timeframe, stop, tamanho e regras long/flat exactas em playbook antes do backtest. Não optimizar no holdout. Baselines no-trade e buy-and-hold com mesmos custos.

On-chain Agent: trending Solana -> filtro de idade, liquidez, volume, segurança observável, preço/momentum -> setup. Definir thresholds em development, verificar dados as-of e identidade. Risco desconhecido não é seguro; se não houver evidência mínima de segurança/liquidez ou preço observável, rejeitar. Não copiar wallets nem procurar lucro através de manipulação. Não usar tokens sobreviventes como universo histórico de discovery. Collector prospectivo regista candidatos aceites/rejeitados e desaparecidos.

AI Advisor opcional, shadow e sem acesso a credenciais, sem ordem real, sem alteração de regras; não obrigatório no MVP. Testar estratégia sem IA primeiro; respeitar termos e limites de subscrição; nenhuma chamada paga ou contínua por tick.

### D4 — Paper, custos e gates mínimos

Carteiras 1/5/10 USD-equivalentes, independentes por mercado e estratégia; não misturar Forex, Binance Testnet e GMGN. Sem leverage, saldo negativo ou short. Decimal/unidades explícitas. Risk manager valida dados recentes, identidade, setup único, tamanho mínimo/notional/step quando aplicável, disponibilidade de saldo, custo estimado, exposição e drawdown. Uma posição por instrumento e limite simples de exposição; parâmetros configuráveis, não aumentar risco para forçar trade. Reservar saldo atomicamente, ledger idempotente e MTM contínuo; saída de risco permitida no paper quando possível. Kill switch bloqueia entradas.

Spot simular compra/venda no lado correcto da cotação quando disponível, spread, fee e slippage; OHLC-only aproximação com entrada após sinal, política conservadora SL/TP simultâneo e gaps. Não preencher limit order por mero toque. DEX custos de serviço, rede/priority, token fees, slippage e impacto estimados/documentados; reserva virtual de gas quando aplicável. Sem estado de pool/quote, não inventar fill executável: simulação indicativa apenas com dados válidos e hipóteses conservadoras, separar métricas de execução validada. Ilíquido = saída não garantida; marcar valor desconhecido ou perda conservadora conforme política documentada. Ausência de parâmetros críticos invalida experimento ou bloqueia trade. Reportar fees separadamente, sem dupla contagem.

### D5 — Backtesting e UI

Spot: download de candles, cache/checksum, timestamp range, gaps, UTC, cronologia, warmup anterior, sem candles futuras, split development/validation/holdout intocado com purge por horizonte quando relevante; resultados exploratórios não são edge. DEX: verificar cobertura e metadata histórica; apenas estratégias de tokens conhecidos podem ser simuladas com candles se suficientes; discovery desde launch exige universo point-in-time incluindo falhas; se não houver, NOT_RUN e collector/forward. Mesmas regras determinísticas no replay e paper. Medir PnL bruto/líquido, fees, trades, rejeições, win rate, equity drawdown %, expectancy, dados em falta. Não inventar resultados. Guardar manifest com commit, data hash, estratégia/config, command e logs. O G3 existente exige protocolo mais forte para promoção; 72h é só smoke/forward técnico.

UI /crypto com tabs Spot (Binance) e On-chain (GMGN), saldo virtual, scanner simples, estratégia, backtest, start/stop paper, journal, health/freshness, rejeições e equity. Labels PAPER, TESTNET e RESEARCH diferenciados. Sem botão Live. Não redesenhar Forex UI.

## Risks / Trade-offs

GMGN free pode não permitir quotes de execução; dados históricos DEX e taxa variável limitam fidelidade. Binance mínimos podem bloquear 1/5 USD. Testnet não tem mesma execução do mercado real e pode resetar. 72h não prova lucro. Sem terceiros para preencher falhas; reportar BLOCKED e não contratar automaticamente. Um worker local depende de computador ligado e Internet.

## Migration Plan

12 tarefas em tasks.md. Primeiro baseline e providers, depois dois agentes e risco/paper, backtest, UI, testes e forward. Não alterar Forex hardening. Todas pendentes; evidência antes de checkbox. A pesquisa anterior fica em research.md como referência não obrigatória; backlog.md lista adiamentos. Live exige nova change separada, aprovação explícita e gates existentes, após validar conta, permissões, custos e segurança.
