# Spec Delta

## Purpose

Garantir que cada avaliação de estratégia que produz métricas é registada, para que a deflação por pesquisa (DSR/PBO em `statistical-edge-protocol`) use um `N` completo por construção e não declarado à mão.

## ADDED Requirements

### Requirement: Single evaluation entry point

O sistema SHALL expor `evaluate_candidate` como único caminho que devolve métricas de desempenho de uma estratégia, e SHALL registar cada chamada num trial ledger append-only antes de devolver o resultado.

#### Scenario: Script bypasses the entry point

- **GIVEN** um módulo em `scripts/`, `backend/services/studio_*`, `backend/optimizer_utils.py` ou `backend/agents/*` (exceto o kernel)
- **WHEN** importa diretamente o kernel de replay
- **THEN** o contrato `import-linter` falha no CI

#### Scenario: Every evaluation recorded

- **GIVEN** um loop LLM que avalia 40 candidatos
- **WHEN** termina
- **THEN** o ledger contém 40 trials com `origin=llm_loop`
- **AND** cada trial tem `candidate_hash`, `data_hash`, `window`, `commit` e `family_id`

#### Scenario: Ledger unavailable

- **GIVEN** o ledger não pode ser escrito
- **WHEN** `evaluate_candidate` é chamado
- **THEN** falha fechado
- **AND** não devolve métricas

### Requirement: Hypothesis families

Cada trial SHALL pertencer a uma família: uma hipótese pré-registada ou `exploratory:<slug>`. O `N` e a dispersão de Sharpe do DSR SHALL ser calculados por família a partir do ledger.

#### Scenario: N from ledger

- **GIVEN** uma família com 23 trials registados
- **WHEN** o DSR é calculado
- **THEN** usa `N = 23` e a dispersão real dos 23 Sharpe
- **AND** qualquer `N` fornecido manualmente é ignorado e reportado como violação

#### Scenario: Exploratory family promotion

- **GIVEN** uma família `exploratory:*`
- **WHEN** se tenta promover um candidato dela
- **THEN** a promoção é recusada
- **AND** é exigida uma nova família pré-registada com holdout próprio

### Requirement: Holdout single use

Uma janela `holdout` SHALL só ser avaliada numa família `frozen`, e apenas para os braços (`candidate_hash`) declarados no freeze. Cada braço SHALL ser avaliado no holdout uma única vez por cenário de custo. Um freeze SHALL ser único: não se acrescentam braços depois.

#### Scenario: Holdout before freeze

- **GIVEN** uma família ainda não congelada
- **WHEN** um candidato é avaliado no holdout
- **THEN** a avaliação é recusada antes de correr (sem expor métricas)

#### Scenario: New candidate after the freeze

- **GIVEN** uma família congelada com os braços A e B
- **WHEN** um candidato C é avaliado no holdout
- **THEN** a avaliação é recusada
- **AND** o holdout não se transforma noutra pesquisa

#### Scenario: Holdout re-run

- **GIVEN** um braço já avaliado no holdout no cenário `base`
- **WHEN** é avaliado outra vez no cenário `base`
- **THEN** a avaliação é recusada
- **AND** a mesma avaliação no cenário `cost_x1.5` é aceite, porque é uma análise de sensibilidade do mesmo braço

#### Scenario: Invalidated family

- **GIVEN** uma família marcada como inválida
- **WHEN** qualquer braço é avaliado no holdout
- **THEN** a avaliação é recusada e a família não é elegível para promoção

### Requirement: Historical trials imported

As iterações já executadas em `docs/research/` SHALL ser importadas para o ledger como trials `origin=manual`, nas famílias correspondentes.

#### Scenario: Pattern iterations counted

- **GIVEN** os ficheiros `multi_agent_pipeline_day_trader_m15*.json` (5000, no_pause, v2 e patterns v1–v7)
- **WHEN** a importação corre
- **THEN** cada par (ficheiro, símbolo) gera um trial na família `exploratory:history:pipeline:day_trader:m15`
- **AND** o `N` dessa família reflete todas as iterações (29 trials válidos; 1 run falhado fica registado como `error` e não conta)
- **AND** como só há métricas agregadas, o Sharpe de cada trial é uma estimativa de dois pontos, marcada como tal

### Requirement: Studio and optimizer runs are trials

Cada backtest do Strategy Studio, cada fold de walk-forward e cada combinação do otimizador de parâmetros SHALL ser um trial da família `exploratory:studio:<strategy>:<symbol>:<timeframe>`. A resposta SHALL mostrar o tamanho da pesquisa e o Deflated Sharpe. As janelas "out of sample" do Studio podem ser repetidas, por isso SHALL ser registadas como `validation` e nunca como `holdout`.

#### Scenario: Grid search

- **GIVEN** uma grelha de 3 combinações no otimizador
- **WHEN** a otimização corre
- **THEN** o ledger tem 3 trials `origin=optimizer`, mais as corridas finais do vencedor
- **AND** a resposta mostra `Trials In Family` e o Deflated Sharpe

#### Scenario: Ledger unavailable in the Studio

- **GIVEN** o ledger não pode ser escrito
- **WHEN** um backtest do Studio é pedido
- **THEN** a API responde 503 e não devolve métricas

### Requirement: Selection criteria in the verdict

O veredicto do `QuantEvaluator` SHALL incluir P7 (Deflated Sharpe ≥ 0,95) e P8 (PBO ≤ 0,20), calculados apenas a partir do ledger. Sem ledger, ambos SHALL ser `NOT_RUN`. Sem dados suficientes, ambos SHALL ser `INSUFFICIENT_EVIDENCE`. Em qualquer destes casos, `quantitatively_validated` é falso.

#### Scenario: Evaluator without ledger

- **GIVEN** um `QuantEvaluator` criado sem ledger
- **WHEN** o veredicto é calculado
- **THEN** P7 e P8 são `NOT_RUN`
- **AND** `quantitatively_validated` é falso

### Requirement: Evaporation report

O sistema SHALL produzir, por família, a curva do melhor Sharpe in-sample contra o limiar de deflação em função do número de trials.

#### Scenario: Search outruns discoveries

- **GIVEN** uma família em que o limiar de deflação ultrapassa o melhor Sharpe
- **WHEN** o relatório é gerado
- **THEN** a família é marcada `search_exhausted`
- **AND** o relatório recomenda parar a pesquisa e não a alargar
