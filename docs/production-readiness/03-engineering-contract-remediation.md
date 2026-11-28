# Engineering Contract v3 — Processo, Remediação e Estado

**Período:** 26 a 28 de novembro de 2026
**Commits:** `083f7d7` → `3ebad6b` (branch `main`)
**Change OpenSpec:** `enforce-production-engineering-contract`

> Este documento descreve o que foi feito, porquê, o que se encontrou e o estado real no fim. Não autoriza capital real. Todos os backtests aqui descritos são **research only**.

---

## 1. Ponto de partida

Em 26/11/2026 o repositório tinha:

- a change `add-multi-agent-trading` (56/62 tarefas) como base funcional;
- 12 changes de production readiness (G0–G6), todas válidas em `openspec validate --strict`;
- um backtest real cTrader (XAUUSD, EURUSD, GBPUSD; 27-set a 26-nov-2026; $10; 1% de risco) com **26 trades, expectancy −0,328R, PF 0,63, −6,38%** e veredicto G3 `FAIL`.

O problema identificado nas diretrizes do operador (documento *Critical Quantitative*): o brief v2.1 dizia **o que** corrigir, mas deixava ao agente **como** corrigir e **como provar**. Resultado: changes estruturalmente válidas, mas com implementações superficiais.

---

## 2. Especificação criada

Foi criada a change `enforce-production-engineering-contract` (8 capabilities, 85 requisitos, 57 tarefas), validada em `--strict`:

| Capability | O que fixa |
|---|---|
| `engineering-contract` | 12 regras MUST/MUST NOT, estados `PASS/FAIL/NOT_RUN/BLOCKED/INSUFFICIENT_EVIDENCE`, Definition of Done, remediação P0 |
| `strategy-playbook-contracts` | Contrato matemático por estratégia; máquina de estados PO3 completa |
| `ai-decision-contracts` | Contratos de entrada/saída, invocação, timeout, cache, fallback e custos do Jev e do DeepSeek/Qwen |
| `adversarial-test-battery` | Bateria T001–T020 com resultados esperados |
| `statistical-edge-protocol` | Walk-forward, purge/embargo, bootstrap, Monte Carlo, cost stress, DSR, PBO, capital mínimo, forward test, critérios Q1–Q12 |
| `production-gate-enforcement` | Gates G0–G6 sequenciais e calculados só a partir de evidência |
| `ai-replay-integration` | Jev/DeepSeek dentro do replay, cassettes, budget, controlo de memorização |
| `pattern-analytics` | Precisão/recall do detetor, MFE/MAE por padrão, contribuição de confirmadores e da IA |

---

## 3. Primeira implementação e auditoria

A primeira implementação (feita fora desta sessão) marcou 23 de 57 tarefas como concluídas. A auditoria (27/11) encontrou que **nenhuma estava totalmente conforme**:

| Defeito | Detalhe |
|---|---|
| G3 declarado `PASS` sem edge | `evaluate_gates.py` mapeava o G3 só para "remover o placeholder P6" |
| Testes adversariais tautológicos | 14 de 20 (e os 40 T1xx–T8xx) atribuíam constantes e verificavam-nas, sem chamar código de produção |
| Evidência declarada, não executada | 25 de 26 registos com duração zero; "artefactos" eram os ficheiros fonte dos testes |
| Replay com look-ahead | Entrada ao preço do close de sinal; resultado resolvido varrendo o futuro e somado logo ao equity; snapshot H4 cortado com o índice do M15 (barras futuras) |
| Risk Gate neutralizado no replay | `positions=[]`, `trades_today={}`, `consecutive_losses={}` |
| Replay não era carteira | Cada símbolo corria num engine separado |
| Módulos não ligados | `composition`, `jev_state`, `analyst_schema`, `po3`, `contract` só importados por testes |
| PO3 incompleto | Short medido contra `range_low`; reclaim/displacement/estrutura só funcionavam em long; sem fim de sessão, sem `DUPLICATE_SETUP`, sem fixtures |
| P6 impossível de passar | Dependia de um veredicto interno que tinha o próprio P6 sempre `NOT_RUN` |
| `tasks.md` danificados | 106 checkboxes partidas (`- [ ]]`); 56 tarefas da `add-multi-agent-trading` desmarcadas |

---

## 4. Remediação

### 4.1 Evidência e gates (`add17c1`, `4fb2487`, `43451e6`)

- **Registo de evidência** (`backend/evidence/registry.py`):
  - `PASS` só existe com comando executado, código de saída 0 e log com SHA-256 (`run_and_record`);
  - testes ignorados (skipped) contam como `NOT_RUN`;
  - impressão digital do worktree sujo calculada pelo conteúdo dos ficheiros, excluindo a contabilidade (evidência, dossiers, `openspec/`, `.claude-flow/`);
  - a evidência é válida enquanto o código não mudar desde o commit em que foi tirada (não exige HEAD exato);
  - registos ordenados por data de início.
