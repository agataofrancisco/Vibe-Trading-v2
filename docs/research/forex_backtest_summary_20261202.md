# Backtest Forex — 2026-12-02

## Método

- Universo: EURUSD, USDJPY, GBPUSD e USDCAD.
- Timeframes: M15 e H1.
- Regras congeladas: `trend-ma-v1`, `mean-reversion-rsi-v1`, `session-momentum-v1`.
- Validação: três folds walk-forward, sinal no fecho e execução na abertura seguinte.
- Custos: fee 0,5 bps, spread 1,0 bps e slippage 0,5 bps por transação.
- Sem otimização, sem ordens e sem promoção automática.
- O contabilizador começa com equity normalizada **1,0** (não é uma conta de
  10 USD ou 1.000 USD); portanto +2,7894% significa 1,000000 → 1,027894.

## Resultado da matriz

O melhor resultado agregado foi `trend-ma-v1:USDCAD:H1`:

- retorno: **+2,7894%**;
- 31 trades;
- Sharpe diário: **1,560**;
- drawdown máximo: **−2,52%**;
- 3/3 folds positivos;
- baseline paired-random: **−2,1020%**.

Este resultado é investigação, não elegibilidade: a seleção reporta Sharpe
deflacionado 0,0 e `Promotion Eligible=false`.

## Holdout e stress

O holdout cronológico final, separado do desenvolvimento, manteve o sinal
congelado e produziu **+2,2937%**, Sharpe **1,804**, drawdown **−1,77%** em
17 trades.

| Cenário | Retorno | Sharpe | Drawdown |
|---|---:|---:|---:|
| Base | +2,7894% | 1,560 | −2,52% |
| Custos 2× | +1,8687% | 1,065 | −2,78% |
| Custos 3× | +0,9559% | 0,582 | −3,04% |

Relatórios completos:

- `forex_candidate_matrix_20261202.json`
- `forex_holdout_usdcad_h1_20261202.json`
- `forex_stress_2x_20261202.json`
- `forex_stress_3x_20261202.json`
- `forex_backtest_explained_20261202.json` — 31 entradas, 31 saídas e cada
  evento com timestamp, direção, preço, custo, retorno e estado.

## Rejeições

Este é um replay offline do contabilizador de sinais, não uma simulação de
dispatch do broker. Por isso não houve rejeições de ordem: `rejections=[]` é
um resultado explícito e significa “nenhum gate de broker foi chamado”, não
“todos os sinais seriam executáveis em Demo”. O relatório detalhado preserva
essa distinção e marca as duas posições que chegaram ao fim dos dados como
`marked_open`.

Conclusão: há um candidato para observação/paper research, mas a amostra,
o número de trades e o resultado deflacionado não justificam ativação Demo ou
Live.
