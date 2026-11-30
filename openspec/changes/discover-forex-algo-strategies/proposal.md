# Proposal

## Why

A versão anterior desta change escolhia EUR/USD, day trading, breakout e SMA antes de comparar resultados. Essa premissa é retirada. A pesquisa encontra exemplos históricos positivos em alguns pares e estratégias, mas também perdas após custos e degradação fora da amostra. O projecto precisa de escolher **o que testar** com critérios explícitos, sem declarar antecipadamente um par, indicador ou estratégia vencedora.

## What Changes

- Inventariar pares FX acessíveis na cTrader, cobertura histórica, spreads/custos, volume mínimo e fontes de evidência; criar uma shortlist antes de ver o PnL dos nossos backtests.
- Investigar famílias simples de regras: horário/sessão, tendência/momentum, rompimento ou reversão em níveis de preço, reversão à média e carry quando houver dados de taxas e swap. Indicadores candidatos incluem MA, RSI, Bollinger e medidas de volatilidade; nenhum é obrigatório ou presumido lucrativo.
- Congelar um primeiro lote pequeno e comparável de pares × regras × horizontes. Reutilizar o replay existente e registar tentativas, custos e resultados negativos.
- Seleccionar um foco de implementação **apenas depois** de desenvolvimento e validação; reservar um holdout final. Separar vantagem estatística de viabilidade com a conta Demo de 10 USD.

Fora do âmbito: ordens Demo/Live, activação de trading, Jev/DeepSeek como fonte de sinais, novos brokers e uma procura ilimitada de parâmetros até aparecer lucro. Nenhum resultado anterior é promovido automaticamente.

## Capabilities

### New Capabilities

- `forex-algo-strategy-discovery`: selecção reproduzível de pares, regras e indicadores por evidência, dados e custos.

### Modified Capabilities

Nenhuma capability arquivada é modificada. Esta change substitui a proposta estreita anteriormente guardada como `simplify-eurusd-daytrade-research`.

## Impact

OpenSpec, manifesto de dados, perfis research e relatórios em `docs/research/`. A presente alteração é de investigação e especificação; implementação e novos backtests permanecem tarefas pendentes.
