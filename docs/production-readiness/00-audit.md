# 00 — Auditoria de Produção (baseline)

**Data:** 26 de novembro de 2026
**Repositório:** `Vibe-Trading v2`
**Commit de referência:** `c8d98b9` + alterações locais não commitadas (multi-agent, Jev learning, padrões de chart, replay pipeline)
**Brief aplicado:** `VIBE_TRADING_MASTER_PROMPT_OPENSPEC_V2.md` (v2.1)
**Idioma:** português de Angola; identificadores e contratos em inglês.

> Este documento é um mapa de evidências, não uma declaração de que o sistema está lucrativo ou pronto para capital real. Cada estado abaixo é classificado pelo que foi possível reproduzir nesta sessão. Onde não houve execução, o estado é `NOT_RUN`, nunca `PASS`.

---

## 1. Método e limitações

- Inventário feito por leitura de ficheiros e símbolos reais, `git status`, `openspec list` e `openspec validate`.
- Baseline de testes lançada com `python -m pytest backend/tests -q` (resultado registado na secção 8).
- Não foram enviadas ordens, nem Live nem Demo. Não foram usadas credenciais Live.
- Não foram chamados providers pagos (OpenRouter/Jev/DeepSeek) nesta auditoria.
- O `docs/TRADEAGENT_ROADMAP.md` tem ~368 KB; foi consultado por pesquisa dirigida, não integralmente reproduzido.
- Valores de P&L em `docs/research/*.json` são resultados de replay read-only, não previsão nem evidência de produção.

---

## 2. Inventário de componentes (confirmado no código)

| Camada | Ficheiros/símbolos confirmados | Observação |
|---|---|---|
| Runtime | `backend/app.py`, `backend/app_bootstrap.py`, `backend/services/engine.py` | Runtime FastAPI + loop de scan |
| Dados | `backend/services/market_data.py`, `backend/adapters/ctrader.py`, `backend/ctrader_client.py`, `backend/services/market_bar_validation.py` | cTrader read/write; cache e validação |
| Features | `backend/agents/features.py`, `backend/smc_features.py` | ICT + padrões clássicos |
| Agentes | `backend/agents/{scalper,day_trader,swing,base,snapshot,runtime}.py` | 3 agentes determinísticos |
| Inteligência | `backend/agents/{jev,jev_llm,llm_analyst,orchestrator}.py` | Jev determinístico + Decisions API + DeepSeek |
| Risco | `backend/agents/risk_gate.py`, `backend/services/{risk_engine,quantity_rules}.py` | Gate global + risco por ordem |
| Execução | `backend/services/{execution_engine,reconciler,position_truth,protection_safety}.py`, `backend/agents/execution_bridge.py` | Paper/cTrader, reserva de submissão, reconciliação |
| Persistência | `backend/storage/db.py`, `repositories.py`, `agent_repositories.py`, `backend/agents/jev_db.py` | SQLite ledger + PostgreSQL Jev |
| Replay | `backend/agents/{pipeline_replay,walk_forward,replay}.py`, `scripts/backtest_multi_agent_pipeline.py` | Replay por símbolo |
| Calibração | `backend/services/{confidence_calibration,confidence_thresholds,confluence_replay,confluence_shadow}.py` | Estudos e gates existentes |
| Lifecycle | `backend/services/{strategy_lifecycle,strategy_policy,strategy_sandbox}.py` | `draft→backtested→validated→paper→eligible` |
| Studio | `backend/{studio_tasks,studio_llm,studio_backtests,programmer_agent,backtesting_agent}.py` | Build & Test separado |
| API/UI | `backend/api/router.py`, `frontend/src/components/AgentsPanel.tsx`, `frontend/src/pages/{DashboardPage,SystemPage,BuildTestPage}.tsx` | Endpoints `/api/agents/*` e painéis |
| Testes | `backend/tests/` (109 ficheiros `.py`), `scripts/validate.py` | Agregador: pytest + build frontend |

---

## 3. Classificação de evidência (definições usadas)

| Etiqueta | Significado |
|---|---|
| `VERIFIED` | Comportamento reproduzido nesta sessão ou teste executado com resultado observado. |
| `PARTIAL` | Componente existe, mas falta um requisito material do brief. |
| `MISSING` | Não existe implementação localizável. |
| `CONFLICTING` | Código e requisito divergem; exige correção, não legitimação. |
| `BLOCKED_EXTERNAL` | Depende de autorização, conta, rede ou provider não disponível nesta sessão. |
| `NOT_APPLICABLE` | Fora do âmbito do repositório. |

