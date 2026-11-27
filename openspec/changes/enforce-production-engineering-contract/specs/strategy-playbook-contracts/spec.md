# Spec Delta

## Purpose

Dar a cada estratégia um contrato matemático exato (estados, parâmetros versionados, fórmulas, entrada, stop, target, expiração, invalidação e fixtures), para que implementações independentes produzam as mesmas decisões a partir dos mesmos dados. Os valores numéricos são hipóteses iniciais `@1.0.0`; a versão bearish de cada regra é o espelho exato da bullish.

## ADDED Requirements

### Requirement: Mandatory playbook contract

Cada estratégia SHALL ter um `PlaybookContract` versionado com: ID, versão, mercados/timeframes/sessões, `warmup_bars`, `StrategyParameterSet`, máquina de estados, trigger causal, fórmulas de entry/stop/target, `expiry_bars`, invalidação, custos, reason codes e fixtures. Uma estratégia sem contrato MUST NOT entrar no runtime nem no replay de evidência.

#### Scenario: Strategy without contract

- **GIVEN** uma estratégia registada sem `PlaybookContract`
- **WHEN** o runtime ou o replay de evidência a carrega
- **THEN** o carregamento falha com `PLAYBOOK_CONTRACT_MISSING`

### Requirement: Common causal notation

As fórmulas SHALL usar só barras fechadas até `i`, a última barra fechada no momento da decisão. `ATR` é ATR(14) de Wilder no timeframe do trigger. Um swing é confirmado com 2 barras de cada lado e só fica disponível em `i ≥ pivot + 2`. `RR_net = (|target − entry| − cost) / (|entry − stop| + cost)`, com `cost` round trip em preço.

#### Scenario: Unconfirmed pivot not used

- **GIVEN** um mínimo local na barra `i−1`
- **WHEN** a decisão é tomada na barra `i`
- **THEN** esse mínimo ainda não é um swing confirmado

### Requirement: Parameters are versioned research hypotheses

Os valores numéricos SHALL ser registados como hipóteses (`rationale = "initial_hypothesis"`) e MUST NOT ser apresentados como comprovadamente rentáveis. Os parâmetros MUST ser congelados antes de qualquer avaliação sobre o holdout. Alterar um parâmetro cria uma nova versão, sem evidência herdada.

#### Scenario: Parameter change creates new version

- **GIVEN** `ict_po3@1.0.0` com evidência associada
- **WHEN** `displacement_min_atr` muda de 1,2 para 1,3
- **THEN** é criada `ict_po3@1.1.0`, que não herda nenhuma evidência nem aprovação

#### Scenario: Tuning after holdout observed

- **GIVEN** um parameter set já avaliado sobre o holdout
- **WHEN** algum parâmetro é alterado
- **THEN** o holdout fica consumido para essa família, e a nova versão exige um holdout genuinamente futuro

### Requirement: PO3 state machine

`ict_po3` SHALL ser uma máquina de estados por `symbol + session_date + direction`, com as transições `WAITING → ACCUMULATION → RANGE_LOCKED → SWEEP_DETECTED → RECLAIM_CONFIRMED → DISPLACEMENT_CONFIRMED → STRUCTURE_SHIFT_CONFIRMED → ENTRY_ELIGIBLE → EXECUTED | INVALIDATED | EXPIRED`. Duas transições MUST NOT ocorrer na mesma barra, salvo sweep e reclaim na mesma vela.

#### Scenario: Valid bullish PO3

- **GIVEN** a fixture `po3_bullish_valid`
- **WHEN** a máquina processa as barras uma a uma
- **THEN** percorre todos os estados até `ENTRY_ELIGIBLE` na barra esperada da fixture

#### Scenario: Sweep and reclaim in one candle

- **GIVEN** uma vela com `low < range_low` e `close > range_low`
- **WHEN** fecha
- **THEN** o estado avança para `RECLAIM_CONFIRMED` nessa barra

#### Scenario: Bearish symmetry

- **GIVEN** a fixture bullish espelhada verticalmente (preço → `2·ref − preço`)
- **WHEN** a máquina corre na direção bearish
- **THEN** produz as mesmas transições, nas mesmas barras, com níveis espelhados

### Requirement: PO3 range and sweep

O range SHALL ser `max(high)`/`min(low)` das barras fechadas da sessão Ásia (00:00–06:00 UTC, ajustada por DST), bloqueado em `RANGE_LOCKED` e nunca recalculado. Larguras acima de 3,0×ATR dão `INVALIDATED(RANGE_TOO_WIDE)`. O sweep exige uma penetração abaixo de `range_low` entre 0,1×ATR (e pelo menos 2 ticks) e 1,5×ATR.

#### Scenario: Range not recomputed retroactively

- **GIVEN** um range bloqueado às 06:00 UTC
- **WHEN** às 08:00 surge uma barra que tornaria o range mais largo
- **THEN** `range_high` e `range_low` mantêm os valores bloqueados

