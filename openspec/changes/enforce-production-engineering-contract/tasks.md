# Tasks

> Regra desta change: uma tarefa só fica `[x]` com um `evidence_id` válido para o commit atual na própria linha (ver `engineering-contract` → Definition of done).

## 0. Wave 0 — Evidência e remediação P0 (bloqueante)

- [ ] 0.1 Criar `backend/evidence/registry.py` (registo append-only, SHA-256 de artefactos, commit/dirty snapshot, estados `PASS|FAIL|NOT_RUN|BLOCKED|INSUFFICIENT_EVIDENCE`); verificar que rejeita `BLOCKED` sem blocker e que marca como stale a evidência cujo código coberto mudou.
- [ ] 0.2 Criar `scripts/check_task_evidence.py`; verificar que falha com `[x]` sem `evidence_id` e passa quando o id é válido para o commit.
- [ ] 0.3 Criar `scripts/check_contract.py` (deteção de `passed = True`/`c\d = True` literais, `TODO`/`placeholder` em caminhos críticos e mocks em produção); verificar que deteta `quant_evaluation.py:529` antes da correção.
- [ ] 0.4 Remover o placeholder P6 em `backend/agents/quant_evaluation.py` e calcular o cost stress por re-execução; verificar que, sem re-execução, P6 fica `NOT_RUN` e `quantitatively_validated` fica `false`.
- [ ] 0.5 Migrar `backend/run_backtest_real.py` para o `GlobalReplayEngine`, com entrada no próximo quote/barra executável; verificar com um teste de paridade que documenta e explica as divergências face ao `pipeline_replay`. A migração MUST preservar os pontos de injeção do Jev e do analista (ver 2.12), sem a IA ficar removida do caminho de evidência.
- [ ] 0.6 Eliminar trades duplicados por `proposal_id` ou por `symbol + agent + strategy_version + bar_close`; verificar com a regressão XAUUSD 2026-10-28 13:00.
- [ ] 0.7 Reconciliar os `tasks.md` das 12 changes de production readiness com o código e a evidência (`[x]` com `evidence_id`, ou `[ ]` com uma nota sobre o código existente e o que falta); verificar com `check_task_evidence.py` sobre todas as changes.
- [ ] 0.8 Criar `scripts/build_evidence_report.py` e gerar `docs/production-readiness/tests-evidence.md` a partir do registo; verificar que nenhuma linha `PASS` existe sem artefacto.

## 1. Wave 1 — Bateria adversarial

- [ ] 1.1 Criar `backend/tests/adversarial/battery.yaml` e o lint da bateria (que proíbe mockar o componente testado); verificar que um ID sem teste aparece como `NOT_RUN`.
- [ ] 1.2 Implementar T001, T002 e T019 (causalidade); verificar contra o snapshot e as features reais.
- [ ] 1.3 Implementar T003, T009, T012 e T014 (risco); verificar contra o Risk Gate e `risk_reservation` reais.
- [ ] 1.4 Implementar T004, T005 e T013 (execução); verificar contra `order_lifecycle` com o broker simulado só na fronteira.
- [ ] 1.5 Implementar T006 (persistência); verificar ledger SQLite, outbox e replicação exactly-once.
- [ ] 1.6 Implementar T007, T008 e T018 (IA); verificar com o provider mockado só na fronteira HTTP.
- [ ] 1.7 Implementar T010, T011, T017 e T020 (replay/custos); verificar contra o `GlobalReplayEngine`.
- [ ] 1.8 Implementar T015 e T016 (governação); verificar contra o strategy registry e o protocolo.
- [ ] 1.9 Registar cada falha da bateria como defeito na change de origem e corrigi-la lá; verificar que a bateria fica toda em `PASS`.
- [ ] 1.10 Acrescentar ≥ 5 cenários `T1xx`–`T8xx` por domínio e os testes property-based (sizing, unicidade de ordens, conservação de reservas, ausência de features futuras).

## 2. Wave 2 — Contratos de estratégias e de IA

- [ ] 2.1 Criar `PlaybookContract` e `StrategyParameterSet` versionados em `backend/strategies/`; verificar que uma estratégia sem contrato falha com `PLAYBOOK_CONTRACT_MISSING`.
- [ ] 2.2 Implementar a máquina de estados `ict_po3@1.0.0` conforme a spec (variantes `retest` e `continuation` separadas); verificar com as fixtures bullish, bearish espelhada, sem reclaim, breakout, expiry, range não recalculado e DST.
- [ ] 2.3 Implementar os contratos de `trend_pullback` e `engulfing_reversal` (prioridade); verificar com a cobertura mínima de fixtures, com valores calculados à mão.
- [ ] 2.4 Implementar os contratos de `liquidity_sweep_reversal`, `fvg_retracement` e `order_block_retest`; verificar a cobertura mínima de fixtures.
- [ ] 2.5 Implementar os contratos de `triangle_breakout`, `range_mean_reversion`, `double_triple_top_bottom` e `head_shoulders`; verificar a cobertura mínima de fixtures.
- [ ] 2.6 Documentar os baselines `sma_cross`, `rsi_reversal` e `breakout` como contratos sem alterar o comportamento; verificar a paridade barra a barra.
- [ ] 2.7 Implementar `JevState` strict e o question set `jev-qs@1`; verificar que campos proibidos falham antes da rede, que o domínio e a distribuição são validados e que o histórico é causal.
- [ ] 2.8 Implementar o schema `trade-analyst-v2` e o prompt `analyst-prompt@2`; verificar a rejeição de preços, IDs desconhecidos, ID mismatch e prompt injection.
- [ ] 2.9 Implementar invocação, cache, breaker, rate limit e budget conforme a tabela da spec; verificar budget esgotado, cache não reutilizada entre propostas e nenhum bloqueio da gestão de posições.
- [ ] 2.10 Implementar a truth table única (design D4) e o fallback por ambiente (D5); verificar todas as combinações, incluindo timeout, inválido, divergência forte e perfil Live.
- [ ] 2.11 Persistir a versão, o custo e o model ID pinado por chamada; verificar `MODEL_VERSION_MISMATCH`.
- [ ] 2.12 Ligar o Jev e o analista ao `GlobalReplayEngine` com o mesmo código de composição do runtime; verificar a paridade runtime/replay para o mesmo candidato e as mesmas respostas.
- [ ] 2.13 Implementar o `RecordingProvider` e as cassettes (design D8); verificar que uma re-execução não faz chamadas de rede e que uma mudança de versão invalida as entradas.
- [ ] 2.14 Implementar a estimativa de custo pré-execução e o bloqueio sem budget aprovado; verificar os grupos C–H `BLOCKED` e os grupos A e B a correr.
- [ ] 2.15 Implementar a variante anonimizada (símbolo, datas e preços normalizados) e o relatório de diferença; verificar `POSSIBLE_MEMORIZATION` numa fixture.
- [ ] 2.16 Reportar a taxa de fallback por grupo e marcar `INSUFFICIENT_EVIDENCE` acima de 5%.