### 3.1 Etiquetas de proveniência (brief §22.1)

O brief exige uma segunda classificação, sobre a **origem** da evidência, e admite múltiplas etiquetas. Não é equivalente à classificação de estado acima.

| Etiqueta | Significado |
|---|---|
| `DOCUMENTED` | Afirmado em documentação/roadmap, sem reprodução nesta sessão. |
| `MOCK_VERIFIED` | Teste com doubles/fakes; não prova integração real. |
| `HISTORICAL_BROKER_READ_ONLY` | Observação histórica read-only contra broker, em data/commit anterior. |
| `DEMO_FIELD_VERIFIED` | Verificação de campo em cTrader Demo, registada com data/conta. |
| `EXACT_HEAD_CI_VERIFIED` | CI verde num SHA exato, com artefacto. |
| `CURRENTLY_REPRODUCED` | Reproduzido nesta sessão, com comando e resultado. |
| `BLOCKED` | Depende de autorização/conta/provider/rede indisponível. |

Regra: `DOCUMENTED` + `HISTORICAL_BROKER_READ_ONLY` não somam `CURRENTLY_REPRODUCED`. Uma conclusão de PR passada não garante o código atual.

---

## 4. Matriz de requisitos → estado → evidência → delta → gate

| # | Requisito do brief | Estado | Evidência | Delta necessário | Gate |
|---|---|---|---|---|---|
| R1 | Auditoria, mapa de requisitos e baseline | `PARTIAL` | Este documento + `01-roadmap.md`; baseline na secção 8 | Manter atualizado por change | G0 |
| R2 | Market data point-in-time, `available_at`, sem leakage | `PARTIAL` | `market_data.py`, `market_bar_validation.py`; features usam barras fechadas, mas sem `available_at`/`definition_version` por feature | Contrato de snapshot/feature com causalidade explícita | G1/G2 |
| R3 | Estratégias versionadas e detectores causais | `PARTIAL` | `strategy_lifecycle.py`, `strategy_policy.py`; MULTI não tem manifesto composto versionado | Manifesto `strategy+model+policy` por versão | G1/G3 |
| R4 | Jev externo tipado separado do score local | `PARTIAL` | `jev_llm.py` usa `typesafe/jev-1.14` e `/alpha/decisions`; `jev.py` tem sigmoid local | Separar `local_score` de `jev_external`; contrato de perguntas versionado; smoke real com orçamento | G2/G3 |
| R5 | Analista qualitativo price-free, downgrade-only | `PARTIAL` | `llm_analyst.py` remove `_PRICE_KEYS` recursivamente; `AGENT_ANALYST_ENABLED=0` | Política versionada com abstention/veto advisory explícitos; truth table testada | G1/G2 |
| R6 | Risk Gate único, sizing correto, sem fator duplicado | `PARTIAL` | `risk_gate.py` + `risk_engine.py` + `quantity_rules.py`; `pipeline_replay` aplica `final_risk` | Reserva atómica, unidades por instrumento, teste de monotonicidade e fator único | G1/G2 |
| R7 | Exposição, correlação, reservas e concorrência | `PARTIAL` | `risk_gate._current_exposure`, grupos estáticos; sem reserva atómica por conta/símbolo | Reserva `reserve/release/settle` idempotente + testes concorrentes | G1/G5 |
| R8 | Execução cTrader: idempotência, proteção, recovery | `PARTIAL` | `execution_engine.py` tem `submission_reserved`, reconciliação e bloqueio de exposição não rastreada | Contract tests contra SDK real; outbox de intenção; fencing single-writer | G1/G2/G4 |
| R9 | Persistência durável de outcomes e outbox | `PARTIAL` | `jev_db.py` grava em PostgreSQL com fallback em memória; sem outbox SQLite→Postgres | Outbox durável, dedup, maturação, retenção | G1/G5 |
| R10 | Calibração e aprendizagem sem auto-promoção | `MISSING` | Não há calibração do score local; `recent_expectancy` é feature, não treino | Protocolo de calibração (Brier/reliability), versão e holdout | G3 |
| R11 | Replay global de carteira, multi-símbolo | `MISSING` | `replay_pipeline_walk_forward(symbol, ...)` é por símbolo; `scripts/backtest_multi_agent_pipeline.py` itera símbolos separadamente | Event queue global cronológica, reservas e equity mark-to-market | G3 |
| R12 | Ablation Jev/DeepSeek/Qwen e custos | `MISSING` | Não existe harness de ablation nem grupos A–G | Harness de ablation com mesmos snapshots e custos | G3 |
| R13 | Protocolo quantitativo pré-registado e holdout | `MISSING` | Não há `docs/production-readiness` antes desta auditoria | `02-quant-protocol.md` + execução | G3 |
| R14 | Studio sandbox real (OS isolation) | `PARTIAL` | `strategy_sandbox.py` valida AST e corre subprocesso; não há container/OS isolation confirmado | Sandbox com limites de SO ou bloquear execução arbitrária | G1/G5 |
| R15 | Observabilidade, alertas, runbooks | `PARTIAL` | `latency_observability.py`, `protection_health.py`, `reconciliation_health.py`; sem alertas multi-agent nem runbooks completos | Métricas por agente/modelo, alertas acionáveis, runbooks | G5 |
| R16 | Auth/RBAC obrigatórios para mutações | `CONFLICTING` | `router.py:_require_agent_mutation_key` fica dormente se `TRADEAGENT_API_KEY` estiver vazio | Falhar fechado em produção; RBAC mínimo | G5 |
| R17 | Validação Demo/shadow com posição natural | `BLOCKED_EXTERNAL` | Tasks 9.3/9.4 abertas na change existente; sem autorização explícita nesta sessão | Executar apenas com autorização do operador | G4 |
| R18 | Dossier GO_LIVE e release desarmada | `MISSING` | Não existe `GO_LIVE_REPORT.md` | Criar após gates | G6 |
| R19 | Preservar single-strategy e Alpaca | `VERIFIED` | `multi_agent_enabled=False` por omissão; `strategy=multi_agent` opt-in; suite de regressão passou (1021/1021) | Regressão contínua | G1 |
| R20 | Defaults seguros (`AGENT_MULTI_ENABLED=0`, analyst off) | `VERIFIED` | `backend/.env.example`, `models.py` | Não alterar defaults para Live | G0/G5 |

