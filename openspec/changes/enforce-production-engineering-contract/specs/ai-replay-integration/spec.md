# Spec Delta

## Purpose

Pôr o Jev real e o analista DeepSeek/Qwen a correr dentro do replay de evidência com o mesmo contrato do runtime, de forma reproduzível, com custo controlado e com controlo de memorização. Hoje o backtest real corre só com `jev_mode="deterministic"` e o `GlobalReplayEngine` não tem nenhuma integração de IA.

## ADDED Requirements

### Requirement: Full pipeline inside global replay

O `GlobalReplayEngine` SHALL executar a mesma pipeline do runtime: agentes, score local, Jev, analista, orchestrator e Risk Gate. Usa os mesmos módulos de composição e os mesmos contratos de `ai-decision-contracts`. MUST NOT existir uma composição de IA específica do backtest.

#### Scenario: Same composition code path

- **GIVEN** um candidato idêntico no runtime e no replay
- **WHEN** as respostas do Jev e do analista são as mesmas
- **THEN** a ação final e o multiplicador são idênticos nos dois caminhos

#### Scenario: Mode recorded in report

- **GIVEN** um replay corrido no grupo de ablation F
- **WHEN** o relatório é gerado
- **THEN** o relatório indica o grupo, o modo de cada componente e os model IDs pinados

### Requirement: Point-in-time model inputs in replay

No replay, os inputs dos modelos SHALL ser construídos só com dados disponíveis em `available_at` da decisão, incluindo o histórico de outcomes e o calendário económico. A chamada MUST ser feita como se fosse no momento da decisão, sem conhecimento de barras posteriores.

#### Scenario: Future outcome excluded

- **GIVEN** uma decisão às 10:00 e um trade anterior que só fecha às 11:00
- **WHEN** o input do Jev é construído
- **THEN** esse trade não entra no histórico

### Requirement: Recorded model responses

Cada resposta de modelo usada em replay SHALL ser gravada numa cassette imutável, com chave de cache, model ID, versão do prompt ou do question set, resposta validada, custo e latência. Uma re-execução com a mesma versão composta MUST usar a cassette e não chamar o provider outra vez.

#### Scenario: Reproducible rerun

- **GIVEN** um replay F já executado e gravado
- **WHEN** é repetido no mesmo commit
- **THEN** os resultados são idênticos e não há nenhuma chamada de rede

#### Scenario: Version change invalidates cassette

- **GIVEN** uma cassette gravada com `analyst-prompt@2`
- **WHEN** o prompt passa a `analyst-prompt@3`
- **THEN** as entradas antigas não são usadas para a nova versão

### Requirement: Pre-run cost estimate and budget approval

Antes de um replay com chamadas reais, o sistema SHALL estimar o número de candidatos, chamadas, tokens e custo por grupo de ablation, e MUST exigir um budget aprovado pelo operador. Sem aprovação, os grupos com IA ficam `BLOCKED`, sem simulação nem substituição.

#### Scenario: Budget not approved

- **GIVEN** uma estimativa de custo para os grupos C–H sem aprovação
- **WHEN** o replay é pedido
- **THEN** os grupos C–H ficam `BLOCKED` com `AI_BUDGET_NOT_APPROVED`
- **AND** os grupos A e B correm normalmente

#### Scenario: Budget exceeded mid-run

- **GIVEN** um replay que atinge o budget aprovado a meio
- **WHEN** chega o candidato seguinte
- **THEN** o replay para esse grupo e reporta-o como incompleto, sem fallback silencioso

### Requirement: Memorization leakage control

O sistema SHALL correr uma variante de controlo com o símbolo anonimizado, as datas deslocadas e os preços normalizados para os grupos com LLM, e reportar a diferença face à variante normal. Uma diferença material MUST marcar o resultado de IA como `INSUFFICIENT_EVIDENCE` até haver confirmação por forward test.

#### Scenario: Model performs better with real identifiers

- **GIVEN** o grupo D com +0,15R na variante normal e −0,05R na variante anonimizada
- **WHEN** a ablation é avaliada
- **THEN** o valor incremental do DeepSeek é `INSUFFICIENT_EVIDENCE` com `POSSIBLE_MEMORIZATION`

### Requirement: Replay AI failure handling

No replay, timeouts, respostas inválidas e indisponibilidade SHALL seguir a política de fallback do ambiente research, com `fallback=true` registado por decisão. A taxa de fallback MUST ser reportada por grupo. Acima de 5%, o grupo é `INSUFFICIENT_EVIDENCE`.

#### Scenario: High fallback rate

- **GIVEN** um grupo C com 12% de decisões em fallback
- **WHEN** o relatório é gerado
- **THEN** o grupo C é `INSUFFICIENT_EVIDENCE` com `HIGH_FALLBACK_RATE`
