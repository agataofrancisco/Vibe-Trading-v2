# Design

## Context

O Vibe-Trading v2 tem uma pipeline multi-agente funcional:

```
agentes → Jev → Orchestrator → Risk Gate → execução cTrader
```

Tem também 12 changes de production readiness com código parcial. A evidência quantitativa real é negativa: expectancy −0,328R e PF 0,63 em 26 trades. A auditoria mostrou um padrão: requisitos corretos no papel, implementações que os contornam (placeholder P6, backtest fora do replay global) e tarefas dadas como concluídas pela existência do código.

Esta change não acrescenta funcionalidades de trading. Acrescenta **rigidez verificável**: contratos exatos, testes adversariais com resultados esperados e gates que não passam sem evidência.

## Goals / Non-Goals

**Goals**

- Tornar impossível marcar um requisito crítico como concluído sem um comando, um commit/snapshot e um artefacto reproduzíveis.
- Especificar estratégias e contratos de IA ao nível de fórmulas, estados, schemas e limites, para reduzir ao mínimo a margem de interpretação.
- Garantir que o protocolo G3 reprova quando a evidência é insuficiente, e não só quando é negativa.
- Corrigir os defeitos P0 identificados antes de qualquer nova avaliação G3.

**Non-Goals**

- Melhorar a rentabilidade por ajuste de parâmetros. Isso é research posterior, sob o protocolo.
- Ativar Live, armar contas ou usar capital real.
- Criar uma segunda arquitetura, uma segunda máquina de lifecycle ou uma segunda autoridade de risco.

## Decisions

### D1. Precedência do contrato

O `engineering-contract` tem precedência sobre `AGENTS.md`, `CLAUDE.md`, o brief v2.1 e as restantes changes, sempre que haja conflito sobre critérios de conclusão ou evidência. Não altera a arquitetura definida nessas fontes: altera só o que conta como "feito".

### D2. Registo de evidência como fonte de verdade

Cria-se `backend/evidence/registry.py`, que grava em `docs/production-readiness/evidence/*.jsonl` registos imutáveis com estes campos:

```json
{
  "evidence_id": "EV-<sha256[:12]>",
  "requirement_ref": "<change>/<capability>#<requirement>",
  "test_ids": ["T004"],
  "command": "python -m pytest backend/tests/adversarial/test_t004.py -q",
  "commit": "<sha>",
  "dirty_snapshot_sha256": "<sha|null>",
  "environment": {"python": "3.12.x", "os": "win32", "packages_lock_sha256": "<sha>"},
  "started_at": "...",
  "finished_at": "...",
  "status": "PASS|FAIL|NOT_RUN|BLOCKED|INSUFFICIENT_EVIDENCE",
  "artifact_paths": ["..."],
  "artifact_sha256": {"...": "..."},
  "blocker": null
}
```

O `tests-evidence.md` e os dossiers de gate passam a ser gerados por `scripts/build_evidence_report.py`. Uma checkbox `[x]` em `tasks.md` sem `evidence_id` válido para o commit atual é uma violação (`scripts/check_task_evidence.py`).

*Alternativa rejeitada:* continuar a editar o `tests-evidence.md` à mão. Foi assim que surgiram tabelas "PASS" sem artefacto.

### D3. Parâmetros como hipóteses versionadas

Cada parâmetro de estratégia vive num `StrategyParameterSet` versionado (`strategy_id`, `version`, `params`, `rationale`, `registered_at`, `frozen_before_holdout: bool`). Os valores iniciais da spec (por exemplo `sweep_min_penetration = 0.1 × ATR`) são **hipóteses de investigação**, não afirmações de rentabilidade. Alterar um parâmetro gera uma nova versão e invalida a evidência associada (ver `formalize-strategy-registry`).

### D4. Truth table única de composição IA

O `ai-decision-contracts` fixa uma única tabela de composição monotónica. A política ativa por defeito é **downgrade-only**: a IA pode reduzir ou abster-se, nunca aumentar. Qualquer política experimental (por exemplo, veto conservador) é uma versão de política separada, só em shadow.

