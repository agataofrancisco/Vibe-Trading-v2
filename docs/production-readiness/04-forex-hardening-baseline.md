# Baseline da remediação Forex

**Change:** `harden-forex-quantitative-engine`  
**HEAD inspeccionado:** `1a2135f3a3701f0a0b11fdb0559118e1456123f4` (`main`)  
**Data:** 28 de Novembro de 2026  
**Estado inicial da worktree:** um ficheiro não rastreado, preservado: `docs/production-readiness/dossiers/gate_dossier_58234207a5c5a9a65f349613270e67ed8d26a58a.json`.

Este documento regista a inspeção executada no HEAD actual. Não constitui aprovação de produção nem prova de rentabilidade.

## Entradas e caminhos de execução

```text
FastAPI backend/app.py
  -> backend/api/router.py
     -> /engine/start|scan|restart
        -> backend/services/engine.py:AgentEngine.run_once
           -> backend/agents/runtime.py:run_multi_agent_cycle_async
              -> agentes determinísticos -> Jev/orchestrator -> risk gate
              -> backend/services/execution_engine.py:execute_paper_signal
              -> adapter cTrader apenas quando os guards operacionais autorizam

Replay autoritativo de carteira com dados reais
  backend/run_backtest_real.py:run_portfolio
    -> backend/agents/global_replay.py:GlobalReplayEngine.run
    -> backend/agents/replay_pipeline.py:ReplayPipelineDriver.run
       -> mesmos agentes/Jev/orchestrator/risk gate
       -> fill/custos/contabilidade simulados no driver

Avaliação quantitativa A-H
  backend/agents/quant_evaluation.py:QuantEvaluator.evaluate
    -> QuantEvaluator._evaluate_group
    -> GlobalReplayEngine + ReplayPipelineDriver

Caminhos de investigação/legados ainda expostos
  backend/agents/pipeline_replay.py:replay_pipeline_walk_forward
  backend/agents/replay.py:replay_history
  backend/agents/walk_forward.py:replay_agent_walk_forward
  backend/services/studio_backtests.py:run_strategy_walk_forward
  backend/backtesting_agent.py:run_backtest
  backend/services/confluence_replay.py:run_confluence_replay
```

O endpoint `/studio/backtest` usa os serviços de Studio e não deve ser confundido com o replay global de carteira. O endpoint `/market/confluence-shadow/replay` declara-se research-only e não simula fills de broker ou capital de carteira. O comando suportado do runner real é `python -m backend.run_backtest_real`; executar o caminho do ficheiro directamente adiciona `backend/` ao `sys.path` e permite que `backend/calendar.py` sombreie o módulo `calendar` da biblioteca padrão.

### Caminhos autoritativos e legados

O limite determinístico autoritativo para produzir candidatos é
`BaseAgent.propose`: enabled state, cooldown, validação do contrato e thresholds
são aplicados tanto por `runtime.run_multi_agent_cycle` como por
`ReplayPipelineDriver`. A composição Jev, o orchestrator e o Risk Gate usam,
respectivamente, `evaluate_proposal`, `select_proposal` e
`evaluate_global_risk` nos dois caminhos. O runtime acrescenta persistência e
reserva atómica; o replay acrescenta fills e contabilidade simulados.

Para evidência de carteira, o caminho autoritativo é
`run_backtest_real -> GlobalReplayEngine -> ReplayPipelineDriver`. Os caminhos
`pipeline_replay`, `replay`, `walk_forward`, `studio_backtests`,
`backtesting_agent` e `confluence_replay` ficam limitados a compatibilidade,
Studio ou investigação e não podem produzir evidência de promoção G1–G3.

## Matriz inicial VT-FX

