# Tasks

Cada tarefa só é marcada `[x]` com `evidence_id` válido para o commit atual (`engineering-contract`). A ordem é obrigatória: as fases 1–2 não alteram comportamento e impedem a regressão antes das migrações.

## 1. Fluxo com agentes — retirado

Retirado por decisão do operador (28/11/2026): configurava ferramentas de desenvolvimento (Claude Code), não o código que corre na Railway. A capability `agent-development-workflow` saiu da change.

## 2. Architecture fitness gates

Decisão de implementação: os gates são testes pytest (AST), sem dependências novas. Correm no job de backend que o CI já tem e localmente com o mesmo comando, e cada falha diz como reparar.

- [ ] 2.1 *(feito; falta `evidence_id`)* Sem dependências novas: em vez do `import-linter` e de um detetor externo, os verificadores são AST e hashing próprios (`backend/tests/test_architecture_layers.py`, `scripts/code_budgets.py`).
- [ ] 2.2 *(feito; falta `evidence_id`)* Contratos de camadas, com zero violações hoje: módulos puros (domain, core, strategies, features, statistics) sem I/O, rede ou SDKs; `domain` só importa domain/config/core; agentes de decisão sem services/storage/adapters/api; SDKs de broker só atrás da fronteira; nada abaixo da API importa `backend.api`. As exceções (4 módulos *shell* de agentes e 4 de bootstrap/transporte) estão listadas com o motivo, numa lista que só encolhe. Validado com um ficheiro de teste que viola (import lazy incluído).
- [ ] 2.3 *(feito; falta `evidence_id`)* Orçamento de linhas: ficheiros novos ≤ 500, e os 30 existentes acima disso não podem crescer (`scripts/code_budgets_baseline.json`). `python scripts/code_budgets.py --update` só aperta.
- [ ] 2.4 *(feito; falta `evidence_id`)* Duplicação: blocos de 8 linhas significativas (sem imports, comentários, docstrings ou linhas só de parênteses). Os 395 blocos atuais ficam registados por hash, e qualquer bloco novo falha com as localizações. Validado com uma cópia de teste.
- [ ] 2.5 Guarda de relógio de parede: feita como teste (`backend/tests/test_wall_clock_guard.py`, AST) com `backend/tests/wall_clock_allowlist.txt` (39 ficheiros), que só pode encolher. Corre na suíte de testes do CI. Falta `evidence_id`.
- [ ] 2.6 *(feito)* Comando local: `python -m pytest backend/tests/test_architecture_layers.py backend/tests/test_code_budgets.py backend/tests/test_wall_clock_guard.py backend/tests/test_trial_ledger_guard.py`, que é determinístico, com repair hint em cada falha. Relatório rápido: `python scripts/code_budgets.py`.
- [ ] 2.7 *(feito)* Corre no job `backend-tests` do CI (`pytest backend/tests`), sem job novo.
- [ ] 2.8 *(feito; falta `evidence_id`)* Primeiro uso do gate: removida a duplicação interna de `backend/agents/snapshot.py` (os builders sync e async repetiam o pós-processamento, e foi essa cópia que escondeu o crash corrigido na fase 3). Agora partilham `_finish_snapshot`.
- [ ] 2.9 Duplicação mais relevante que fica registada para refatorar: `jev_llm.py` ↔ `llm_analyst.py` (68 blocos, clientes LLM), `protection_health.py` ↔ `reconciliation_health.py` (37) e `scripts/backtest_multi_agent_{ctrader,pipeline}.py` (79).

## 3. Relógio injetado e acesso causal (injected-clock-causal-access)

