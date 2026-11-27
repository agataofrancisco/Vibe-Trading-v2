# Spec Delta

## Purpose

Produzir evidência quantitativa honesta através de um replay global de carteira, custos realistas, walk-forward com holdout e ablation de componentes de IA.

## ADDED Requirements

### Requirement: Global chronological replay

O sistema SHALL executar replay com uma fila global de eventos cronológicos para todos os símbolos e timeframes, sem esgotar um símbolo antes dos outros.

#### Scenario: Multi-symbol ordering

- **GIVEN** dois símbolos com eventos intercalados
- **WHEN** o replay corre
- **THEN** os eventos são processados por `event_time` global
- **AND** nenhum símbolo avança para o futuro antes do outro

#### Scenario: Portfolio equity

- **GIVEN** posições abertas em vários símbolos
- **WHEN** o equity é calculado
- **THEN** inclui mark-to-market de todas as posições
- **AND** reservas concorrentes são respeitadas

### Requirement: Realistic fills and costs

O sistema SHALL preencher entradas após a informação estar disponível e no próximo quote executável, e SHALL aplicar spread, comissão, slippage e swaps sem duplicar o spread.

#### Scenario: No fill at signal close

- **GIVEN** um sinal gerado no close de uma barra
- **WHEN** o fill é simulado
- **THEN** a entrada ocorre no próximo quote/barra executável
- **AND** não no close que gerou o sinal

#### Scenario: Gap through stop

- **GIVEN** um gap adverso além do stop
- **WHEN** o trade é resolvido
- **THEN** o fill ocorre no open
- **AND** a perda é pior do que -1R

#### Scenario: Spread not double counted

- **GIVEN** um spread já embutido no bid/ask
- **WHEN** os custos são aplicados
- **THEN** o spread não é somado duas vezes

### Requirement: Unresolved and censored reporting

O sistema SHALL reportar posições não fechadas no fim do período com mark-to-market e política de fim, sem as excluir silenciosamente.

#### Scenario: Open position at end

- **GIVEN** uma posição aberta no fim do período
- **WHEN** o relatório é gerado
- **THEN** é contada como unresolved/censored
- **AND** o MTM é apresentado
- **AND** não é contada como win/loss

### Requirement: Walk-forward with purge and holdout

O sistema SHALL usar split cronológico com purge/embargo e SHALL manter um holdout final intocado até à decisão.

#### Scenario: Label overlap

- **GIVEN** um label com horizonte definido
- **WHEN** os folds são construídos
- **THEN** há purge/embargo para evitar overlap
- **AND** nenhum label cruza treino e teste

#### Scenario: Holdout observed early

- **GIVEN** um holdout definido
- **WHEN** se tenta otimizar parâmetros nele
- **THEN** a operação é recusada
- **AND** o resultado é reportado como inválido

### Requirement: Ablation of intelligence components

O sistema SHALL comparar grupos A–H com os mesmos snapshots, custos e política, variando apenas o componente de IA.

#### Scenario: AI does not add value

- **GIVEN** o baseline determinístico supera o modo híbrido fora da amostra
- **WHEN** a ablation é avaliada
- **THEN** a IA não é promovida
- **AND** o resultado negativo é reportado

#### Scenario: Paired comparison

- **GIVEN** dois grupos de ablation
- **WHEN** são comparados
- **THEN** usam a mesma lista de oportunidades e custos
- **AND** as diferenças de seleção são registadas

### Requirement: Research flags cannot reach Live

O sistema SHALL marcar flags de research e SHALL recusá-las em execução Live.

#### Scenario: Relaxed loss streak in Live

- **GIVEN** `--loss-streak-limit 0` numa configuração Live
- **WHEN** o runtime arranca
- **THEN** a configuração é recusada
- **AND** o modo Live não é ativado

### Requirement: Decision cohort is separate from portfolio replay

O sistema SHALL manter o estudo de cohort de decisões (confluence/shadow) separado do replay completo de carteira e SHALL NOT substituir as métricas de um pelo outro.

#### Scenario: Cohort gate

- **GIVEN** menos de 100 decisões direcionais com preço ou menos de 30 trades simulados por política
- **WHEN** o estudo de cohort é avaliado
- **THEN** o veredicto é `insufficient_data`
- **AND** nenhuma política é ativada

#### Scenario: Cohort vs portfolio metrics

- **GIVEN** um resultado de cohort e um resultado de replay de carteira
- **WHEN** são reportados
- **THEN** são apresentados separadamente
- **AND** o cohort não é tratado como fill real nem como backtest de carteira