| Local | Jev | Analyst | Ação final | Multiplicador |
|---|---|---|---|---|
| reject | * | * | reject | 0 |
| approve | retain / timeout* | RETAIN / timeout* | approve | 1,0 |
| approve | reduce | RETAIN / REDUCE | reduce | 0,5 |
| approve | retain | REDUCE | reduce | 0,5 |
| approve | abstain | * | abstain | 0 |
| approve | * | ABSTAIN / REJECT_ADVISORY | abstain | 0 |
| reduce | retain / reduce | RETAIN / REDUCE | reduce | 0,5 |
| reduce | abstain | * | abstain | 0 |
| * | invalid | * | conforme política de fallback (D5) | ≤ local |

\* Timeout ou indisponibilidade só equivalem a "retain" se a variante determinística de fallback tiver aprovação independente para o ambiente. Caso contrário, resultam em `abstain` para novas entradas.

O multiplicador final é sempre `min(local, jev, analyst, risk_gate)` e cada fator é aplicado uma única vez.

### D5. Fallback autorizado por ambiente

| Ambiente | Modelo indisponível / inválido |
|---|---|
| research / replay | fallback determinístico explícito, marcado `fallback=true` no registo |
| paper / Demo | fallback determinístico auditado, com contador e alerta |
| Live | bloquear novas entradas dependentes de IA, salvo se a variante determinística pura estiver aprovada em G3/G6 para essa versão composta |

A substituição silenciosa é proibida em todos os ambientes.

### D6. Fórmulas estatísticas fixadas

Para que dois agentes produzam o mesmo veredicto, fixam-se estas fórmulas:

- **Expectancy líquida:** `E = mean(net_R)`, com custos de trading e de IA imputados por trade.
- **Block bootstrap:** stationary bootstrap (Politis & Romano), comprimento médio de bloco `L = ceil(n^(1/3))`, 10 000 reamostragens, seed fixa e registada. Reporta-se o IC 95% de `E` e de PF.
- **Monte Carlo de drawdown:** 10 000 permutações em blocos da sequência de `net_R`, com sizing real (1% de equity e volume mínimo do broker). Reporta-se p50/p95/p99 do max drawdown e a probabilidade de ruína, definida como equity abaixo do volume mínimo executável.
- **Deflated Sharpe Ratio** (Bailey & López de Prado, 2014), com `N` = número total de variantes testadas no search budget, contado pelo registo de experiências e não declarado à mão.
- **PBO:** Combinatorially Symmetric Cross-Validation com `S = 16` partições.
- **Purge/embargo:** purge igual ao horizonte máximo do label; embargo igual a 1% das barras do fold, com mínimo de 1 dia de trading.

### D7. Backtest de evidência único

Só o `GlobalReplayEngine` produz evidência G3. O `pipeline_replay` mantém-se para diagnóstico rápido e testes de paridade. O `run_backtest_real.py` é migrado. Se os dois motores divergirem na mesma janela e configuração, a divergência é um defeito a explicar e não uma escolha.

### D8. IA no replay através de cassettes

O `GlobalReplayEngine` recebe os mesmos `JevDecisionProvider` e `ReasoningProvider` do runtime, envolvidos por um `RecordingProvider`:

1. A chave da cassette é o hash de (input normalizado + versão do question set ou do prompt + model ID pinado).
2. Se a chave existir na cassette, usa a resposta gravada, sem rede.
3. Se não existir, e só com budget aprovado, chama o provider, valida a resposta, grava-a e devolve-a.
4. Sem budget, devolve `BLOCKED`, e nunca fallback silencioso.

As cassettes ficam em `data/ai_cassettes/<model_id>/<version>/*.jsonl`, append-only e com hash no manifesto da experiência. Isto torna a ablation reproduzível e paga uma única vez por versão.

*Alternativa rejeitada:* chamar os providers em cada re-execução. É caro, não é reproduzível (as respostas variam) e impossibilita a auditoria.

### D9. Analytics de padrões como camada de medição

A `pattern-analytics` lê os registos de trades e decisões do replay e o conjunto de referência marcado à mão. Não toca no runtime. Os diagnósticos (`STOP_PLACEMENT_SUSPECT`, `NO_FAVORABLE_EXCURSION`, `AI_FALSE_REJECTION`, `REDUNDANT_CONFIRMERS`) geram hipóteses de nova versão no protocolo, nunca alterações automáticas.

## Traceability — pacote v3.0 → capabilities

O documento de diretrizes propõe um pacote de 19 ficheiros. Em vez de criar documentação paralela, cada ficheiro é mapeado para a capability ou change que o materializa.