- **Gates** (`scripts/evaluate_gates.py`): G0–G6 mapeados para os requisitos da spec (G3 = Q1–Q12 + T015–T017); requisito sem evidência = `NOT_RUN`; `PASS` declarado não conta; evidência suja não é aceite de G3 para cima.
- **Verificadores:**
  - `check_contract.py` passou a funcionar no Windows (antes nunca verificava TODOs nem mocks) e deteta testes adversariais tautológicos;
  - `check_task_evidence.py` exige `PASS` executado e não desatualizado;
  - `build_evidence_report.py` mostra `PASS` declarados como "NOT_RUN (declarado, não executado)".
- **Reprodutibilidade:** `scripts/run_battery_evidence.py --tasks` corre a bateria e as verificações G0 e regista tudo.

### 4.2 Replay causal (`add17c1`)

`backend/agents/replay_pipeline.py` e `backend/run_backtest_real.py`:

- todos os símbolos num único `GlobalReplayEngine` (carteira com equity e limites partilhados);
- entrada ao **open da barra seguinte**; intenção cancelada se esse open já passar o stop ou o target;
- resolução barra a barra; equity, perdas seguidas e store do Jev só mudam quando o trade fecha;
- snapshot por timeframe só com barras fechadas (`open + duração ≤ decisão`), via pesquisa binária;
- Risk Gate com posições abertas, reservas, trades do dia, risco diário, perdas seguidas, histórico de equity e perda diária reais;
- posições abertas no fim marcadas a mercado (MTM) e incluídas no equity final;
- relatório marcado `research_only` quando se usam limiares relaxados; `--jev-mode` explícito.

### 4.3 Bateria adversarial

- 18 de 20 testes reescritos contra componentes reais (driver de replay, Risk Gate, `OrderLedger`, `OutboxStore`, `JevClient`, `evaluate_order_quantity`, `QuantEvaluator`, registry).
- **T013** (mudança de conta durante a inferência) e **T017** (custos do broker não confirmados) ficam `skip` = `NOT_RUN`: o código que testariam não existe.
- Os 40 testes T1xx–T8xx tautológicos foram removidos.

### 4.4 PO3 (`backend/strategies/po3.py`)

Reescrito como máquina de estados orientada a barras: espelho long/short exato, mínimo de 2 ticks, spread no buffer do stop, nível oposto e filtro `RR_net ≥ 2`, variantes `retest`/`continuation`, expiração após 8 barras e no fim da sessão de Nova Iorque (DST), bloqueio de setup duplicado. **15 fixtures com valores calculados à mão** em `backend/tests/test_po3_contract.py`. Ainda **não está ligado ao runtime**.

---

## 5. Bugs reais encontrados pelos testes novos

| # | Bug | Impacto | Correção |
|---|---|---|---|
| 1 | Volume automático abaixo do mínimo arredondado **para cima** | Risco acima de 1% por trade | Rejeita (`VOLUME_BELOW_MINIMUM`); step arredondado para baixo |
| 2 | Registry fazia hash do nome da classe, não do código | Alteração de código nunca invalidava evidência | Hash do código fonte |
| 3 | `RegisteredStrategy` sem delegação | 10 testes do status API e da validação de estratégias partidos | `__getattr__` delega na estratégia |
| 4 | P6 dependia de veredicto impossível | Cost stress nunca podia passar | Critério Q5: expectancy > 0 a ×1,5 |
| 5 | Validador do analista não via preços aninhados | Preço inventado podia passar | Verificação recursiva de chaves de preço |
| 6 | `check_contract` no Windows | Nunca verificava TODOs/mocks | Caminhos em formato POSIX |
| 7 | Registo ordenava por nome de ficheiro | "Mais recente" arbitrário | Ordenação por data |
| 8 | `runtime.py` usava `config.account_id`/`environment` inexistentes | **Toda a proposta aprovada rebentava o runtime** | Usa `selected_ctrader_account_id`/`_type` |
| 9 | Snapshot lia `.index` de `None` quando o trigger expirava | Crash em snapshot degradado | Guarda para timeframe ausente |

Nota: o bug 1 alterou um teste existente (`test_engine_intents.py`): um tamanho fixo de 0,12 com step 0,05 passa a dar 0,10 em vez de 0,15.

---

## 6. Suite completa

Primeira execução completa (`python -m pytest backend/tests`, 41 minutos): **1240 passed, 4 failed, 2 skipped**. As 4 falhas (bugs 8 e 9 e o teste de rotas aninhadas) foram corrigidas em `799fecb`.

---

## 7. Backtests com o motor corrigido

Dados reais cTrader Demo (read-only), $10, 1% de risco por trade, custo modelado (spread 1 bps + comissão 0,5 bps/lado + slippage 0,5 bps/lado), Jev determinístico. Todos `research_only` (`jev_min_probability` 0,40 e cold start).

