# Forex follow-up: intraday versus low-turnover H1

Estado: investigação read-only; nenhuma ordem foi submetida.

## Método

- Dados: `USDCAD_M15.csv` (junho–novembro de 2026) e `USDCAD_H1.csv` (30-11-2025–30-11-2026).
- Kernel: `backend.services.studio_backtests._account_backtest` e janelas walk-forward de três folds.
- Execução: sinal no fecho, entrada na abertura seguinte; custos observados/stressados com fee `0,5 bps`, spread histórico mediano `1,4 bps` e slippage `0,5 bps` por transação, multiplicados por 1x–5x.
- O holdout consumido pela versão anterior não foi reaberto.

## Resultado intraday

Regras M15 com saída temporal (EMA, Donchian, RSI e Bollinger) foram negativas nos três folds. A melhor variante testada ainda perdeu `-4,69%` no período; as versões de maior rotação ficaram entre cerca de `-9,7%` e `-23,9%`. Conclusão: não há suporte para efetivar uma estratégia M15 intraday com estes custos.

## Lead H1 de baixa rotação

Uma hipótese nova, não promovida nem adicionada ao holdout anterior, usa SMA 30/100 em USDCAD H1:

| Cenário | Retorno | Folds positivos | Trades | Max drawdown |
|---|---:|---:|---:|---:|
| 1x custo observado | +2,73% | 3/3 | 36 | -2,78% |
| 2x custo | +1,53% | 2/3 | 36 | -3,15% |
| 3x custo | +0,35% | 1/3 | 36 | -3,51% |

O resultado é promissor apenas como lead de baixa rotação. A duração média continua incompatível com uma definição estrita de day trading, e ainda faltam uma versão congelada, um período posterior independente e slippage observado. Portanto, não é autorização de execução.

## Decisão

`NO_INTRADAY_WINNER`. Manter `USDCAD H1 trend-ma-v1` como candidato de pesquisa e `SMA 30/100` como hipótese para uma nova versão congelada; não alterar o holdout consumido e não enviar ordens.
