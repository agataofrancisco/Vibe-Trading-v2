# Research

Pesquisa aberta de 30/11/2026. Separar **padrão observado**, **backtest líquido** e **execução reproduzida**. Nenhum par ou indicador abaixo fica escolhido como vencedor. Estudos diários, interbancários e relatos Reddit não são equivalentes ao replay cTrader de retalho.

## Pares e viabilidade

O RBA/BIS reporta para abril de 2025: EUR/USD 20,7%, USD/JPY 14,4%, GBP/USD 7,5%, USD/CAD 5,2% e AUD/USD 4,9% do turnover FX global. O BIS reporta USD/CHF a 4,9%. São sinais de actividade/liquidez para formar o universo, **não retornos de estratégia**. Fontes: https://www.rba.gov.au/publications/bulletin/2026/feb/developments-in-foreign-exchange-and-over-the-counter-derivatives-markets.html e https://www.bis.org/publications/202509-commentary-otc-derivatives . O custo e o lote do broker continuam a ser medidos por símbolo.

## Estratégias e indicadores — evidência primária

| Família | Resultado publicado | Limite para este projecto |
| --- | --- | --- |
| Horário/sessão, EUR/USD | Breedon e Ranaldo encontraram Sharpe 1,3 (short da sessão europeia) e 0,9 (long da americana), incluindo bid/ask, em dados interbancários de 1997–2007. https://www.snb.ch/public/asset/en/www-snb-ch/publications/research/working-papers/2011/working_paper_2011_04/publications0_en/working_paper_2011_04.n.pdf | Evidência histórica específica; falta reprodução recente no broker. |
| Suporte/resistência e price action | Osler encontrou previsão de interrupções intradiárias em DEM/USD, USD/JPY e GBP/USD com níveis fornecidos por seis firmas; ordens stop podem intensificar rompimentos. https://fraser.stlouisfed.org/files/docs/publications/frbnyreview/frbny_epr_vol6_no2.pdf e https://fraser.stlouisfed.org/files/docs/publications/frbnysr/frbny_sr125.pdf | Capacidade preditiva de níveis não equivale a PnL líquido; níveis das firmas não são uma regra algorítmica reproduzida. |
| MA, channel/range breakout e filtros | Hutchinson et al. testaram 388 carteiras de regras em FX diário; Sharpe médio 0,62 in-sample caiu para 0,06 out-of-sample e os retornos não sobreviveram consistentemente a custos. https://pure.qub.ac.uk/files/370624058/1_s2.0_S0275531922001659_main_1_.pdf | Alerta forte contra escolher MA ou breakout por popularidade; não decide um teste intradiário específico. |
| Filtro 1%, MA150, Bollinger e range breakout | Dockery e Todorov acharam bom desempenho relativo dessas regras em 14 pares e vários regimes com dados diários de 2010–2017. **O estudo exclui custos, comissões e juros.** https://pure.port.ac.uk/ws/portalfiles/portal/81088818/ED3.pdf | Gera candidatos de investigação, não prova viabilidade líquida. |
| Programação genética multimoeda, USD/JPY | Cirillo et al. usaram OHLC M5 de AUD/USD, EUR/USD, GBP/USD e USD/JPY; melhor modelo USD/JPY reportou 19% anual no seu ano fora da amostra, com custo institucional de 15 USD por milhão. https://arxiv.org/abs/1411.2153 | Resultado positivo histórico de modelo complexo, não regra simples nem custo de retalho; não justifica importar GP agora. |
| Carry e momentum de moedas | Trabalhos NBER/BIS documentam retornos históricos dessas famílias, riscos de cauda e dependência de diferencial de taxas; normalmente são carteiras e horizontes mais longos. https://www.nber.org/papers/w16942 e https://www.bis.org/publications/fx-strategies-periods-distress | Candidato separado; requer taxas, financiamento e swap reais, não mero OHLC M15. |
| Fixings de FX | Krohn et al. acharam reversões intradiárias sistemáticas; a estratégia que consome liquidez ficou negativa depois de custos, enquanto o fornecedor de liquidez ganhou. https://onlinelibrary.wiley.com/doi/full/10.1111/jofi.13306 | Um padrão estatístico não é automaticamente capturável por ordens de retalho. |

## Reddit — hipóteses e exemplos, sem validação independente

- Um autor testou 12 regras em BTC, EUR/USD e ouro (36 células, 53 040 trades, 2021–2026): 16 positivas antes de custos, 9 depois. Reportou golden cross EUR/USD +12% e divergência RSI EUR/USD +3%, mas sem holdout independente; a versão RSI 30/70 EUR/USD H1 passou de +23% bruto a −32% líquido. https://www.reddit.com/r/Daytrading/comments/1xwckrx/i_tested_12_popular_strategies_with_real_trading/
- Um teste de pullback EMA20 em 11 mercados × 3 horizontes reportou 25/33 perdas após custos e 10/11 perdas em M15; EUR/USD e GBP/USD ficaram abaixo de entradas aleatórias pareadas. https://www.reddit.com/r/Daytrading/comments/1xy43ax/tested_the_20_ema_pullback_on_11_markets_and_3/
- Um relato de EUR/USD H1 com expansão de volatilidade/ATR anunciou PF 1,51 e drawdown cerca de 8% em cinco anos, sem holdout final demonstrado. https://www.reddit.com/r/algotrading/comments/1v53mep/what_do_u_think_about_my_strategy/
- Outro utilizador relatou 10 estratégias FX: scalping, reversão à média, trend, momentum e pairs trading falharam ou ficaram perto de zero após custos; carry de baixa rotação foi o único sinal FX resistente antes do markup de swap da sua corretora. https://www.reddit.com/r/Daytrading/comments/1tyje9z/tested_10_systematic_fx_strategies_with_proper/

Conclusão: a pesquisa produz **candidatos**, não um vencedor. Evidência positiva mais específica: horário EUR/USD histórico e alguns modelos USD/JPY complexos; evidência negativa relevante: custos de intraday, MA/rompimento fora da amostra e conta de 10 USD. A shortlist e a matriz de testes devem ser congeladas antes de consultar o PnL local.
