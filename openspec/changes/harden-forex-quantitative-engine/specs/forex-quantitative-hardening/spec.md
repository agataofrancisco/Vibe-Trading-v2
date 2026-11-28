# Spec Delta

## ADDED Requirements

### Requirement: FX audit and executable evidence

O sistema SHALL ligar cada achado VT-FX-001–010 a uma reprodução contra código real, requisito existente, teste e evidência versionada. SHALL NOT promover tarefas, estratégias ou gates por metadados declarados ou testes tautológicos.

#### Scenario: Missing or skipped evidence

- **GIVEN** um teste obrigatório ignorado ou sem log verificável
- **WHEN** a evidência é avaliada
- **THEN** o requisito fica NOT_RUN, BLOCKED ou INSUFFICIENT_EVIDENCE
- **AND** não é registado PASS nem autorizado Live.

### Requirement: Actual ablation activation

O avaliador SHALL configurar efectivamente os grupos A–H segundo o protocolo existente, com inputs e custos equivalentes, traces de invocação e ausência de componentes explicitamente reportada.

#### Scenario: Controlled provider changes a decision

- **GIVEN** uma oportunidade fixa e um provider de teste que rejeita uma proposta aprovada pelo baseline
- **WHEN** correm o grupo baseline e o grupo que inclui esse provider
- **THEN** apenas o segundo invoca o provider e aplica o contrato da decisão
- **AND** o relatório prova a diferença e H permanece shadow sem executar.

#### Scenario: Provider unavailable

- **GIVEN** um grupo que exige um componente indisponível
- **WHEN** a avaliação ocorre
- **THEN** o grupo fica NOT_RUN ou BLOCKED, sem disfarçar baseline como o grupo pretendido.

### Requirement: Causal timestamp windows

O motor SHALL usar janelas UTC comuns aos símbolos e timeframes, warmup separado, barras fechadas e features com available_at não posterior à decisão.

#### Scenario: Different timeframe indices

- **GIVEN** M15 e H4 com índices e coberturas diferentes
- **WHEN** uma janela de teste é construída
- **THEN** ambos respeitam os mesmos limites cronológicos
- **AND** nenhuma barra ainda em formação ou pivot não confirmado entra no snapshot
- **AND** acrescentar dados futuros não altera sinais já disponíveis.

### Requirement: Financial unit correctness

O sistema SHALL distinguir R, percentagem, moeda da conta, pips, bps, lotes, unidades de protocolo e margem. SHALL calcular drawdown percentual pela equity marcada a mercado e tratar métricas ausentes ou não finitas como evidência insuficiente.

#### Scenario: R is not percent

- **GIVEN** uma carteira com drawdown em R diferente do drawdown percentual
- **WHEN** se verifica um limite percentual
- **THEN** apenas max_drawdown_pct é comparado com a tolerância
- **AND** se a métrica faltar o critério não passa.

### Requirement: Shared broker reality constraints

Replay e runtime SHALL usar contratos comuns de validação de quantidade, volume, preço executável, custos, moeda, margem e risco. SHALL NOT simular volumes impossíveis como executáveis.

#### Scenario: Minimum lot exceeds budget

- **GIVEN** equity de 10 USD e limite de risco de 0,10 USD, com perda de 2 USD no volume mínimo hipotético
- **WHEN** o sizing é executado
- **THEN** a ordem é rejeitada por volume/risco
- **AND** não se arredonda a quantidade para cima.

#### Scenario: Next quote changes risk

- **GIVEN** uma proposta e um próximo preço executável diferente
- **WHEN** o preenchimento é avaliado
- **THEN** risco, margem, custos e RR líquido são recalculados
- **AND** a ordem é reduzida ou rejeitada se exceder limites.

#### Scenario: Bid ask and rollover

- **GIVEN** preços bid/ask, comissão e swap aplicável
- **WHEN** a posição é simulada
- **THEN** o lado executável correcto é usado e spread não é contado duas vezes
- **AND** OHLC-only é explicitamente marcado como aproximação.

### Requirement: Persistent setup lifecycle

O sistema SHALL distinguir Pattern, Setup, Signal, OrderIntent e Position, com identidade de setup persistente, expiração, invalidação e reentrada explícita.

#### Scenario: Same setup on consecutive bars

- **GIVEN** um setup válido durante seis barras, incluindo restart e cooldown
- **WHEN** o motor avalia as barras
- **THEN** não cria múltiplas entradas para a mesma oportunidade
- **AND** uma reentrada exige regra versionada e novo evento autorizado.

### Requirement: Deterministic playbook coherence

Playbooks SHALL definir condições matemáticas, estado, inputs causais, regras de entrada, stop, target e invalidação, com fixtures independentes. A detecção SHALL preservar a correspondência entre tipo, força, nível e origem.

#### Scenario: Multiple conflicting patterns

