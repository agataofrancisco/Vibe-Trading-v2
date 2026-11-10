# Spec Delta

## Purpose

Fornecer features determinísticas e testáveis de price action, liquidez, estrutura de mercado e conceitos ICT para os agentes de trading.

## ADDED Requirements

### Requirement: Cálculo de indicadores base

O motor de features SHALL calcular ATR, EMA, body ratio, upper wick ratio, lower wick ratio, volume relativo e classificação de doji a partir de barras OHLCV.

#### Scenario: Barras suficientes

- **WHEN** existem barras suficientes para o período configurado
- **THEN** o motor devolve valores numéricos determinísticos e finitos

#### Scenario: Barras insuficientes

- **WHEN** existem menos barras do que o período mínimo
- **THEN** o motor devolve `None` ou um estado explícito de dados insuficientes, sem lançar exceção

### Requirement: Deteção de liquidez e estrutura

O motor SHALL detetar liquidity sweeps, estrutura de mercado (`HH_HL`, `LH_LL`, `range`) e BOS/CHOCH numa janela configurável.

#### Scenario: Sweep de máxima

- **WHEN** o preço rompe a máxima dos últimos N bars e fecha novamente dentro do intervalo
- **THEN** o motor classifica o evento como `sweep_high` e regista o nível varrido

#### Scenario: Estrutura de tendência

- **WHEN** a sequência recente forma higher highs e higher lows
- **THEN** o motor classifica a estrutura como `HH_HL`

### Requirement: Deteção de zonas ICT

O motor SHALL detetar Fair Value Gaps, proximidade a order blocks e classificação premium/discount.

#### Scenario: FVG bullish

- **WHEN** a low da barra atual fica acima da high de duas barras anteriores
- **THEN** o motor classifica `bullish_FVG` e devolve a zona de imbalance

#### Scenario: Preço em premium

- **WHEN** o close está acima de 50% do range dos últimos 50 bars com buffer
- **THEN** o motor classifica o preço como `premium`

### Requirement: Power of Three

O motor SHALL classificar a fase Power of Three como `accumulation`, `manipulation` ou `distribution`, com uma confiança entre 0 e 1.

#### Scenario: Fase completa

- **WHEN** existe compressão, sweep do extremo da caixa e deslocamento com BOS
- **THEN** o motor devolve `distribution` com confiança calculada a partir da compressão, profundidade do sweep e força do deslocamento

#### Scenario: Dados de sessão insuficientes

- **WHEN** existem menos de 30 barras na sessão analisada
- **THEN** o motor devolve `None` para a fase Power of Three

### Requirement: Classificação de sessão

O motor SHALL classificar cada timestamp UTC como `asia`, `london`, `ny` ou `off`.

#### Scenario: Sessão de Londres

- **WHEN** o timestamp está dentro da janela configurada de Londres
- **THEN** a sessão devolvida é `london`

### Requirement: Determinismo e validação de dados

O motor SHALL produzir o mesmo resultado para o mesmo input e SHALL devolver um estado de `no_trade` quando os dados estejam malformados, stale ou insuficientes.

#### Scenario: Dados malformados

- **WHEN** uma barra tem `high < low` ou valores não finitos
- **THEN** o motor rejeita o frame e devolve um estado explícito de dados inválidos

#### Scenario: Reprocessamento do mesmo frame

- **WHEN** o mesmo frame é processado duas vezes
- **THEN** os valores das features são idênticos

### Requirement: Snapshot tipado de features

O motor SHALL devolver um snapshot tipado com todos os valores calculados e um campo `extra` para features adicionais.

#### Scenario: Snapshot completo

- **WHEN** o motor termina uma análise válida
- **THEN** devolve um objeto com ATR, EMAs, rácios, volume, estrutura, zonas ICT, Power of Three, sessão e `extra`
