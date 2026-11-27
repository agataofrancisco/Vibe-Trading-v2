# Spec Delta

## Purpose

Definir um protocolo estatístico pré-registado que só declara edge quando a expectancy líquida resiste a validação temporal, incerteza, custos, viés de seleção, sobreajustamento, regimes e capital mínimo real. Caso contrário, reprova ou declara evidência insuficiente.

## ADDED Requirements

### Requirement: Pre-registration before holdout

Antes de qualquer avaliação sobre o holdout, o sistema SHALL registar um `ProtocolRegistration` imutável com: universo de instrumentos, períodos de treino/validação/holdout, versões compostas (estratégia + modelo + política), search budget (número máximo de variantes), modelo de custos, métricas, thresholds e seeds. O registo MUST ter aprovação do operador. Os thresholds MUST NOT mudar depois de o holdout ser observado.

#### Scenario: Threshold changed after holdout

- **GIVEN** um protocolo cujo holdout já foi avaliado
- **WHEN** alguém altera um threshold
- **THEN** a alteração é recusada
- **AND** é exigido um novo registo com um holdout genuinamente futuro

#### Scenario: Unregistered experiment

- **GIVEN** um backtest corrido sem `experiment_id` registado
- **WHEN** o resultado é submetido como evidência
- **THEN** é rejeitado
- **AND** conta para o search budget se tiver sido corrido sobre dados do protocolo

### Requirement: Temporal validation with purge and embargo

A avaliação SHALL usar um split cronológico treino/validação/holdout e walk-forward (rolling e expanding), com purge igual ao horizonte máximo do label e embargo de 1% das barras do fold (mínimo de um dia de trading). O holdout final MUST ficar intocado até à avaliação final.

#### Scenario: Overlapping label leaks into test

- **GIVEN** um trade de treino cujo horizonte se sobrepõe ao início do fold de teste
- **WHEN** os folds são construídos
- **THEN** esse trade é removido pelo purge

### Requirement: Uncertainty and drawdown distribution

O sistema SHALL reportar a expectancy líquida e o PF com IC 95% por stationary block bootstrap (comprimento médio `ceil(n^(1/3))`, 10 000 reamostragens, seed registada) e a distribuição do max drawdown por Monte Carlo em blocos (10 000 caminhos, com o sizing real), incluindo p50/p95/p99 e a probabilidade de ruína.

#### Scenario: Positive mean with interval crossing zero

- **GIVEN** uma expectancy média de +0,08R com IC 95% de [−0,05; +0,21]
- **WHEN** o critério de expectancy é avaliado
- **THEN** o critério é `FAIL`

### Requirement: Executed cost stress and parameter sensitivity

O sistema SHALL re-executar o replay completo com custos agravados (×1,5 e ×2,0 sobre spread, comissão e slippage, mais um atraso de inferência de 1 barra) e com perturbações de ±10% e ±20% em cada parâmetro numérico do playbook. Os resultados MUST vir de execuções reais e nunca de um valor fixo.

#### Scenario: Edge disappears under cost stress

- **GIVEN** uma expectancy positiva com custos base
- **WHEN** os custos ×1,5 tornam a expectancy ≤ 0
- **THEN** o critério de cost stress é `FAIL`

#### Scenario: Fragile parameter optimum

- **GIVEN** um parameter set cuja expectancy é positiva só no ponto escolhido
- **WHEN** menos de 70% das vizinhanças ±10% mantêm expectancy > 0
- **THEN** o critério de sensibilidade é `FAIL`

### Requirement: Selection bias and overfitting controls

O sistema SHALL calcular o Deflated Sharpe Ratio, com `N` igual ao número de variantes registadas no search budget, e a Probability of Backtest Overfitting por CSCV com 16 partições. O `N` MUST vir do registo de experiências e nunca ser declarado à mão.

#### Scenario: Many variants tested

- **GIVEN** 40 variantes testadas e um Sharpe observado elevado na melhor
- **WHEN** o DSR é calculado com N = 40
- **THEN** o veredicto usa o DSR, e não o Sharpe bruto

### Requirement: Regime segmentation and ablation