---

## 5. Discrepâncias do brief (GAP-01…GAP-12) — veredicto

| ID | Veredicto | Nota de auditoria |
|---|---|---|
| GAP-01 | `CONFIRMED` | `jev.py` (sigmoid local) e `jev_llm.py` (modelo externo) partilham o nome “Jev”. Separar contratos e rótulos. |
| GAP-02 | `CONFIRMED` | Analista desligado; composição atual não tem veto advisory explícito nem abstention formal. |
| GAP-03 | `PARTIAL` | `pipeline_replay` aplica `final_risk` uma vez; falta provar que o bridge não reaplica o multiplicador. |
| GAP-04 | `CONFIRMED` | Replay é por símbolo; não há timeline global nem carteira concorrente. |
| GAP-05 | `CONFIRMED` | 17 trades no total; amostra insuficiente para aprovação. `--loss-streak-limit 0` e `--jev-min-probability 0.40` são configuração de research. |
| GAP-06 | `CONFIRMED` | `JEV_LEARNING_MIN_PROBABILITY=0.40` e cold-start existem; são atalho operacional, não calibração. |
| GAP-07 | `CONFIRMED` | `jev_db.py` tem fallback em memória; não é durabilidade. Falta outbox. |
| GAP-08 | `CONFIRMED` | Guard `x-api-key` dormente quando a variável está vazia. |
| GAP-09 | `PARTIAL` | Caps de trades/dia e orçamento de risco coexistem; semântica de reserva/consumo não está totalmente especificada. |
| GAP-10 | `VERIFIED` | Suite completa executada: 1021 passed, 0 failed, 0 errors; ver secção 8 e `tests-evidence.md`. |
| GAP-11 | `CONFIRMED` | O brief corrige a narrativa: preço atual conhecido é válido; o que importa é `available_at`. O código remove preços do analista por política, não por leakage. |
| GAP-12 | `CONFIRMED` | Rotas/arm Live existem; elegibilidade quantitativa e operacional não está demonstrada. |

---

## 6. Riscos priorizados

