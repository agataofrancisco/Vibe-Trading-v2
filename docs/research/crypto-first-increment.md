# Crypto research — primeira implementação

Implementação parcial da change add-crypto-market-research. Não confundir scanner com paper engine. Código de consulta, sem qualquer endpoint de execução. Sem dependências Python novas, sem alterações ao motor Forex ou Alpaca.

- Binance: candles públicos de 1h para BTCUSDT, ETHUSDT e SOLUSDT, excluindo candles abertas, com warmup 20 e sinal de estado experimental.
- GMGN: comando oficial fixo de consulta trending Solana; tokens apenas observe até verificar segurança e quote de saída. Cache de 60s, inclusive falhas. CLI deve ser instalado/verificado localmente; usar conta e configuração dedicadas a leitura.
- UI /crypto: estado, scanner manual, erros e timestamp. Flag CRYPTO_ENABLED=false por defeito; activar localmente com variável de ambiente no processo backend. GMGN_API_KEY configurada localmente; não fornecer private key.
- Testes unitários: python -m pytest backend/tests/test_crypto_research.py -q. Testar frontend com npm --prefix frontend run build.

Pendentes: validação de endpoints reais, regras Binance de sizing, playbook completo e segurança GMGN, histórico/backtest, ledger paper, worker, restart recovery, testes de integração e forward. Nenhum checkbox marcado. Sem ordens reais, sem Testnet nesta etapa, sem rentabilidade demonstrada.
