# Spec Delta

## Purpose

Medir a qualidade da deteção de padrões e o desempenho de cada padrão e de cada confirmador, para saber onde existe edge e porquê os trades falham. Exemplo: o stop é atingido antes do target porque o stop está apertado demais, ou porque o padrão não tem edge? A deteção continua a ser feita por código; esta capability mede-a, não a transfere para LLMs.

## ADDED Requirements

### Requirement: Hand-labeled pattern reference set

O sistema SHALL manter um conjunto de referência versionado, com padrões marcados à mão sobre dados reais cTrader: símbolo, timeframe, barra de confirmação, direção, níveis e quem marcou. O conjunto MUST ter pelo menos 30 positivos e 30 negativos por playbook prioritário antes de reportar a qualidade da deteção.

#### Scenario: Reference set too small

- **GIVEN** 12 PO3 marcados à mão
- **WHEN** a qualidade da deteção do PO3 é pedida
- **THEN** o resultado é `INSUFFICIENT_EVIDENCE` com `REFERENCE_SET_TOO_SMALL`

### Requirement: Detection quality metrics

Para cada playbook, o sistema SHALL calcular a precisão, o recall e o F1 do detetor contra o conjunto de referência, com tolerância de ±1 barra na confirmação, e listar os falsos positivos e os falsos negativos com a barra e o reason code.

#### Scenario: Detector misses labeled pattern

- **GIVEN** um PO3 marcado à mão que o detetor não emite
- **WHEN** as métricas são calculadas
- **THEN** o caso aparece como falso negativo, com o estado em que a máquina parou

#### Scenario: Labels not used for tuning

- **GIVEN** o conjunto de referência usado para medir a deteção
- **WHEN** os parâmetros do detetor mudam depois de vistas as métricas
- **THEN** a nova versão exige uma partição de referência nova, não usada para o ajuste

### Requirement: Per-pattern trade analytics

Para cada trade de replay, o sistema SHALL registar o padrão e a versão, o MFE e o MAE em R, as barras até ao MFE e ao MAE, o resultado e o motivo de saída. Os resultados SHALL ser agregados por padrão, regime, sessão, símbolo e agente, com expectancy líquida, PF e IC 95%.

#### Scenario: Stop too tight diagnosis

- **GIVEN** trades perdedores com MFE mediano ≥ 1,5R antes de bater no stop
- **WHEN** o relatório por padrão é gerado
- **THEN** o padrão é marcado `STOP_PLACEMENT_SUSPECT`, com a distribuição de MAE dos vencedores

#### Scenario: No edge diagnosis

- **GIVEN** trades perdedores com MFE mediano < 0,3R
- **WHEN** o relatório por padrão é gerado
- **THEN** o padrão é marcado `NO_FAVORABLE_EXCURSION`

### Requirement: Confirmer contribution analysis

O sistema SHALL medir a contribuição de cada confirmador (BOS/CHoCH, FVG, EMA, sessão, volume relativo, padrão de chart) através de ablation emparelhada sobre as mesmas oportunidades, removendo um confirmador de cada vez. Confirmadores redundantes MUST NOT contar como evidência independente no score de qualidade.

#### Scenario: Confirmer adds no value

- **GIVEN** o day_trader com e sem o confirmador FVG
- **WHEN** a diferença de expectancy tem IC 95% a incluir zero
- **THEN** o FVG é reportado como `NO_INCREMENTAL_VALUE` para esse agente

#### Scenario: Correlated confirmers

- **GIVEN** dois confirmadores com correlação de ativação > 0,8
- **WHEN** o score de qualidade é auditado
- **THEN** o relatório marca `REDUNDANT_CONFIRMERS`

### Requirement: AI contribution per pattern

Para os grupos de ablation com IA, o sistema SHALL reportar por padrão quantos candidatos a IA reteve, reduziu ou rejeitou, e a expectancy líquida de cada subconjunto. Inclui os trades rejeitados pela IA, simulados como se executados (false rejections).

#### Scenario: AI rejects winners

- **GIVEN** candidatos PO3 rejeitados pelo analista
- **WHEN** a expectancy desses candidatos simulados é superior à dos retidos
- **THEN** o relatório marca `AI_FALSE_REJECTION` para o PO3

### Requirement: Pattern analytics feed the protocol, not the runtime

As métricas desta capability SHALL alimentar hipóteses de nova versão registadas no protocolo estatístico. MUST NOT alterar parâmetros, pesos ou thresholds no runtime de forma automática.

#### Scenario: Analytics suggests wider stop

- **GIVEN** um relatório `STOP_PLACEMENT_SUSPECT` para o PO3
- **WHEN** alguém quer alargar o buffer do stop
- **THEN** é criada uma nova versão registada com um holdout novo, e a versão atual mantém-se inalterada