### P0 (bloqueiam produção/Live)
1. **Replay não é carteira:** resultados por símbolo não provam edge de portfólio nem concorrência de reservas.
2. **Sem reserva atómica de risco:** duas propostas simultâneas podem exceder o orçamento global.
3. **Auth dormente:** mutações de agente ficam sem autenticação se a chave não estiver configurada.
4. **Sem outbox/dedup de outcomes:** perda de outcomes ou duplicação contamina `recent_expectancy`.
5. **Amostra insuficiente:** 17 trades não sustentam aprovação quantitativa (G3).

### P1 (bloqueiam “pronto para produção”)
6. **Jev local/externo não separados** e sem calibração; probabilidade não é P(win).
7. **Analista sem política versionada** de abstention/veto advisory.
8. **Sem manifesto composto** `strategy+model+policy` para MULTI.
9. **Sem alertas/runbooks** específicos de multi-agent e modelo.
10. **Sandbox sem isolamento de SO** confirmado.

### P2 (qualidade e operação)
11. UI não distingue claramente score heurístico de probabilidade calibrada.
12. `docs/TRADEAGENT_ROADMAP.md` é a fonte canónica e está grande; o dossier deve referenciá-lo, não duplicá-lo.
13. `DOCUMENTACAO_MULTI_AGENTE.md` descreve o estado de 26/nov; precisa de data/commit e de não ser lido como evidência de testes.

---

## 7. Dependências externas e blockers

| Dependência | Estado | Blocker |
|---|---|---|
| cTrader Demo (read-only) | Disponível em sessões anteriores | Precisa de autorização explícita para E2E Demo (9.4) |
| cTrader Live | Não usado | Autorização humana separada (G6) |
| PostgreSQL Aiven | `DATABASE_URL` configurado localmente | Validar TLS, migrations e disponibilidade com autorização |
| OpenRouter Jev | Contrato documentado | Smoke real com orçamento aprovado |
| DeepSeek | Contrato documentado | Smoke real com orçamento aprovado |
| Qwen challenger | Não integrado | Change futura de ablation |

---

## 8. Baseline de testes

| Comando | Estado | Resultado |
|---|---|---|
| `python -m pytest backend/tests -q --durations=10` | `PASS` | 1021 passed, 0 failed, 0 errors; 1 aviso pré-existente (pandas DeprecationWarning em test_agent_w1.py, não é falha) |
| `python scripts/validate.py` | `NOT_RUN` | Agregador pytest + build frontend |
| `python -m ruff check .` | `BLOCKED` | `No module named ruff` (dev deps não instaladas) |
| `npm --prefix frontend run build` | `NOT_RUN` | — |
| `openspec validate <12 changes> --strict` | `VERIFIED` | 12/12 válidas |
| `openspec validate add-multi-agent-trading --strict` | `VERIFIED` | “Change 'add-multi-agent-trading' is valid” |
| `openspec --version` | `VERIFIED` | `1.16.1` |

> Regra: nenhum item é marcado `PASS` sem comando, resultado e data. `NOT_RUN` não é falha, mas também não é evidência.

---

## 9. Matriz de evidência exigida pelo brief (§22.1)

Formato: `roadmap phase/item → current file/symbol → existing spec/change → reported evidence → current reproduction → missing delta → gate`. A coluna “reported” é histórica; não é reprodução atual.