## 3. Wave 3 — Protocolo estatístico

- [ ] 3.1 Implementar `ProtocolRegistration` imutável, com aprovação do operador e search budget; verificar a recusa de alterações depois do holdout e a contagem de experiências não registadas.
- [ ] 3.2 Implementar folds com purge/embargo; verificar a remoção de trades sobrepostos.
- [ ] 3.3 Implementar o stationary block bootstrap e o Monte Carlo de drawdown com seed registada; verificar contra valores de referência calculados independentemente.
- [ ] 3.4 Implementar o cost stress (×1,5, ×2,0, mais atraso de 1 barra) e a sensibilidade ±10%/±20% por re-execução; verificar que os resultados vêm de execuções registadas.
- [ ] 3.5 Implementar DSR e PBO (CSCV, S=16); verificar contra exemplos publicados nas referências.
- [ ] 3.6 Implementar a segmentação por regime e a ablation emparelhada A–H com bootstrap emparelhado; verificar com uma oportunidade idêntica entre grupos.
- [ ] 3.7 Implementar a simulação de capital mínimo com especificações cTrader reais (`minVolume`, `stepVolume`, margem, comissão, conversão); verificar o cenário de $10 em XAUUSD.
- [ ] 3.8 Alargar os dados cTrader read-only (12–24 meses, se disponíveis), com hashes e manifesto; registar `BLOCKED` se a fonte for limitada.
- [ ] 3.9 Reavaliar o backtest real de 26/11/2026 sob Q1–Q12; verificar que o veredicto é `FAIL`, com os estados esperados por critério.
- [ ] 3.10a Criar o conjunto de referência de padrões marcados à mão (≥ 30 positivos e 30 negativos para PO3, `trend_pullback` e `engulfing_reversal`) sobre dados cTrader reais; verificar o versionamento e a autoria.
- [ ] 3.10b Implementar precisão/recall/F1 por playbook, com listas de falsos positivos e negativos; verificar com a partição de referência separada da de ajuste.
- [ ] 3.10c Registar MFE/MAE por trade e agregar por padrão, regime, sessão, símbolo e agente; verificar os diagnósticos `STOP_PLACEMENT_SUSPECT` e `NO_FAVORABLE_EXCURSION` sobre o backtest real de 26/11/2026.
- [ ] 3.10d Implementar a ablation de confirmadores (um de cada vez) e a deteção de confirmadores redundantes; verificar com o day_trader.
- [ ] 3.10e Reportar a contribuição da IA por padrão, incluindo a simulação dos candidatos rejeitados; verificar `AI_FALSE_REJECTION`.
- [ ] 3.10 Obter a aprovação do operador para os thresholds Q1–Q12 antes de avaliar o holdout (`BLOCKED` até lá).

## 4. Wave 4 — Gates

- [ ] 4.1 Criar `scripts/evaluate_gates.py`, que calcula G0–G6 a partir do registo para o commit e a versão composta; verificar a sequência estrita, o override manual recalculado e a agregação de estados.
- [ ] 4.2 Gerar dossiers imutáveis por versão composta, com invalidação por alteração material; verificar a invalidação após mudar a política de risco.
- [ ] 4.3 Bloquear arm/Live sem aprovação G6 externa ao agente; verificar que a tentativa é recusada e auditada.
- [ ] 4.4 Emitir os estados de projeto (`CODE_COMPLETE`, `OPERATIONALLY_READY`, `QUANTITATIVELY_VALIDATED`, `LIVE_ELIGIBLE`, `BLOCKED`) sem derivação cruzada; verificar o cenário "operacionalmente pronto mas não rentável".
- [ ] 4.5 Gerar dossiers G0–G3 no commit final desta change e anexá-los a `docs/production-readiness/`.

## 5. Validação

- [ ] 5.1 Correr `openspec validate enforce-production-engineering-contract --strict`.
- [ ] 5.2 Correr a suite completa `python -m pytest backend/tests -q`, `ruff check .` e `npm --prefix frontend run build`, e registar a evidência.
- [ ] 5.3 Confirmar que `check_contract.py` e `check_task_evidence.py` passam sobre todas as changes abertas.