- [ ] 3.1 *(código e testes feitos; falta `evidence_id`)* Implementar `backend/core/clock.py` (`Clock`, `SystemClock`, `ReplayClock` monotónico, `FrozenClock`, UTC tz-aware), com testes de recuo e de timezone.
- [ ] 3.2 *(código e testes feitos; falta `evidence_id`)* Implementar `backend/core/market_data_gateway.py` (filtro `available_at <= clock.now()`, `FutureDataAccessError`). Testar barra futura, pivot não confirmado e prefix invariance.
- [ ] 3.3 *(feito; falta `evidence_id`)* Migrar `backend/agents/` para `Clock` injetado e regra única de barra fechada (`replay_pipeline` com `ReplayClock`, `pipeline_replay` delega em `closed_bars`, `snapshot` filtra barras em formação, `runtime` aceita `clock`). `agents/`, `core/` e `domain/` não leem o relógio (teste `test_decision_path_is_clean`).
- [ ] 3.4 *(feito; falta `evidence_id`)* `V2Engine(clock=...)` injeta o relógio, passa-o ao snapshot e passa aos agentes `now` = fecho da última barra de trigger (paridade com o replay). Marca posições com `forming_close`.
- [ ] 3.5 Migrar os restantes pacotes por lotes (`services/` 31, `storage/`, `api/`, `domain/`, `adapters/`, `evidence/`), um commit por lote, com a allowlist a diminuir em cada um.
- [ ] 3.6 Criar o registo de features causais para loops LLM e Strategy Studio. Escrever o teste adversarial do oráculo plantado (feature com o retorno de t+1 tem de ser recusada).
- [ ] 3.8 *(feito; falta `evidence_id`)* O caminho de estratégia única (`V2Engine._scan_item`) também ignora a barra em formação: a estratégia corre uma vez por barra **fechada**, marca posições e ordens ao preço mais recente, e usa o relógio do engine no freshness check. Decisão do operador em 28/11/2026. Prova: `test_engine_closed_bars.py` (com a breakout real: `no_trade` sobre a barra em formação, `long` sobre a barra fechada).
- [ ] 3.7 *(feito: `test_replay_determinism.py`, agentes reais; falta `evidence_id`)* Testar o replay determinístico: dois runs com a mesma configuração e seed dão output byte a byte idêntico.

## 4. Trial ledger (trial-ledger)

- [ ] 4.1 *(feito; falta `evidence_id`)* `backend/research/trial_ledger.py`: JSONL append-only com fsync, `trial_id` por hash, falha fechada (`LedgerUnavailableError`) e `evaluate_candidate` como único caminho com métricas. Testes: `test_trial_ledger.py`.
- [ ] 4.2 *(feito; falta `evidence_id`)* Famílias pré-registadas e `exploratory:*`, freeze único com braços, holdout de uso único por braço e cenário, invalidação. Testes: `test_trial_ledger.py`.
- [ ] 4.3 *(feito; falta `evidence_id`)* DSR, PSR e PBO (CSCV 16) em `backend/research/statistics.py`. `QuantEvaluator` regista folds, holdout e cost stress, congela os braços e acrescenta P7 e P8 ao veredicto (`NOT_RUN` sem ledger). Testes: `test_research_statistics.py`, `test_quant_evaluation_ledger.py`.
- [ ] 4.4 *(feito; falta `evidence_id`)* Guarda AST `test_trial_ledger_guard.py` (em vez de `import-linter`). Ligados: `run_backtest_real.py`, `run_backtest.py`, Strategy Studio (backtest, walk-forward, otimizador). Ficam como diagnóstico, numa lista que só encolhe: `scripts/backtest_multi_agent_{pipeline,ctrader}.py` e `scripts/replay_multi_agent_walk_forward.py` (a migrar na fase 5).
- [ ] 4.5 *(feito; falta `evidence_id`)* `scripts/research_ledger.py import-history`: 57 runs históricos em 7 famílias (`day_trader M15`: N = 29, DSR do melhor 0,426). Teste: `test_historical_import.py`.
- [ ] 4.6 *(feito; falta `evidence_id`)* Curva de evaporação e `search_exhausted` no `family_report`, e CLI `scripts/research_ledger.py report <família>`.
- [ ] 4.7 *(resolvido em 5.7)* O `QuantEvaluator` corria a replay **sem agentes**, por isso os 8 grupos de ablation dão resultados idênticos e 0 trades. P7 e P8 ficam `INSUFFICIENT_EVIDENCE` até isto ser corrigido. Depende da fase 5 (kernel único com o driver de agentes) e de `ai-replay-integration` (`enforce-production-engineering-contract`).