| ID | Estado no HEAD | Evidência inspeccionada | Teste/prova necessária | Change proprietária relacionada |
|---|---|---|---|---|
| VT-FX-001 | CONFIRMED | `_evaluate_group` cria o mesmo `ReplayPipelineDriver` para A-H; `group.components` só é escrito nas métricas e `train_data` não influencia o pipeline. | Teste de provider controlado e trace de invocação; grupos indisponíveis como NOT_RUN. | `unify-replay-and-quant-evaluation`, `implement-model-intelligence-contracts` |
| VT-FX-002 | CONFIRMED | `_window_data` aplica os mesmos offsets `iloc[start:end]` a índices M15/H4 heterogéneos. | Limites UTC comuns, warmup separado, barra HTF fechada e prefix invariance. | `harden-market-data-and-time`, `unify-replay-and-quant-evaluation` |
| VT-FX-003 | CONFIRMED | `_profitability_verdict` lê `max_drawdown_r` com default `0.0` e compara-o a `max_drawdown_tolerance_pct`. | Equity manual com R, moeda e percentagem distintos; ausente/NaN não pode passar. | `harden-risk-and-portfolio`, `enforce-production-engineering-contract` |
| VT-FX-004 | CONFIRMED | `_fill_pending` dimensiona por `final_risk / planned_distance`, apesar do fill no open seguinte; não aplica `quantity_rules`, margem ou metadados cTrader. | Gap executável, volume mínimo/step, margem, conversão e custo bid/ask. | `harden-risk-and-portfolio`, `harden-ctrader-execution` |
| VT-FX-005 | PENDING_REPRODUCTION | Dedup actual usa proposta/barra; os resultados anteriores relatam reentrada após cooldown. | Mesmo setup por seis barras, cooldown e restart. | `formalize-strategy-registry`, `persist-outcomes-and-calibration` |
| VT-FX-006 | PENDING_REPRODUCTION | Contratos e implementações existem, mas os conflitos de pattern/anchor/crossover ainda não têm fixture independente no HEAD. | Fixtures long/short e indicadores independentes com warmup. | `formalize-strategy-registry` |
| VT-FX-007 | CONFIRMED | `jev.py` aplica coeficientes fixos e sigmoid; consumidores usam o campo `probability` sem evidência de calibração OOS suficiente. | Renomeação compatível, métricas de calibração temporal e ablation. | `persist-outcomes-and-calibration`, `implement-model-intelligence-contracts` |
| VT-FX-008 | PENDING_REPRODUCTION | O driver actual actualiza equity realizada ao fechar e calcula MTM final; falta provar HWM intraperíodo e independência de ordenação simultânea. | Invariantes de conservação, MTM a cada evento e permutação de símbolos. | `harden-risk-and-portfolio` |
| VT-FX-009 | PENDING_REPRODUCTION | Existem guards, reconciliação e reservas, mas T013 e os cenários de mudança de conta/ambiente no dispatch ainda não foram reproduzidos nesta execução. | Troca de conta, ACK ambíguo, reconnect, SL/TP e unknown-state fail closed. | `harden-ctrader-execution`, `harden-operator-controls-and-observability` |
| VT-FX-010 | CONFIRMED | Purge/embargo são números fixos de barras; o veredicto implementa P1-P6, não o protocolo Q1-Q12 completo, e defaults ausentes podem influenciar critérios. | Intervalos reais de labels, registry de trials, holdout imutável, bootstrap/stress/DSR/PBO conforme viabilidade. | `secure-research-and-promotion`, `unify-replay-and-quant-evaluation` |

## Checks iniciais executados

| Comando | Resultado inicial |
|---|---|
| `openspec validate harden-forex-quantitative-engine --strict` | PASS |
| `python -m pytest backend/tests/test_quant_evaluation.py backend/tests/test_global_replay.py backend/tests/adversarial/test_t016.py -q` | 22 PASS |
| `python scripts/check_contract.py` | FAIL inicial reproduzido; as sete ocorrências de placeholder foram removidas e o check passou após a remediação |
| `python -m pytest -o addopts= backend/tests --ignore=backend/tests/adversarial/test_t013.py --ignore=backend/tests/adversarial/test_t017.py -q` | 1254 PASS, 10 warnings, em 841,32 s; T013 e T017 permaneceram explicitamente NOT_RUN |
| `python scripts/run_battery_evidence.py --tasks` | Executado; T001–T012, T014–T016 e T018–T020 passaram; T013 e T017 permaneceram NOT_RUN |
| `python scripts/evaluate_gates.py` | Executado sem promoção artificial: G0 FAIL e G1–G6 BLOCKED no checkpoint inicial |
| `python scripts/build_evidence_report.py` | Executado; relatório de evidência regenerado com estados PASS/FAIL/NOT_RUN preservados |

## Dados cacheados disponíveis

O manifesto `data/ctrader_history/manifest.json` declara dados Demo obtidos em 26 de Novembro de 2026 para XAUUSD, EURUSD e GBPUSD em M15, H1, H4, D1 e W1. A cobertura varia por timeframe, de cerca de dois meses em M15/H1 a cerca de quatro anos em D1/W1. A reprodução deve escrever um relatório novo identificado pelo commit e hashes dos inputs, sem sobrescrever `backtest_report.json`.

### Reprodução no HEAD 1a2135f

Comando executado:

```powershell
python -m backend.run_backtest_real --symbols XAUUSD,EURUSD,GBPUSD `
  --data-dir data/ctrader_history --equity 10 `
  --report data/ctrader_history/baseline_1a2135f.json
```

O relatório preservado tem SHA-256 `22907A35646E7311051C90ECD8F02AA53089C96800EF96977EA6EF1C3F4151A8`. O próprio JSON contém `data_fingerprint_sha256`, configuração integral, política de entrada, motivos `research_only`, resultados por símbolo e carteira. Os hashes individuais dos 15 CSVs e do manifesto foram calculados antes da execução; o hash do manifesto é `4B0626A84ADA2652989707CFBD402142A7E7E20E175E513528EBCBE6FB2AAA3C`.

Resultado da carteira: 553 trades resolvidos, 31 unresolved, win rate 33,82%, expectancy +0,1069R, profit factor 1,1423, max drawdown 174,62R, equity realizada $8,9962, equity com MTM $9,1301 e retorno -8,70%. O resultado reproduz o perfil aberto anterior e permanece research-only. Expectancy positiva em R coexistiu com perda monetária; não há prova de edge ou elegibilidade Live.

## Estado dos gates

G0 permanece FAIL enquanto o contrato, a suite e a proveniência de evidência não estiverem limpos. G1-G6 permanecem BLOCKED ou NOT_RUN conforme o dossier calculado. A validação estrutural da OpenSpec não altera estes estados.