#### Scenario: Sustained breakout is not a sweep

- **GIVEN** uma penetração de 2,0×ATR abaixo de `range_low`
- **WHEN** a barra fecha
- **THEN** o estado é `INVALIDATED(BREAKOUT_NOT_SWEEP)`

#### Scenario: DST shift

- **GIVEN** uma sessão que atravessa uma mudança de horário DST nos EUA ou na UE
- **WHEN** a janela de acumulação é calculada
- **THEN** usa os limites UTC corretos para essa data

### Requirement: PO3 reclaim, displacement and structure shift

O reclaim SHALL ser um `close > range_low` até 3 barras depois do sweep. O displacement SHALL ser uma vela, até 4 barras depois do reclaim, com `close − open ≥ 1,2×ATR` e `body/range ≥ 0,6`. A quebra estrutural SHALL ser um `close` acima do último swing high confirmado antes do sweep, até 4 barras depois do displacement.

#### Scenario: Sweep without reclaim

- **GIVEN** um sweep de 0,5×ATR sem fecho dentro do range em 3 barras
- **WHEN** a janela de reclaim termina
- **THEN** o estado é `INVALIDATED(NO_RECLAIM)`

#### Scenario: Weak displacement

- **GIVEN** uma vela de 1,0×ATR depois do reclaim
- **WHEN** a janela de displacement avalia essa vela
- **THEN** o displacement não é confirmado

### Requirement: PO3 entry, stop, target and expiry

A entrada SHALL ter duas variantes versionadas em separado: `retest` (limit em `max(range_low, FVG.top)`) e `continuation` (próximo quote executável). Stop: `min(low do sweep à quebra) − max(0,1×ATR, spread)`. Target: `min(entry + 2,5R, nível oposto mais próximo)`. Rejeitar se `RR_net < 2,0`. Expira 8 barras depois da quebra ou no fim da sessão de Nova Iorque.

#### Scenario: Levels match hand calculation

- **GIVEN** a fixture `po3_bullish_valid`, com níveis pré-calculados à mão
- **WHEN** chega a `ENTRY_ELIGIBLE`
- **THEN** stop e target coincidem com os valores esperados com tolerância de 1 tick

#### Scenario: Setup expires

- **GIVEN** `STRUCTURE_SHIFT_CONFIRMED` sem condição de entrada durante 8 barras
- **WHEN** a nona barra fecha
- **THEN** o estado é `EXPIRED`

#### Scenario: Duplicate setup blocked

- **GIVEN** um setup já executado para `symbol + session_date + direction + version`
- **WHEN** a mesma sessão volta a formar condições
- **THEN** o novo candidato é rejeitado com `DUPLICATE_SETUP`

### Requirement: Trend pullback contract

`trend_pullback` SHALL exigir `EMA50 > EMA200` e HH+HL nos 2 últimos swings confirmados; pullback a `EMA21 ± 0,5×ATR` ou a uma zona pré-existente; e trigger `close[i] > high[i−1]` com corpo ≥ 0,5×ATR. Stop: mínimo do pullback − 0,1×ATR. Target: 2,0R ou o swing high anterior, com `RR_net ≥ 1,5`. Invalida com fecho abaixo do último HL; expira 6 barras depois do toque.

#### Scenario: Pullback breaks last higher low

- **GIVEN** um pullback que fecha abaixo do último HL confirmado
- **WHEN** a barra fecha
- **THEN** o candidato é `INVALIDATED(STRUCTURE_BROKEN)`

### Requirement: Liquidity sweep reversal contract

`liquidity_sweep_reversal` SHALL usar como nível um swing confirmado ou equal highs/lows (`|h1 − h2| ≤ 0,1×ATR`). O sweep excede o nível entre 0,1 e 1,5×ATR e fecha de volta em ≤ 2 barras. Barras com spread acima de 3× o spread mediano MUST ser excluídas. Stop: extremo do sweep + 0,1×ATR.

#### Scenario: Spread spike mistaken for sweep

- **GIVEN** uma penetração do nível numa barra com spread 5× acima do mediano
- **WHEN** o detetor corre
- **THEN** não é emitido nenhum candidato, com o motivo `SPREAD_ANOMALY`

### Requirement: FVG retracement contract

`fvg_retracement` SHALL identificar um FVG bullish quando `low[i] > high[i−2]`, o gap é ≥ 0,3×ATR e a vela `i−1` desloca ≥ 1,0×ATR. A zona só existe a partir da barra `i`. A entrada exige retracement à zona em ≤ 10 barras. Um fecho abaixo de `high[i−2]` invalida a zona.

#### Scenario: FVG zone not available before formation

- **GIVEN** um FVG formado na barra `i`
- **WHEN** a decisão é tomada na barra `i−1`
- **THEN** a zona não existe no snapshot

