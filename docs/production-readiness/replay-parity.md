# Paridade de replay: `pipeline_replay` (removido) vs kernel

Change: `adopt-structural-engineering-guardrails`, capability `single-replay-kernel`, tarefas 5.1–5.2.
Data da comparação: 28/11/2026.

## Kernel

O replay do pipeline de agentes passa a ter um só caminho:

`backend.agents.agent_replay.run_agent_replay` → `GlobalReplayEngine` (fila global de eventos) + `ReplayPipelineDriver` (agentes → Jev → orchestrator → Risk Gate).

Quem o usa:
- `QuantEvaluator`, através de `backend/agents/ablation_replay.py`;
- `run_backtest_real.py`;
- `scripts/backtest_multi_agent_pipeline.py`, através de `backend/research/kernel_walk_forward.py`.

Todos registam os trials no ledger.

O teste golden é `backend/tests/test_replay_determinism.py::test_kernel_golden_trades`.

## Comparação

O mesmo pipeline e os mesmos agentes (`scalper`, `day_trader`, `swing`) correram com `EngineConfig(kill_switch=False, multi_agent_enabled=True)` e custos de 1,0 / 0,5 / 0,5 bps. Os dados foram XAUUSD reais do cTrader (últimas 3000 barras M15, com H1, H4, D1 e W1 de contexto), e a janela de teste do legacy foi de 04/11 a 16/11/2026. Os `proposal_id` são determinísticos, por isso a mesma proposta pode ser emparelhada entre motores.

| | legacy | kernel (sem store) | kernel (com `JevStore`) |
|---|---|---|---|
| Trades na janela de teste | 1 (05/11) | 2 (05/11, 09/11) | 1 (24/11, não resolvido no fim) |
| Net R | −1,015 | −2,036 | — |

Comparação do trade comum (`prop_a8ee1b2…`, stop loss nos dois):

| | Entrada | Preço | Net R |
|---|---|---|---|
| legacy | 11:15 (barra do sinal) | 4133,82 | −1,015 |
| kernel | 11:30 (abertura da barra seguinte) | 4133,73 | −1,014 |

## Diferenças catalogadas (todas explicadas)

1. **Entrada no fecho da barra de sinal (defeito do legacy).** O legacy usava `entry = proposal.entry`, que é o fecho da barra que gerou o sinal, e marcava `opened_at` nessa barra. O kernel entra na abertura da barra seguinte e cancela a intenção se essa abertura já tiver passado o stop ou o alvo. Esta diferença confirma o requisito *No fill at signal close* de `quant-replay-evaluation`, e é a razão principal da remoção.
2. **Store de aprendizagem do Jev.** O legacy criava um `JevStore` e passava-o ao orchestrator, por isso as perdas reduziam a probabilidade do agente nos ciclos seguintes. É por isso que o legacy não fez o trade de 09/11 depois da perda de 05/11. O runtime ao vivo (`backend/agents/runtime.py`) não usa store, e o kernel por omissão também não, ou seja, o kernel faz o mesmo que o live. Prova: com `jev_store=JevStore()`, o kernel deixa de fazer os trades de 05/11 e 09/11.
3. **Estado inicial.** O legacy começava a simular, com o store vazio e o *cold start* ativo, no início da janela de teste. O kernel simula a partir do fim do aquecimento (`warmup_bars`), por isso o estado do Jev, dos cooldowns e dos limites diários já vem do período anterior. Com o store ligado, o trade de 16/10, feito antes da janela, altera as decisões seguintes.
4. **Uma posição de cada vez.** O legacy saltava os ciclos até à saída do trade, resolvido logo no momento da entrada com barras futuras. O kernel continua a correr ciclos com a posição aberta, mas tem uma posição líquida por símbolo e resolve barra a barra. O efeito sobre novas entradas é o mesmo, sem antecipar a saída.
5. **Cadência (`--step`).** O legacy podia avaliar uma barra em cada N. O kernel avalia todas as barras primárias fechadas, e `--step` passou a ser ignorado, com aviso.
6. **Rejeições do orchestrator.** O kernel não as registava, e passou a registá-las (`orchestrator_rejections`, `metrics.orchestrator_reasons`), recuperando a visibilidade que o legacy tinha.

## Removido

- `backend/agents/pipeline_replay.py`. O `CostModel` e o estado de carteira foram movidos para `backend/agents/replay_state.py`, e a regra de barra fechada para `backend/core/market_data_gateway.py`.
- `backend/tests/test_agent_pipeline_replay.py`. As garantias passaram para o kernel em `backend/tests/test_kernel_walk_forward.py`: custo, determinismo, custos líquidos, entrada na barra seguinte, spread largo e Jev baixo.

## Não migrado (com motivo)

- `backend/agents/walk_forward.py` e `backend/agents/replay.py` avaliam um agente isolado contra uma estratégia clássica de referência. O kernel ainda não corre estratégias clássicas, por isso continuam como diagnóstico, numa lista que só pode encolher em `test_trial_ledger_guard.py`. O resultado deles não conta como evidência.
- `backend/services/confluence_replay.py` não é um motor de eventos: avalia decisões já gravadas (estudo de cohort, que `quant-replay-evaluation` manda manter separado).