| Roadmap item | Ficheiro/símbolo | Spec/change | Evidência reportada | Reprodução atual | Delta em falta | Gate |
|---|---|---|---|---|---|---|
| 2.9 identidade/idempotência | `execution_engine.py`, `broker_ledger.py` | `add-multi-agent-trading`; `harden-ctrader-execution` | Incidente de colisão de ID local (roadmap) | `DOCUMENTED` + inspeção de código | Sufixo durável de 80 bits, identidade broker-scoped, contract tests | G1 |
| 3.x fechos parciais/deals | `execution_engine.py`, `reconciler.py` | `harden-ctrader-execution`; `persist-outcomes-and-calibration` | Verificações Demo históricas (roadmap) | `DOCUMENTED`; testes `NOT_RUN` | Ingestão idempotente, residual quantity, custos/fees/swap | G1 |
| 4.2 sandbox | `strategy_sandbox.py` | `secure-research-and-promotion` | 100 KB, 30 s, 20k bars, 512 MB (roadmap) | `DOCUMENTED` + inspeção | Isolamento de SO ou bloqueio | G1/G5 |
| 5.3 threshold sufficiency | `confidence_calibration.py`, `confidence_thresholds.py` | `persist-outcomes-and-calibration`; `unify-replay-and-quant-evaluation` | 0/3 cells suficientes (roadmap, 6 Out 2026) | `DOCUMENTED`; screen `NOT_RUN` | Reexecutar screen read-only; não alterar 60% | G3 |
| 6.x event intelligence | `event_intelligence.py`, `/api/market/events/status` | `unify-replay-and-quant-evaluation` | Fontes não configuradas (roadmap) | `DOCUMENTED`; estado atual `NOT_RUN` | `not_configured`/stale explícitos; sem notícias inventadas | G3 |
| 9.3 paper | `runtime.py`, `engine.py` | `add-multi-agent-trading` (9.3); `validate-demo-shadow-and-production` | Bloqueada em 9 Nov (roadmap) | `BLOCKED` | Executar com autorização e evidência | G4 |
| 9.4 Demo | `adapters/ctrader.py`, `ctrader_client.py` | `add-multi-agent-trading` (9.4); `validate-demo-shadow-and-production` | Bloqueada em 9 Nov (roadmap) | `BLOCKED` | Posição natural + proteção + kill switch | G4 |
| Item 15 tracker não correspondido | `position_truth.py`, `reconciler.py` | `harden-ctrader-execution` | Tracker retido, P&L unverified (roadmap) | `DOCUMENTED` + inspeção | Teste explícito erro vs ausência vs deal | G1 |
| 10.x defaults MULTI | `domain/models.py` | `formalize-strategy-registry`; `harden-risk-and-portfolio` | Defaults documentados (roadmap) | `CURRENTLY_REPRODUCED` (leitura de `.env.example`) | Manifesto composto e versão | G1/G3 |
| 12.x replay | `pipeline_replay.py` | `unify-replay-and-quant-evaluation` | 17 trades, replay read-only (26 Nov) | `DOCUMENTED`; não reproduzido nesta sessão | Replay global, custos, holdout, ablation | G3 |
| 18.x fases 1–8 | `backend/tests/` | `audit-production-baseline` | Implementadas/verificadas historicamente | `VERIFIED`: 1021 passed, 0 failed, 0 errors | Evidência exact-head | G0 |

---

## 10. Integração dos seis documentos (§22.1)

| Documento | Caminho | Secções referidas | Divergência observada | Changes |
|---|---|---|---|---|
| `STRATEGY_LIFECYCLE.md` | `docs/STRATEGY_LIFECYCLE.md` | estados, SHA-256, gates, aprovação | Lifecycle existe; MULTI não tem manifesto composto | `formalize-strategy-registry`, `secure-research-and-promotion`, `go-live-eligibility-and-release` |
| `TRADEAGENT.md` | `docs/TRADEAGENT.md` | índice, stack, runtime vs research | Sem divergência material; é índice, não arquitectura | `audit-production-baseline` |
| `TRADEAGENT_ROADMAP.md` | `docs/TRADEAGENT_ROADMAP.md` | fases 0–3, 7–8, 10, 15, 18 | 9.3/9.4 bloqueadas; 17 trades; datas 7/9/26 Nov | todas; atualizar em Git, não duplicar |
| `CONFLUENCE_DECISION_REPLAY.md` | `docs/CONFLUENCE_DECISION_REPLAY.md` | dataset imutável, shadow vs original, gates | Gate 100/30 existe em `confluence_replay.py`; sem preços priced em 6.3 | `implement-model-intelligence-contracts`, `unify-replay-and-quant-evaluation` |
| `GENERATED_STRATEGY_SECURITY.md` | `docs/GENERATED_STRATEGY_SECURITY.md` | AST, subprocess, allowlist, limites | AST+subprocess existe; sem isolamento de SO | `secure-research-and-promotion` |
| `MULTI_AGENT_PLAN.md` | `docs/MULTI_AGENT_PLAN.md` | contratos, defaults, prioridades, rollback | Cabeçalho “Proposed” não representa secções posteriores implementadas | `formalize-strategy-registry`, `harden-risk-and-portfolio`, `implement-model-intelligence-contracts`, `persist-outcomes-and-calibration` |

**Divergências registadas (não corrigidas por invenção):**

