# Spec Delta

## ADDED Requirements

### Requirement: Single research market and deterministic rule

O sistema SHALL permitir uma experiência research restrita a EUR/USD, M15, uma regra de breakout de price action e uma SMA direccional. SHALL rejeitar símbolos, agentes, modelos ou indicadores adicionais nessa experiência.

#### Scenario: Closed-bar long breakout

- **GIVEN** 12 barras M15 anteriores com máximo H e uma SMA50 disponível sem dados futuros
- **WHEN** uma barra entre 07:00 e 16:00 UTC fecha acima de H e da SMA50
- **THEN** a experiência cria no máximo um sinal long para esse rompimento
- **AND** apenas o próximo preço executável pode abrir a posição.

#### Scenario: Short symmetry and missing warmup

- **GIVEN** o caso espelhado abaixo do mínimo anterior e da SMA50
- **WHEN** a barra fecha
- **THEN** a regra aplica stop e saída simétricos
- **AND** sem 12 barras anteriores ou SMA50 completa não cria sinal.

### Requirement: Fixed entry and exit contract

O replay SHALL usar stop no extremo oposto da barra do sinal, target de 1,5R executável e saída no primeiro entre stop, target, 16 barras ou 17:00 UTC. SHALL contabilizar bid/ask, custos, gaps e volume mínimo, e identificar aproximação OHLC.

#### Scenario: Impossible ten-dollar entry

- **GIVEN** capital de 10 USD, risco autorizado e contrato EUR/USD com 0,01 lote mínimo
- **WHEN** o volume mínimo excede o risco ou margem disponível
- **THEN** o replay regista rejeição e razão
- **AND** a equity e a contagem de trades não incluem fill fictício.

### Requirement: Small, recorded experiment

O avaliador SHALL comparar breakout + SMA, breakout sem SMA e no-trade com os mesmos dados/custos. SHALL limitar ajustes aos quatro pares pré-registados N∈{12,24} e SMA∈{50,100}, registar cada tentativa e reservar o holdout final até à selecção congelada.

#### Scenario: A configuration fails validation

- **GIVEN** uma configuração com bom resultado no desenvolvimento e resultado fraco na validação
- **WHEN** o candidato é avaliado
- **THEN** a falha fica no ledger
- **AND** o holdout não é usado para encontrar novos parâmetros.

### Requirement: Separate edge and executability conclusions

O relatório SHALL separar expectancy líquida, custos, trades fechados/abertos e incerteza da viabilidade de execução a 10 USD. SHALL usar `INSUFFICIENT_DATA`, `INSUFFICIENT_EVIDENCE` ou `FAILED_HYPOTHESIS` quando aplicável e SHALL NOT autorizar ordens com base nesta change.

#### Scenario: Positive marked equity with too few closed trades

- **GIVEN** PnL positivo mas poucos trades resolvidos ou posições ainda abertas
- **WHEN** o relatório é emitido
- **THEN** o estado é `INSUFFICIENT_EVIDENCE`
- **AND** PnL realizado e não realizado aparecem separados.