O sistema SHALL reportar métricas por regime (tendência, range, alta e baixa volatilidade, sessão), por estratégia, agente, símbolo e carteira. Executa ablation emparelhada A–H com as mesmas oportunidades, snapshots, custos e política. Um componente de IA MUST ficar ativo só se a melhoria da expectancy líquida face ao grupo B tiver um IC 95% de bootstrap emparelhado acima de zero, já com o custo de IA incluído.

#### Scenario: AI does not add value

- **GIVEN** o grupo F (B + Jev + DeepSeek) com uma melhoria de +0,02R e IC [−0,04; +0,08] face a B
- **WHEN** a ablation é avaliada
- **THEN** o modo de IA ativo não é elegível
- **AND** a IA continua só em shadow, com o resultado reportado

#### Scenario: Concentrated in one regime

- **GIVEN** toda a expectancy positiva concentrada num único regime
- **WHEN** a segmentação é reportada
- **THEN** o relatório marca `REGIME_CONCENTRATION`
- **AND** a elegibilidade fica restrita a esse regime, ou é negada

### Requirement: Minimum capital executability

O sistema SHALL simular a executabilidade com o capital real do operador (inicialmente $10), usando o `minVolume`, o `stepVolume`, a margem, a comissão por lote e a conversão de moeda reais de cada símbolo cTrader. Se menos de 95% das propostas aprovadas forem executáveis sem exceder o risco por trade, o veredicto MUST ser `INSUFFICIENT_EVIDENCE` para esse capital.

#### Scenario: Ten dollar account

- **GIVEN** equity de $10, risco de 1% e XAUUSD com `minVolume` cujo risco mínimo excede $0,10
- **WHEN** a simulação corre
- **THEN** essas propostas são contadas como não executáveis
- **AND** o relatório indica o capital mínimo necessário por símbolo

### Requirement: Forward testing on genuinely future data

O sistema SHALL exigir um forward test em shadow sobre dados posteriores ao registo do protocolo, com duração e amostra pré-aprovadas. A expectancy do forward test MUST cair dentro do IC 95% do out-of-sample.

#### Scenario: Forward diverges from backtest

- **GIVEN** uma expectancy OOS de +0,20R com IC [+0,05; +0,35]
- **WHEN** o forward test dá −0,10R com amostra suficiente
- **THEN** G3 é `FAIL`

### Requirement: Pass and fail criteria

O protocolo SHALL avaliar os critérios Q1–Q12 com os thresholds aprovados no registo. O veredicto é `PASS` só se todos forem `PASS`. Qualquer critério `NOT_RUN`, `BLOCKED` ou `INSUFFICIENT_EVIDENCE` MUST impedir o `PASS`.

#### Scenario: Proposed initial thresholds

- **GIVEN** um registo novo sem thresholds aprovados
- **WHEN** a proposta é gerada
- **THEN** propõe: Q1 ≥ 200 trades OOS (ou o valor da análise de poder, se maior); Q2 limite inferior do IC 95% da expectancy > 0; Q3 PF ≥ 1,2 com limite inferior do IC > 1,0
- **AND** Q4 drawdown Monte Carlo p95 ≤ 15%; Q5 expectancy > 0 com custos ×1,5; Q6 ≥ 70% das vizinhanças ±10% positivas
- **AND** Q7 DSR ≥ 0,95; Q8 PBO ≤ 0,20; Q9 ≥ 95% de propostas executáveis
- **AND** Q10 forward dentro do IC 95% OOS; Q11 custos reais do broker confirmados; Q12 unresolved com MTM ≤ 5%

#### Scenario: Current real backtest

- **GIVEN** o backtest real de 26/11/2026 (26 trades, expectancy −0,328R, PF 0,63)
- **WHEN** é avaliado sob este protocolo
- **THEN** Q1 é `INSUFFICIENT_EVIDENCE`, Q2 e Q3 são `FAIL`, e Q5–Q8 e Q10 são `NOT_RUN`
- **AND** o veredicto G3 é `FAIL`

#### Scenario: Synthetic data submitted

- **GIVEN** um relatório gerado sobre fixtures sintéticas
- **WHEN** é submetido como evidência G3
- **THEN** é rejeitado com `SYNTHETIC_DATA_NOT_EVIDENCE`
