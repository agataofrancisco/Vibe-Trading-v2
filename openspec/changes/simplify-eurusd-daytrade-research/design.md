# Design

## Context

O `DayTraderAgent` actual combina M15/H1/H4, várias EMAs e padrões, tornando difícil atribuir o resultado a uma única ideia. O replay cTrader já tem limites de volume e contagem de propostas. Esta change cria um perfil research pequeno sobre esse replay.

## Goals / Non-Goals

**Goals:** uma hipótese causal, custos e risco em unidades correctas, comparação reproduzível, decisão honesta sobre evidência.

**Non-Goals:** maximizar o retorno no mesmo histórico, negociar $10 à força, IA, novos indicadores, nova arquitectura ou ordens no broker.

## Decisions

### D1 — Regra inicial única

EUR/USD, M15, apenas dias úteis e decisões entre 07:00 e 16:00 UTC. Uma barra fechada gera sinal long se o close ultrapassar o máximo das **12 barras anteriores** e estiver acima da **SMA50** calculada até essa barra. Short é o espelho: close abaixo do mínimo anterior e abaixo da SMA50. Sem barra fechada, sem sinal. Os extremos anteriores excluem a barra do sinal. Não há segunda entrada no mesmo rompimento nem mais de uma posição aberta.

Entrada no próximo preço executável (ask para long, bid para short), nunca no close que originou o sinal. Stop inicial no extremo oposto da barra do sinal; rejeitar se a distância, o RR líquido, a margem ou o lote mínimo forem inviáveis. Target inicial 1,5R sobre o risco executável. Fechar pelo primeiro entre stop, target, 16 barras após entrada ou 17:00 UTC. O OHLC com ambos stop e target tocados usa stop primeiro e assinala aproximação. Sem trailing stop, piramidagem, ATR, RSI ou padrões extra.

Estes números são **hipótese inicial**, não parâmetros optimizados nem promessa de lucro. A regra sem SMA50, com o resto idêntico, é a comparação de ablação; no-trade é referência de PnL zero.

### D2 — Dados, custos e capital

Guardar snapshot imutável de EUR/USD M15 com origem, UTC, cobertura, gaps e hash; alvo de 18–24 meses se o broker permitir. Sem cobertura suficiente, reportar `INSUFFICIENT_DATA`, não preencher com dados futuros. Usar o replay existente com bid/ask históricos quando disponíveis; se só houver OHLC, usar spreads/comissões/slippage declarados e marcar a limitação. Medir custo base e pelo menos um cenário de custo agravado.

Medir resultado em R e em moeda com capital de referência fixo para avaliar a hipótese. Executar uma segunda passagem de **viabilidade a 10 USD** com contrato real de EUR/USD, mínimo/step de volume e risco existente; não arredondar lote para cima nem aumentar o risco para criar trades. As duas passagens não são somadas nem confundidas com uma única conta.

### D3 — Ajustes limitados e holdout

Separação cronológica 70/15/15: desenvolvimento, validação, holdout final. Janela de warmup antes de cada bloco e sem informação futura. Começar com N=12 e SMA50; permitir no máximo a grelha pré-registada N∈{12,24}, SMA∈{50,100}, quatro configurações ao todo, com target/stop/horário fixos. Cada tentativa, inclusive falhas, entra no ledger com versão, hashes e métricas. Seleccionar configuração na validação sem olhar para o holdout. Uma alteração posterior à consulta do holdout cria nova versão e requer dados futuros para nova validação final.

### D4 — Critério de decisão

Reportar propostas, entradas, rejeições e razões; trades fechados e abertos; expectancy líquida em R, profit factor, drawdown percentual, custos, retorno realizado e mark-to-market. Resultado `PROMISING` exige expectancy líquida positiva na validação **e** no holdout, resistência ao custo agravado e amostra suficiente para estimar incerteza. Se a amostra ou os dados forem pequenos, o estado é `INSUFFICIENT_EVIDENCE`, mesmo com PnL positivo. Resultado negativo é `FAILED_HYPOTHESIS`; não se continua a ajustar no mesmo holdout até aparecer lucro. A elegibilidade da conta de 10 USD é uma conclusão separada (`EXECUTABLE`/`NOT_EXECUTABLE`). Nenhum estado desta change autoriza ordens.

## Risks / Trade-offs

- M15 OHLC não contém a sequência exacta de bid/ask ou de stop/target dentro da barra.
- Quatro combinações ainda são quatro testes; a escolha pode sobreajustar e tem de ficar no ledger.
- Um breakout com MA pode falhar em EUR/USD; nesse caso preserva-se o resultado e formula-se outra hipótese em change posterior.
- A conta de 10 USD pode continuar sem nenhum trade permitido pelo lote mínimo.

## Migration Plan

Adicionar o perfil research sem alterar os modos operacionais. Primeiro congelar dados e reproduzir baseline; depois implementar a regra e fixtures; finalmente correr desenvolvimento/validação e apenas então o holdout. Manter esta change aberta enquanto houver tarefas pendentes.