### Requirement: Order block retest contract

`order_block_retest` SHALL definir a zona como a última vela contrária antes de um displacement ≥ 1,2×ATR que quebra um swing confirmado. A zona só fica disponível na barra que confirma a quebra, fica mitigada no primeiro toque e expira em 20 barras.

#### Scenario: Retroactive order block rejected

- **GIVEN** uma quebra estrutural confirmada na barra `b`
- **WHEN** a decisão é tomada antes de `b`
- **THEN** a zona do order block não está disponível

### Requirement: Engulfing reversal contract

`engulfing_reversal` SHALL exigir cores opostas, o corpo de `i` a envolver o corpo de `i−1` com tolerância de 1 tick, `body[i−1] ≥ 0,2×ATR` e a vela a ≤ 0,5×ATR de um nível confirmado. Sem nível, o resultado MUST ser `NO_CONTEXT`.

#### Scenario: Engulfing on doji is rejected

- **GIVEN** uma vela anterior com corpo de 0,05×ATR
- **WHEN** a vela atual a envolve
- **THEN** não é emitido nenhum candidato, com o motivo `PRIOR_BODY_TOO_SMALL`

### Requirement: Triangle breakout contract

`triangle_breakout` SHALL exigir ≥ 2 toques confirmados por linha, linhas por regressão sobre pivots confirmados, diferença de inclinação ≥ 0,05×ATR/barra e largura decrescente. O breakout é um fecho além da linha em ≥ 0,2×ATR; o retest é uma variante separada.

#### Scenario: Near parallel lines are not a triangle

- **GIVEN** duas linhas com diferença de inclinação de 0,01×ATR/barra
- **WHEN** o detetor corre
- **THEN** não é reportado nenhum triângulo

### Requirement: Range mean reversion contract

`range_mean_reversion` SHALL exigir um range com ≥ 3 toques confirmados, largura ≥ 3× o custo round trip e ADX(14) < 20, com entrada na extremidade depois de uma vela de rejeição. ADX ≥ 25 ou um fecho fora do range invalida o setup.

#### Scenario: Expansion regime

- **GIVEN** um range válido em que o ADX(14) sobe para 27
- **WHEN** a barra fecha
- **THEN** o setup é `INVALIDATED(REGIME_EXPANSION)`

### Requirement: Double and triple top or bottom contract

`double_triple_top_bottom` SHALL exigir 2 ou 3 pivots confirmados dentro de 0,3×ATR entre si, separados por ≥ 5 barras. A neckline é o extremo intermédio e o trigger é um fecho além da neckline.

#### Scenario: Pivots too close in time

- **GIVEN** dois topos dentro de 0,1×ATR separados por 3 barras
- **WHEN** o detetor corre
- **THEN** não é reportado nenhum padrão

### Requirement: Head and shoulders contract

`head_shoulders` SHALL exigir 5 swings confirmados, com a cabeça ≥ 0,5×ATR além dos dois ombros e os ombros dentro de 0,5×ATR entre si. A neckline passa pelos dois vales e o trigger é um fecho além dela; o retest é uma variante separada.

#### Scenario: Head not dominant

- **GIVEN** uma cabeça apenas 0,2×ATR acima dos ombros
- **WHEN** o detetor corre
- **THEN** não é reportado nenhum padrão

### Requirement: Baseline strategies preserved

`sma_cross`, `rsi_reversal` e `breakout` SHALL ter contratos que documentam o comportamento atual sem o alterar, e servem de baselines verificáveis.

#### Scenario: Baseline regression

- **GIVEN** os resultados atuais de `sma_cross` numa fixture de referência
- **WHEN** a estratégia passa a correr sob `PlaybookContract`
- **THEN** as decisões são idênticas, barra a barra

### Requirement: Fixture coverage per playbook

Cada contrato SHALL ter, no mínimo, 2 fixtures positivas (bullish e bearish), 3 negativas, 2 de casos-limite (no threshold e um tick abaixo), 1 de truncagem causal e 1 de warmup insuficiente. Os valores esperados MUST ser calculados à mão ou por referência externa, e nunca pela própria implementação.

#### Scenario: Threshold boundary

- **GIVEN** um displacement exatamente igual a `1,2 × ATR`
- **WHEN** a máquina avalia a barra
- **THEN** o resultado segue a comparação `≥` do contrato, e um tick abaixo é rejeitado

#### Scenario: Causal truncation parity

- **GIVEN** uma série completa e a mesma série truncada na barra `i`
- **WHEN** o estado do playbook é calculado em `i` nas duas
- **THEN** os estados e níveis são idênticos

#### Scenario: Insufficient warmup

- **GIVEN** menos barras do que `warmup_bars`
- **WHEN** o playbook é avaliado
- **THEN** devolve `NO_TRADE(INSUFFICIENT_WARMUP)` sem exceção