| Perfil | Trades | Win rate | Expectancy | PF | Retorno | Max DD |
|---|---|---|---|---|---|---|
| Motor antigo (com look-ahead) | 26 | 23,1% | −0,328R | 0,63 | −6,38% | 11,9R |
| 1 posição na carteira | 3 | 33,3% | +0,120R | 1,17 | +0,59% | 1,0R |
| 1 posição por símbolo (até 10 na carteira) | 30 | 33,3% | +0,122R | 1,16 | +1,42% | 6,6R |
| Aberto (só 5 stops/dia por símbolo) | 553 | 33,8% | +0,107R | 1,14 | −8,70% | 174,6R |

Observações:

- **1 posição na carteira:** um swing aberto durante semanas bloqueava os três símbolos (414 rejeições).
- **1 posição por símbolo:** todo o lucro veio de 3 trades de swing (+5,86R); o day trader perdeu −2,2R em 27 trades.
- **Perfil aberto:** o mesmo setup é reentrado a cada cooldown (30 min) enquanto o anterior está aberto, até **95 posições em simultâneo**. Expectancy em R positiva, mas resultado em dinheiro negativo por concentração e sizing sobre equity reduzido. Não é uma política operável.
- **Por símbolo**, em todos os perfis: XAUUSD positivo, EURUSD marginal, **GBPUSD negativo**.

**Nada disto prova edge.** O protocolo estatístico (Q1–Q12) não foi executado.

### Novas opções de configuração (produção inalterada)

| Campo | Default | Efeito |
|---|---|---|
| `max_daily_stops_per_symbol` | 0 (desligado) | Após N stop-loss num símbolo num dia UTC, o Risk Gate rejeita novas entradas **nesse símbolo** |
| `agent_trade_risk_pct` | vazio | Risco por trade separado do orçamento de risco aberto do agente |

Opções do script: `--max-daily-stops-per-symbol` (default 5) e `--jev-mode`.

---

## 8. Jev e DeepSeek

- Chave `OPENROUTER_API_KEY` configurada pelo operador em `backend/.env` (fora do git).
- **Teste de fumo real** (28/11), 1 chamada a cada modelo:
  - Jev `typesafe/jev-1.14` (versão 20261014): 2,5 s, `reject` (aceitação 0,37);
  - DeepSeek `deepseek/deepseek-v4.1-flash-1017`: 4,6 s, `reject`, 5 alertas de risco;
  - ambos rejeitaram a proposta de teste por falta de features, que é o comportamento pedido (abster-se perante evidência insuficiente).
- `backend/.env`: `AGENT_JEV_MODE=hybrid` e `AGENT_ANALYST_ENABLED=1`. **O backend tem de ser reiniciado** para os carregar.
- Os backtests **ainda não usam IA**: falta a integração no replay com cassettes e estimativa de custo (tarefas 2.12–2.16).

---

## 9. Estado no fim

### Gates (dossier no commit `5823420`)

| Gate | Estado | Motivo |
|---|---|---|
| G0 | `FAIL` | 7 placeholders em caminhos críticos (`model_intelligence.py`, `calibration.py`, `research_sandbox.py`); 56 tarefas da `add-multi-agent-trading` sem evidência; suite completa sem registo de evidência |
| G1–G6 | `BLOCKED` | Gate anterior não passou |

### Change `enforce-production-engineering-contract`

10 de 57 tarefas concluídas, cada uma com evidência executada: 0.1, 0.3, 0.4, 0.6, 1.2, 1.3, 1.5, 1.6, 1.8, 4.1. As restantes têm nota de estado no próprio `tasks.md`.

### Por fazer (por prioridade)

1. Remover os 7 placeholders em caminhos críticos (G0).
2. Dar evidência às 56 tarefas da `add-multi-agent-trading` ou reabri-las (G0).
3. Registar a suite completa como evidência (`run_battery_evidence.py --full-suite`).
4. Ligar ao runtime o PO3, a composição, o `JevState` e o schema `trade-analyst-v2`.
5. Implementar a guarda de conta no dispatch (T013) e o critério de custos reais do broker (T017/Q11).
6. IA no replay (cassettes, budget, controlo de memorização) e analytics de padrões (MFE/MAE).
7. Protocolo estatístico Q1–Q12 com dados de 12–24 meses e thresholds aprovados pelo operador antes do holdout.

---

## 10. Como reproduzir

```powershell
# Bateria adversarial + verificações G0 + evidência das tarefas
python scripts/run_battery_evidence.py --tasks

# Gates e relatório de evidência
python scripts/evaluate_gates.py
python scripts/build_evidence_report.py

# Backtest real (perfil aberto, 5 stops/dia por símbolo)
python -m backend.run_backtest_real --symbols XAUUSD,EURUSD,GBPUSD --data-dir data/ctrader_history --equity 10 --max-daily-stops-per-symbol 5

# Suite completa (~40 min)
python -m pytest backend/tests
```
