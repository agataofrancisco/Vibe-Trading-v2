# Proposal

## Why

As 12 changes de production readiness são estruturalmente válidas em `openspec validate --strict`, mas isso não impediu implementações superficiais. A auditoria de 26/11/2026 encontrou defeitos concretos:

- `backend/agents/quant_evaluation.py` aprova o critério P6 (cost stress) com `c6 = True  # placeholder`. O veredicto `quantitatively_validated` pode passar sem o stress ter sido executado.
- O backtest real (`backend/run_backtest_real.py`) usa `pipeline_replay`, que entra ao close da barra de sinal. Isto contraria o requisito "No fill at signal close" da change `unify-replay-and-quant-evaluation`. O `GlobalReplayEngine` existe, mas não está no caminho que produziu a evidência.
- O relatório real mostra trades duplicados na mesma barra de XAUUSD (2026-10-28 13:00), apesar da idempotência por `proposal_id`.
- O estado das changes não reflete o código. `secure-research-and-promotion` e `harden-operator-controls-and-observability` têm módulos criados mas 0 tarefas marcadas. Noutras changes, há tarefas marcadas sem evidência reproduzível associada.
- O backtest real corre com `jev_mode="deterministic"` fixo (`run_backtest_real.py:115,209`): nem o Jev real nem o DeepSeek foram avaliados. O `GlobalReplayEngine` não tem nenhuma integração de IA, e por isso a migração do backtest sem especificação eliminaria a capacidade de medir os modelos.
- Não existe medição da qualidade da deteção de padrões nem do desempenho por padrão (MFE/MAE). Não é possível distinguir "stop apertado demais" de "padrão sem edge".
- Ainda não há prova de edge. O backtest real cTrader (27-set a 26-nov-2026, $10, 1% de risco) deu 26 trades, win rate 23,1%, expectancy −0,328R e PF 0,63, e falhou o G3.

O brief v2.1 especifica **o que** corrigir. Mas deixa ao critério do agente **como** corrigir e **como provar** que está corrigido. Esta change torna esse "como" normativo, para que dois agentes independentes produzam implementações funcionalmente equivalentes nos componentes críticos, e para que nenhuma tarefa seja dada como concluída só porque o código existe.

## What Changes

- **Non-Negotiable Engineering Contract:** regras MUST/MUST NOT com precedência sobre as restantes instruções do projeto. Cada violação bloqueia a conclusão da change afetada.
- **Modelo de estados de evidência:** `PASS`, `FAIL`, `NOT_RUN`, `BLOCKED`, `INSUFFICIENT_EVIDENCE`. Cada tarefa concluída fica ligada a um comando, um commit/snapshot e um artefacto.
- **Remediação P0:** remover o placeholder P6 e executar o stress real; levar o backtest de evidência para o `GlobalReplayEngine`, com fill no próximo quote executável; eliminar trades duplicados por barra; reconciliar os `tasks.md` das 12 changes com o código e a evidência.
- **Contratos matemáticos de estratégias:** cada playbook (10 estratégias mais 3 baselines) tem máquina de estados, parâmetros como hipóteses versionadas, fórmulas de entry/stop/target, expiração, invalidação e fixtures positivas, negativas e de casos-limite. O PO3 é especificado por completo como modelo de referência.
- **Contratos completos de IA:** Jev (System One) e DeepSeek/Qwen (System Two) passam a ter JSON schemas, perguntas Choice/Score/Noul, system prompt versionado, limites de tokens, condições de invocação, timeout, cache, fallback, custos, versionamento e uma truth table de divergência.
- **Bateria adversarial obrigatória** T001–T020, mais cenários por domínio, cada um com o resultado esperado.
- **Protocolo estatístico de edge:** walk-forward com purge/embargo, block bootstrap, Monte Carlo, cost stress executado, sensibilidade de parâmetros, Deflated Sharpe Ratio, PBO, segmentação por regime, ablation, simulação de capital mínimo ($10) e forward test. Inclui critérios de reprovação pré-registados.
- **IA dentro do replay de evidência:** Jev e DeepSeek/Qwen correm no `GlobalReplayEngine` com o contrato do runtime, com respostas gravadas (cassette), estimativa de custo e aprovação de budget, e um controlo de memorização com símbolo e datas anonimizados.
- **Analytics de padrões:** precisão/recall do detetor contra padrões marcados à mão, MFE/MAE e expectancy por padrão, regime e sessão, contribuição de cada confirmador e contribuição da IA por padrão (incluindo false rejections).
- **Gates G0–G6 não contornáveis:** dossier verificável por máquina. Um gate não passa com requisitos `NOT_RUN`, `BLOCKED` ou `INSUFFICIENT_EVIDENCE`.

**BREAKING:** `quantitatively_validated` passa a `false` sempre que algum critério não tenha sido executado. O backtest de evidência deixa de usar `pipeline_replay`. O CLI de `scripts/backtest_multi_agent_pipeline.py` mantém-se compatível como ferramenta de diagnóstico, mas os seus resultados deixam de contar como evidência G3.

## Capabilities

### New Capabilities

- `engineering-contract`: contrato não negociável, estados de evidência, definição de concluído e remediação P0.
- `strategy-playbook-contracts`: contrato matemático, máquina de estados e fixtures por estratégia.
- `ai-decision-contracts`: contratos completos de entrada/saída, invocação e falha para Jev e DeepSeek/Qwen.
- `adversarial-test-battery`: bateria T001–T020 e cenários adversariais por domínio.
- `statistical-edge-protocol`: protocolo estatístico de rentabilidade com critérios de reprovação.
- `production-gate-enforcement`: gates G0–G6 sequenciais, verificáveis e não contornáveis.
- `ai-replay-integration`: Jev e analista no replay global, com cassettes, budget e controlo de memorização.
- `pattern-analytics`: qualidade da deteção, desempenho por padrão, contribuição de confirmadores e da IA.

### Modified Capabilities

Nenhuma em `openspec/specs/`, que está vazio. Esta change **endurece** as capabilities ainda não arquivadas das 12 changes de production readiness e de `add-multi-agent-trading`, sem as substituir. O mapeamento está em `design.md` §3.

## Impact

- **Código:** `backend/agents/{quant_evaluation,global_replay,pipeline_replay,jev,jev_llm,llm_analyst,orchestrator,risk_gate,features}.py`, `backend/strategies/`, `backend/services/{model_intelligence,risk_reservation,order_lifecycle,calibration}.py`, `backend/run_backtest_real.py`, `scripts/`.
- **Testes:** novo pacote `backend/tests/adversarial/`, mais fixtures de estratégias em `backend/tests/fixtures/strategies/`.
- **Evidência:** `docs/production-readiness/tests-evidence.md` passa a ser gerado a partir de um registo de evidência e não editado à mão.
- **OpenSpec:** os `tasks.md` das 12 changes são reconciliados; nenhuma change é arquivada sem dossier de gate.
- **Operação:** nenhum capital real. `ctrader_autotrade` e Live permanecem desativados. Nenhuma tarefa desta change ativa negociação real.

## Out of Scope

- Garantir rentabilidade. A documentação só reduz atalhos, não cria edge.
- Ativar Live, armar contas ou mover capital.
- Reescrever a arquitetura multi-agente ou substituir infraestrutura estável sem migração justificada.
- Escolher modelos novos por benchmarks externos.