- **GIVEN** dois padrões concorrentes com força e níveis distintos, e um PO3 sem match
- **WHEN** o playbook selecciona um setup
- **THEN** usa exclusivamente os atributos coerentes desse setup
- **AND** não adopta o anchor de PO3 não seleccionado.

#### Scenario: Crossover versus state

- **GIVEN** a média rápida já acima da lenta durante várias barras
- **WHEN** uma estratégia de crossover é executada
- **THEN** não cria novo cruzamento sem transição
- **AND** uma estratégia de estado direccional aplica a sua própria política de reentrada.

### Requirement: Heuristic and calibrated score separation

O motor SHALL distinguir score heurístico e probabilidade calibrada com label, horizonte e versão. SHALL NOT interpretar sigmoid de pesos manuais como probabilidade empiricamente demonstrada.

#### Scenario: No valid calibration

- **GIVEN** um score de 0,8 sem evidência OOS de calibração
- **WHEN** a oportunidade é avaliada
- **THEN** o valor é rotulado heurístico
- **AND** não é usado como probabilidade validada para sizing ou promoção.

### Requirement: Portfolio accounting and reservations

O motor SHALL manter equity MTM durante toda a avaliação, reservas concorrentes, exposição agregada e estado de ordens coerente. A selecção de eventos simultâneos SHALL seguir política determinística explícita.

#### Scenario: Unrealized loss triggers gate

- **GIVEN** posição aberta com perda não realizada que ultrapassa o limite de drawdown
- **WHEN** se avalia nova entrada
- **THEN** o gate usa equity actual e bloqueia nova exposição
- **AND** permite gestão segura de risco existente.

#### Scenario: Concurrent intents and uncertain ack

- **GIVEN** duas intenções concorrentes e um timeout de ACK
- **WHEN** o motor reserva risco e reconcilia
- **THEN** o orçamento agregado não é excedido
- **AND** uma exposição incerta não é libertada nem reenviada cegamente.

### Requirement: Account-bound execution safety

O dispatch SHALL verificar conta, ambiente, autorização, validade da reserva e estado do broker imediatamente antes de novas entradas. SHALL falhar fechado em estado desconhecido, preservar reconciliação e protecção e não confundir Demo com Live.

#### Scenario: Account changes after inference

- **GIVEN** uma ordem autorizada para a conta Demo A
- **WHEN** a conta muda para B antes do dispatch
- **THEN** a ordem original é rejeitada e registada
- **AND** não é encaminhada para B sem nova autorização independente.

### Requirement: Statistical validation and holdout governance

O avaliador SHALL cumprir Q1–Q12 e protocolo quantitativo existentes, com purge/embargo baseado nos intervalos reais dos labels, holdout intocado, trials completos, custos realistas e incerteza estatística. SHALL NOT optimizar no holdout nem reduzir critérios para obter PASS.

#### Scenario: Long label overlaps folds

- **GIVEN** um label swing que atravessa o limite de treino/validação
- **WHEN** os folds são construídos
- **THEN** o label sobreposto é purgado e o embargo é justificado pela disponibilidade real.

#### Scenario: Positive raw return without edge

- **GIVEN** retorno histórico positivo mas amostra insuficiente, IC que inclui zero ou stress de custos falhado
- **WHEN** G3 é avaliado
- **THEN** não há promoção quantitativa
- **AND** resultados negativos ou inconclusivos são preservados.

### Requirement: Runtime replay parity and AI governance

Replay e runtime SHALL usar as mesmas regras determinísticas para inputs e configuração equivalentes. IA SHALL permanecer opcional, com outputs estruturados, cassettes, timeouts, budget e fallback explícito, sem alterar preços ou contornar gates.

#### Scenario: Equivalent snapshot

- **GIVEN** o mesmo snapshot causal, relógio, estado de carteira e policy version
- **WHEN** replay e runtime avaliam o sinal
- **THEN** produzem a mesma decisão determinística e reason codes
- **AND** diferenças de execução são explicadas pelos adaptadores.

#### Scenario: AI cannot override risk

- **GIVEN** uma proposta rejeitada pelo Risk Gate e uma recomendação de IA positiva
- **WHEN** o sistema avalia a autorização final
- **THEN** nenhuma nova ordem é autorizada.

### Requirement: Existing gates remain authoritative

A change SHALL reutilizar G0–G6, o evidence registry e os controlos existentes. SHALL NOT criar um caminho alternativo de aprovação Live nem activar capital real.

#### Scenario: Earlier gate blocked

- **GIVEN** G0 FAIL ou evidência quantitativa G3 insuficiente
- **WHEN** a elegibilidade Live é avaliada
- **THEN** as etapas dependentes ficam bloqueadas
- **AND** nenhuma tarefa concluída nesta change substitui a aprovação humana final.
