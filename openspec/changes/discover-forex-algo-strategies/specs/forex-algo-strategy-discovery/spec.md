# Spec Delta

## ADDED Requirements

### Requirement: Open candidate inventory

O processo SHALL inventariar pares FX, famílias de estratégias, indicadores e horizontes sem pressupor um vencedor. SHALL justificar a shortlist por dados, custos e hipótese publicada, antes de consultar o PnL dos novos backtests.

#### Scenario: Pair with good turnover but poor broker data

- **GIVEN** um par com alto turnover global mas sem histórico ou custos verificáveis na conta
- **WHEN** a shortlist é formada
- **THEN** o par fica `NOT_TESTABLE` com razão
- **AND** outro par não herda automaticamente o seu lugar por retorno observado.

### Requirement: Small fixed comparison

O avaliador SHALL congelar no máximo quatro pares, três regras e dois horizontes no primeiro lote e SHALL registar todas as células tentadas, inclusive falhas. Cada regra SHALL ter sinais, entradas, saídas e indicadores definidos causalmente antes da avaliação.

#### Scenario: Indicator added after a loss

- **GIVEN** uma regra que perdeu na validação
- **WHEN** alguém propõe adicionar RSI, MA, Bollinger ou outro filtro
- **THEN** a mudança recebe nova versão/hipótese e conta como nova tentativa
- **AND** não altera retroactivamente o resultado anterior.

### Requirement: Comparable net performance

O replay SHALL aplicar períodos comuns, bid/ask ou aproximação declarada, custos e política de risco iguais, baselines no-trade e entradas aleatórias pareadas. SHALL reportar PnL realizado/aberto, R líquido, drawdown, número de trades e razões de rejeição por célula.

#### Scenario: Gross winner loses after costs

- **GIVEN** uma regra positiva antes de spread/comissão/slippage e negativa depois
- **WHEN** a matriz é ordenada
- **THEN** é registada como falha líquida
- **AND** não recebe estado promissor com base no retorno bruto.

### Requirement: Holdout and no-winner outcome

O processo SHALL seleccionar configurações na validação e abrir o holdout uma vez por versão congelada. SHALL produzir `NO_WINNER`, `INSUFFICIENT_EVIDENCE` ou `NOT_TESTABLE` quando apropriado, sem continuar a ajustar sobre o mesmo holdout.

#### Scenario: No candidate survives

- **GIVEN** todas as células sem vantagem líquida estável ou sem amostra suficiente
- **WHEN** o relatório final é emitido
- **THEN** a conclusão é `NO_WINNER` ou `INSUFFICIENT_EVIDENCE`
- **AND** nenhum par, indicador ou estratégia é seleccionado à força.

### Requirement: Separate ten-dollar executability

O processo SHALL avaliar volume mínimo, margem e risco da conta Demo de 10 USD independentemente da vantagem estimada e SHALL NOT autorizar ordens Demo ou Live nesta change.

#### Scenario: Profitable signal but impossible minimum lot

- **GIVEN** uma célula promissora com volume mínimo acima do risco permitido
- **WHEN** se calcula a viabilidade da conta
- **THEN** o estado de execução é `NOT_EXECUTABLE`
- **AND** nenhuma operação fictícia é incluída no saldo de 10 USD.