| Ficheiro proposto | Materializado em |
|---|---|
| 00_MASTER_PROMPT | brief v2.1 + esta change |
| 01_NON_NEGOTIABLE_CONTRACT | `engineering-contract` |
| 02_REPOSITORY_AUDIT | `audit-production-baseline` |
| 03_MARKET_DATA_SPEC | `harden-market-data-and-time` + T001/T002/T019 |
| 04_QUANTITATIVE_FEATURE_SPEC | `market-feature-engine` (`add-multi-agent-trading`) + `strategy-playbook-contracts` |
| 05_STRATEGY_SPECIFICATIONS | `strategy-playbook-contracts` |
| 06_JEV_INTELLIGENCE_SPEC | `ai-decision-contracts` (endurece `implement-model-intelligence-contracts`) |
| 07_DEEPSEEK_REASONING_SPEC | `ai-decision-contracts` |
| 08_ORCHESTRATION_SPEC | `multi-agent-orchestration` + D4 |
| 09_RISK_MANAGEMENT_SPEC | `harden-risk-and-portfolio` + T003/T009/T012/T014 |
| 10_CTRADER_EXECUTION_SPEC | `harden-ctrader-execution` + T004/T005/T013 |
| 11_GLOBAL_REPLAY_SPEC | `unify-replay-and-quant-evaluation` + D7 + T010/T011/T020 |
| 12_QUANTITATIVE_VALIDATION | `statistical-edge-protocol` |
| 13_LEARNING_AND_CALIBRATION | `persist-outcomes-and-calibration` |
| 14_SECURITY_SPEC | `secure-research-and-promotion` + `harden-operator-controls-and-observability` |
| 15_ADVERSARIAL_TESTS | `adversarial-test-battery` |
| 16_PRODUCTION_READINESS | `production-gate-enforcement` + `validate-demo-shadow-and-production` |
| 17_OPENSPEC_EXECUTION_PLAN | `tasks.md` desta change + `01-roadmap.md` |
| 18_DEFINITION_OF_DONE | `engineering-contract` (Definition of Done) |

## Ordem de execução

1. **Wave 0 (bloqueante):** registo de evidência, verificador de tarefas e remediação P0. Nenhuma nova avaliação G3 corre antes.
2. **Wave 1:** bateria adversarial T001–T020 contra o código existente. As falhas tornam-se defeitos nas changes de origem.
3. **Wave 2:** contratos de estratégias (PO3, `trend_pullback` e `engulfing_reversal` primeiro) e contratos de IA.
4. **Wave 3:** protocolo estatístico completo sobre dados cTrader alargados (12–24 meses, se disponíveis).
5. **Wave 4:** gates automatizados e dossier G0–G3. G4–G6 continuam a depender do operador.

## Risks / Trade-offs

- **Mais lento.** A rigidez aumenta o custo de cada tarefa. É aceite: o custo de uma falsa aprovação com dinheiro real é maior.
- **A amostra pode nunca chegar.** Com o volume de trades atual, o protocolo pode ficar `INSUFFICIENT_EVIDENCE` durante muito tempo. É o resultado honesto, e o sistema continua útil em shadow.
- **DSR/PBO exigem um registo fiel de todas as variantes testadas.** Variantes testadas fora do registo invalidam o veredicto. Mitigação: o runner de experiências recusa correr sem `experiment_id`.
- **Custos de API de IA.** A ablation com Jev/DeepSeek/Qwen tem custo. O budget tem de ser aprovado pelo operador antes. Sem budget, os grupos C–H ficam `BLOCKED`, sem simulação.

## Migration

- O `quantitatively_validated` antigo é recalculado. Relatórios anteriores ficam marcados `superseded_by` e não são apagados.
- Os `tasks.md` das 12 changes são reconciliados: uma checkbox sem evidência volta a `[ ]`, com uma nota que aponta o código existente.
- Rollback: revert do commit. O registo de evidência é append-only e não é revertido.

## Open Questions

- Os thresholds G3 finais (expectancy mínima, limite inferior do IC, PF, DSR, PBO máximo) têm de ser aprovados pelo operador **antes** de se observar o holdout. Os valores iniciais em `statistical-edge-protocol` são propostas.
- A comissão real por lote na conta cTrader Demo ainda não está confirmada. Até estar, o cost stress usa os valores modelados e a evidência fica `INSUFFICIENT_EVIDENCE` (T017).