## 5. Kernel único de replay (single-replay-kernel)

- [ ] 5.1 *(feito; falta `evidence_id`)* Teste golden do kernel (`test_replay_determinism.py::test_kernel_golden_trades`, agentes reais, valores exatos de entrada, saída e net R) e ponto de entrada único `backend/agents/agent_replay.run_agent_replay`.
- [ ] 5.2 *(feito; falta `evidence_id`)* Legacy vs kernel em dados reais (XAUUSD, 3000 barras M15). Seis diferenças catalogadas e explicadas em `docs/production-readiness/replay-parity.md`: entrada no fecho do sinal (defeito do legacy), `JevStore` só no legacy (o live não o usa), estado inicial, uma posição de cada vez, cadência e rejeições do orchestrator.
- [ ] 5.3 *(feito; falta `evidence_id`)* `CostModel`, estado de carteira, `roll_day` e `daily_loss_pct` movidos para `backend/agents/replay_state.py`. A regra de barra fechada já está em `backend/core/` (fase 3). O kernel não importa nada do legacy.
- [ ] 5.4 *(feito; falta `evidence_id`)* `pipeline_replay.py` e os testes dele removidos, com as garantias portadas para `test_kernel_walk_forward.py`. `run_backtest_real.py` usa `run_agent_replay`, e `scripts/backtest_multi_agent_pipeline.py` usa `backend/research/kernel_walk_forward.py`, com ledger. `replay_pipeline.py` continua a ser o driver do kernel, não um motor à parte.
- [ ] 5.5 *(re-scoped)* `confluence_replay.py` não é um motor de eventos: avalia decisões já gravadas (cohort). Mantém-se como está, de acordo com `quant-replay-evaluation`. `walk_forward.py` e `replay.py` (agente isolado contra estratégia clássica) ficam como diagnóstico, na lista do guarda que só encolhe, porque o kernel ainda não corre estratégias clássicas.
- [ ] 5.6 *(feito; falta `evidence_id`)* `test_replay_runtime_parity.py`: com o mesmo snapshot e o mesmo `now`, o ciclo do runtime ao vivo escolhe a mesma proposta, ao mesmo preço, que o driver de replay.
- [ ] 5.7 *(feito; falta `evidence_id`; fecha a 4.7)* O `QuantEvaluator` corre os braços de ablation com os agentes reais (`backend/agents/ablation_replay.py`). A = agentes sem gate do Jev; B = agentes com o scorer determinístico. C–H precisam de modelos externos e ficam `BLOCKED` (não correm nem são registados) sem clientes. Se o grupo primário estiver `BLOCKED`, P1–P8 ficam `BLOCKED`. `primary_group` é configurável (por omissão F, como diz a spec). O cost stress usa `CostModel.scaled` (antes falhava com o `CostModel` real, que é frozen).
- [ ] 5.8 O driver do kernel passou a registar as rejeições do orchestrator (`orchestrator_rejections`, `metrics.orchestrator_reasons`), que antes eram descartadas.

## 6. Validação final

- [ ] 6.1 `npm run build`, `python -m pytest backend/tests -q`, `ruff check .`, `lint-imports` e `python scripts/fitness/run_all.py` verdes no mesmo commit.
- [ ] 6.2 Reexecutar o protocolo `docs/production-readiness/02-quant-protocol.md` exclusivamente via `evaluate_candidate`. Registar PASS/FAIL/BLOCKED com o `N` real por família.
- [ ] 6.3 Atualizar `docs/ARCHITECTURE.md` com o diagrama shell/core e o fluxo `evaluate_candidate → kernel → ledger`.