- O brief refere `backend/strategies_generated/`; o diretório **não existe** neste repositório. Registado como ausência.
- `MULTI_AGENT_PLAN.md` tem ~79 KB e um cabeçalho “Proposed” que já não descreve todo o estado; as secções posteriores é que valem.
- Os 17 trades são insuficientes para os gates de lifecycle (≥30 development, ≥20 holdout, ≥10 alternate-regime; ≥20 paper) e para G3.
- `docs/TRADEAGENT_ROADMAP.md` é a fonte canónica; este dossier referencia e não duplica o histórico.

---

## 11. Cobertura dos cenários TA-01…TA-15 (§22.9)

| ID | Cenário (resumo) | Change/spec | Estado de cobertura |
|---|---|---|---|
| TA-01 | Ledger restaurado com ID local reutilizado | `harden-ctrader-execution`; `harden-risk-and-portfolio` | Parcial: identidade durável especificada; cenário explícito a testar no apply |
| TA-02 | Read falha; ausência sem deal | `harden-ctrader-execution`; `persist-outcomes-and-calibration` | Parcial: P&L unverified e retenção; teste explícito a adicionar |
| TA-03 | Dois brokers/contas com mesmo símbolo/ID | `persist-outcomes-and-calibration`; `harden-ctrader-execution` | Coberto: isolamento por ambiente/conta e account binding |
| TA-04 | Modelo/analista indisponível | `implement-model-intelligence-contracts` | Coberto: bloqueio de entradas dependentes; proteção continua |
| TA-05 | Dados insuficientes para threshold/confluence | `persist-outcomes-and-calibration`; `secure-research-and-promotion` | Coberto: `insufficient_evidence`, sem mutação |
| TA-06 | Shadow sem preço histórico | `unify-replay-and-quant-evaluation`; `implement-model-intelligence-contracts` | Parcial: missingness explícita; excluir de priced count |
| TA-07 | Source hash mudou | `formalize-strategy-registry` | Coberto: v2 nasce `draft`, sem herança |
| TA-08 | FLAT vs HOLD | `secure-research-and-promotion` | Coberto: HOLD não fecha; FLAT exige pathway |
| TA-09 | Sandbox ausente/limite excedido | `secure-research-and-promotion` | Coberto: rejeitar execução, sem fallback in-process |
| TA-10 | Agente desactivado por edge degradation | `implement-model-intelligence-contracts`; `persist-outcomes-and-calibration` | Parcial: shadow separado; política de requalificação a formalizar |
| TA-11 | Rollback com MULTI aberto | `validate-demo-shadow-and-production` | Coberto: 409/guard, sem flatten implícito |
| TA-12 | CI verde em SHA anterior | `audit-production-baseline` | Parcial: evidência histórica marcada; exact-head pendente |
| TA-13 | Modelo/policy muda durante inference | `implement-model-intelligence-contracts`; `harden-ctrader-execution` | Coberto: invalidar candidato; não reutilizar aprovação |
| TA-14 | Provider/replay sem custos/origem | `unify-replay-and-quant-evaluation` | Coberto: não aceitar como evidência; mostrar missingness |
| TA-15 | Supervisor deteta processo morto | `harden-operator-controls-and-observability` | Coberto: watchdog independente; reconcile antes de autorização |

**Regra de fecho:** o dossier G6 tem de mapear cada TA a um teste executado no SHA exato, com PASS/FAIL/BLOCKED. Cobertura documental não é PASS.

---

## 12. Conclusão

O repositório tem uma base funcional invulgarmente completa: agentes, Jev, analista, orchestrador, risk gate, execução cTrader, lifecycle, replay e UI já existem. O que falta não é “construir o sistema do zero”; é **fechar lacunas de causalidade, autorização financeira, durabilidade, avaliação quantitativa e governação de release**.

A classificação global é:

- **CODE_COMPLETE:** não. Existem lacunas P0/P1.
- **OPERATIONALLY_READY:** não. Falta auth fail-closed, alertas, runbooks e validação Demo.
- **QUANTITATIVAMENTE_VALIDATED:** não. 17 trades e replay por símbolo não chegam.
- **LIVE_ELIGIBLE:** não. Nenhum gate G3–G6 satisfeito.

O caminho para “rentável” é um protocolo quantitativo honesto (ver `02-quant-protocol.md`), não baixar thresholds até aparecerem trades. A rentabilidade é uma hipótese a testar com custos, holdout e amostra; não é um resultado que se possa prometer.
