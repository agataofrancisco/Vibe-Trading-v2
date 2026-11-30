# Proposal

## Why

O teste recente com EUR/USD, XAUUSD e GBPUSD, vários agentes e Jev/DeepSeek não demonstrou vantagem estatística. Na conta Demo de 10 USD, o mínimo de 0,01 lote impediu todas as entradas selecionadas. A superfície de investigação é grande demais para identificar qual regra gera ou destrói valor.

## What Changes

- Criar uma experiência de investigação **apenas EUR/USD, M15, day trading**, com uma regra determinística de price action e uma média móvel simples.
- Usar um único caminho de replay existente, dados históricos congelados e custos explícitos. Não criar outro motor de backtest.
- Comparar a regra com no-trade e com a mesma regra sem filtro de média móvel, para medir a contribuição da MA.
- Ajustar poucos parâmetros apenas em desenvolvimento/validação, registar todas as tentativas e usar o holdout final uma vez por versão congelada.
- Reportar separadamente desempenho da hipótese e viabilidade na conta de 10 USD; volume não executável é rejeitado.

Fora do âmbito desta change: outros símbolos, Swing, Scalper, Jev, DeepSeek, indicadores adicionais, optimização automática ampla, ordens Demo/Live e activação de trading. O código existente fora da experiência não é removido por esta proposta.

## Capabilities

### New Capabilities

- `eurusd-daytrade-research`: contrato único de hipótese, replay e decisão quantitativa para EUR/USD.

### Modified Capabilities

Nenhuma capability arquivada é modificada.

## Impact

Configuração e implementação de estratégia research no backend, testes determinísticos, dados/manifestos e relatórios em `docs/research/`. Esta proposta apenas define o trabalho; não altera execução nem afirma rentabilidade.
