# Spec Delta

## ADDED Requirements

### Requirement: Setup-specific quality

Cada setup isolado (triângulo, martelo) SHALL ser pontuado pelas suas próprias características estruturais. Confluência PO3/BOS/FVG MAY somar bónus limitado e MUST NOT ser necessária para atingir o gate do setup.

#### Scenario: Clean triangle without confluence

- **GIVEN** um triângulo comprimido, com toques múltiplos e breakout confirmado de 0,5 ATR, sem PO3/BOS/FVG
- **WHEN** o `day_trader` com `setup_filter=triangle` o avalia
- **THEN** a qualidade ultrapassa o gate do setup
- **AND** os componentes ficam no contexto da proposta.

### Requirement: Single quality gate

Quando uma proposta tem gate de setup, esse gate SHALL ser a única regra de qualidade aplicada pelo agente, orquestrador e prefiltros dos modelos. Uma proposta omitida por um modelo SHALL registar a razão no verdict.

#### Scenario: Setup gate passed but below model prefilter

- **GIVEN** uma proposta com `setup_gate_passed` e qualidade inferior ao `min_quality` do Jev
- **WHEN** o Jev é chamado
- **THEN** o Jev avalia a proposta em vez de devolver `below_min_quality`.

### Requirement: Structural hammer

O martelo SHALL exigir sweep de um mínimo anterior com reclaim e confirmação por fecho acima do máximo do martelo na barra seguinte, sem usar barras futuras.

#### Scenario: Hammer without sweep

- **GIVEN** um martelo cujo mínimo não ultrapassa o mínimo anterior
- **WHEN** o detector corre
- **THEN** não é gerado setup.

### Requirement: Jev veto policy

O sistema SHALL suportar `jev_veto_policy` `absolute` (omissão) e `confidence_gated`. Em `confidence_gated`, um reject com `reject_probability` < 0,50 MUST NOT vetar; entre 0,50 e 0,70 SHALL abster; ≥ 0,70 SHALL rejeitar. Uma divergência forte do DeepSeek SHALL ser classificada `manual_review` sem execução.

#### Scenario: Low-confidence reject

- **GIVEN** `confidence_gated` e um reject do Jev com `reject_probability` 0,35
- **WHEN** a política é aplicada
- **THEN** a proposta segue com recomendação `reduce` e `veto_class=override_low_confidence`.

### Requirement: Decision trace and paired arms

O replay SHALL guardar um trace por proposta com sinais do Jev, opinião do DeepSeek, gate e etapa final. O relatório SHALL simular o resultado contrafactual de cada proposta e comparar os braços determinístico, Jev e Jev+DeepSeek sobre as mesmas propostas e custos.

#### Scenario: Rejected proposal would have won

- **GIVEN** uma proposta rejeitada pelo Jev cujo alvo seria atingido antes do stop
- **WHEN** o payload é construído
- **THEN** o trace mostra `counterfactual.exit_reason=target` e R líquido positivo
- **AND** o braço determinístico inclui esse trade e o braço Jev não.
