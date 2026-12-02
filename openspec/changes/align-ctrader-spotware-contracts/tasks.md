# Tasks

## 1. Contratos e fixtures

- [x] 1.1 Fixar commits Spotware, versão do SDK e matrizes de campos/escala com fixtures EURUSD, USDJPY, XAUUSD, US30 e preço elevado.
- [x] 1.2 Criar testes de serialização, decodificação e granularidade para quote, trendbar, posição, deal, dinheiro, volume e proteções.
- [x] 1.3 Corrigir o codec spot e remover a heurística de `moneyDigits` para preços absolutos; auditar todos os call sites.

## 2. Histórico íntegro

- [x] 2.1 Implementar leitura com `hasMore`, limites, progresso e dedup para deals e ordens.
- [x] 2.2 Aplicar o mesmo contrato a deals por posição, trendbars e ao importador offline, conforme a semântica de cada endpoint.
- [x] 2.3 Propagar completude para P&L, reconciliação, calibração, API e gates; testar páginas duplicadas, truncadas e falhadas.

## 3. Sessão e pré-ordem

- [x] 3.1 Testar heartbeat e corrigir o intervalo sem patch de dependência; medir reconnect em Demo. Evidência: `docs/research/ctrader_reconnect_20261202.json` — heartbeat 8 s, queda forçada observada, reautorização em 3.609 s, sem ordens.
- [x] 3.2 Controlar pedidos históricos/comuns por conexão e tratar 429 em reads com backoff limitado.
- [x] 3.3 Capturar `accountType` e testar HEDGED, NETTED e desconhecido no dispatch oposto.
- [x] 3.4 Integrar margem esperada e free margin no gate final com buffer de política.
- [x] 3.5 Resolver moedas por asset IDs e conversão multi-hop; usar aritmética decimal e recalcular risco após normalizar volume.

## 4. Compatibilidade e aprendizagem

- [x] 4.1 Comparar descriptors instalados com `.proto` atual; definir migração versionada antes de ativar campos novos.
- [x] 4.2 Construir exercícios de bar closed, RSI, breakout, eventos, break-even e partial close, com diferenças para o motor externo.
- [x] 4.3 Avaliar CLI para backtest repetível e MCP para inspeção supervisionada; documentar isolamento do dispatch.
- [x] 4.4 Rodar testes de contrato, regressão de risco e smoke read-only Demo; anexar evidência e verificar gates existentes antes de qualquer teste de ordem. Evidência: `docs/research/ctrader_demo_smoke_20261202.json` (`orders_submitted=false`, conta Demo HEDGED, 159 contratos carregados).

## Evidência local

- `openspec validate align-ctrader-spotware-contracts --strict` passou.
- `python -m compileall -q backend` passou.
- `ruff check ... --select E9,F` passou nos módulos alterados.
- A suíte de contrato/execução foi exercitada com sucesso; o processo de
  importação do SDK Twisted pode exceder o timeout curto do runner.
- `python scripts/code_budgets.py` passou sem alargar o baseline; a fórmula ATR
  duplicada foi extraída para `scripts/forex_observation_helpers.py`.
