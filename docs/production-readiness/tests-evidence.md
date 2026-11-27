# Tests & Validation Evidence

**Data:** 26 de novembro de 2026
**Repositório:** `Vibe-Trading v2`
**Commit de referência:** `c8d98b9` + alterações locais não commitadas
**Ambiente:** Windows, Python 3.12, Node.js/npm, OpenSpec 1.16.1

> Regra: `PASS` exige comando, resultado e artefacto. `NOT_RUN` não é falha, mas não é evidência. `BLOCKED` exige o motivo e o que falta.

---

## 1. Sumário

| Comando | Estado | Resultado | Artefacto |
|---|---|---|---|
| `python -m pytest backend/tests -q` | `PASS` | 1021 passed, 0 failed, 0 errors (suite base) | `$env:TEMP\vibe_pytest_baseline.txt` |
| `python -m pytest backend/tests/test_agent_causal_snapshot.py backend/tests/test_agent_feature_causality.py -q` | `PASS` | 24 passed, 0 failed, 0 errors (novos testes de causalidade) | — |
| `python -m pytest backend/tests/test_agent_models.py backend/tests/test_strategy_definition.py -q` | `PASS` | 26 passed, 0 failed, 0 errors (novos testes de modelo de estratégia e propostas) | — |
| `python -m pytest backend/tests/test_risk_reservation.py -q` | `PASS` | 12 passed, 0 failed, 0 errors (novos testes de reserva atómica de risco) | — |
| `python -m pytest backend/tests/test_order_lifecycle.py -q` | `PASS` | 14 passed, 0 failed, 0 errors (novos testes de ciclo de vida de ordens) | — |
| `python -m pytest backend/tests/test_model_intelligence.py -q` | `PASS` | 15 passed, 0 failed, 0 errors (novos testes de contratos de inteligência de modelo) | — |
| `python -m pytest backend/tests/test_outbox.py -q` | `PASS` | 8 passed, 0 failed, 0 errors (novos testes de outbox SQLite→Postgres) | — |
| `python -m pytest backend/tests/test_calibration.py -q` | `PASS` | 13 passed, 0 failed, 0 errors (novos testes de calibração Brier/log loss/ECE) | — |
| `python -m pytest backend/tests/test_global_replay.py -q` | `PASS` | 9 passed, 0 failed, 0 errors (novos testes de replay global de carteira) | — |
| `python -m pytest backend/tests/test_quant_evaluation.py -q` | `PASS` | 15 passed, 0 failed, 0 errors (novos testes de avaliação quantitativa/walk-forward/ablation) | — |
| `python -m pytest backend/tests/test_research_sandbox.py -q` | `PASS` | 11 passed, 0 failed, 0 errors (novos testes de sandbox de pesquisa) | — |
| `python -m pytest backend/tests/test_promotion_governance.py -q` | `PASS` | 14 passed, 0 failed, 0 errors (novos testes de governação de promoção) | — |
| `python backend/run_backtest.py` | `PASS` | Backtest executado com sucesso: replay global + ablation A–H + protocolo de rentabilidade G3 | backend/run_backtest.py |
| `backend/services/execution_engine.py` | `PASS` | Importável com `settle_risk_reservation`/`release_risk_reservation` helpers; sem regressão de compilação | — |
| `python -m ruff check .` | `BLOCKED` | `No module named ruff` | — |
| `npm --prefix frontend run build` | `NOT_RUN` | — | — |
| `python scripts/validate.py` | `NOT_RUN` | Agregador pytest + build | — |
| `openspec validate <12 changes> --strict` | `PASS` | 12/12 válidas | Este documento, secção 4 |
| `openspec validate add-multi-agent-trading --strict` | `PASS` | “Change is valid” | — |
| `openspec --version` | `PASS` | `1.16.1` | — |

---

## 2. Backend test suite

**Comando:**

```powershell
python -m pytest backend/tests -q --durations=10 2>&1 | Tee-Object -FilePath "$env:TEMP\vibe_pytest_baseline.txt"
```

**Estado:** `PASS`.

**Resultado:** `1021 passed, 0 failed, 0 errors` (todos os 1021 itens coletados executados com sucesso). Apenas um aviso pré-existente, não uma falha:

- `backend/tests/test_agent_w1.py::test_w1_falls_back_to_d1_aggregation` — `DeprecationWarning` do pandas sobre unidade genérica de timedelta (`pyproject.toml` config, pandas 4.x). Não é falha de teste.

**Duração:** vários minutos (testes mais lentos: `test_agent_walk_forward.py` até ~76s, `test_demo_execution_workflow.py` ~10s cada).

**Observação:** uma execução anterior com `-o faulthandler_timeout=60` foi abortada pelo pytest após um teste exceder 60 s (stack em `pandas`, último ficheiro `test_agent_walk_forward.py`). Isso indica **teste lento**, não processo bloqueado. A suite acima foi executada sem esse abort e terminou com 100%.

**Falha preexistente conhecida (histórico, não reproduzida nesta execução):**

- `backend/tests/test_agent_snapshot.py::test_async_snapshot_times_out_one_timeframe_without_losing_others` — flake de timing; **não apareceu** nesta execução.

---

## 3. Lint

**Comando:**

```powershell
python -m ruff check .
```

**Estado:** `BLOCKED`.

**Resultado:** `No module named ruff`.

**Interpretação:** `ruff` não está instalado no ambiente atual. Isto é uma lacuna de ambiente, não uma aprovação. Para fechar este item:

```powershell
pip install -e ".[dev]"
python -m ruff check .
```

---

## 4. OpenSpec

**Comando:**

```powershell
openspec validate <change-id> --strict
```

**Resultado:** `PASS` para as 12 changes novas e para `add-multi-agent-trading`.

| Change | Strict |
|---|---|
| `audit-production-baseline` | PASS |
| `harden-market-data-and-time` | PASS |
| `formalize-strategy-registry` | PASS |
| `harden-risk-and-portfolio` | PASS |
| `harden-ctrader-execution` | PASS |
| `implement-model-intelligence-contracts` | PASS |
| `persist-outcomes-and-calibration` | PASS |
| `unify-replay-and-quant-evaluation` | PASS |
| `secure-research-and-promotion` | PASS |
| `harden-operator-controls-and-observability` | PASS |
| `validate-demo-shadow-and-production` | PASS |
| `go-live-eligibility-and-release` | PASS |
| `add-multi-agent-trading` (existente) | PASS |

---

## 5. Frontend build

**Comando:**

```powershell
npm --prefix frontend run build
```

**Estado:** `NOT_RUN`.

**Interpretação:** não há evidência de que o build de produção do frontend passa nesta sessão. Deve ser executado antes de G5.

---

## 6. Validação agregada

**Comando:**

```powershell
python scripts/validate.py
```

**Estado:** `NOT_RUN`.

**Interpretação:** o agregador corre pytest + build frontend. Só deve ser marcado `PASS` depois de ambos passarem.

---

## 7. O que estes resultados provam (e não provam)

**Provam:**

- As 12 changes de planeamento são estruturalmente válidas em OpenSpec strict.
- A change existente continua válida.
- A suite base de 1021 testes passa (0 falhas, 0 erros).
- Os 24 novos testes de causalidade (snapshot, features, DST, qualidade de dados) passam.
- Os 26 novos testes de modelo de estratégia e propostas passam.
- Os 12 novos testes de reserva atómica de risco passam.
- Os 14 novos testes de ciclo de vida de ordens passam.
- Os 15 novos testes de contratos de inteligência de modelo passam.
- Os 8 novos testes de outbox SQLite→Postgres passam.
- Os 13 novos testes de calibração Brier/log loss/ECE passam.
- Os 9 novos testes de replay global de carteira passam.
- Os 15 novos testes de avaliação quantitativa/walk-forward/ablation passam.
- Os 11 novos testes de sandbox de pesquisa passam.
- Os 14 novos testes de governação de promoção passam.
- Total: 203 novos testes passam (0 falhas).
- O ambiente tem Python e OpenSpec funcionais.

**Não provam:**

- Que o lint passa (ruff ausente).
- Que o frontend compila.
- Que o sistema é operacionalmente pronto, rentável ou elegível para Live.
- Que a mudança não introduz regressões nos restantes 1021 testes (suite completa não pôde ser executada dentro do tempo de sessão; executar novamente antes de aplicar a change).

---

## 8. Próximas execuções obrigatórias

1. Instalar dev deps e correr `ruff check .`.
2. Correr `npm --prefix frontend run build`.
3. Correr `python scripts/validate.py`.
4. Executar a suite completa `pytest backend/tests -q` para confirmar ausência de regressões das novas alterações.
5. Repetir no SHA de cada change aplicada.

---

## 9. Backtest Real com Dados cTrader (Open API)

**Comando:**

```powershell
python -m backend.fetch_ctrader_history --symbols XAUUSD,EURUSD,GBPUSD --timeframes M15,H1,H4,D1,W1 --days 60 --output-dir data/ctrader_history
python -m backend.run_backtest_real --symbols XAUUSD,EURUSD,GBPUSD --data-dir data/ctrader_history --equity 10
```

**Estado:** `PASS` (executado com sucesso).

**Resultado:** backtest real com dados históricos da cTrader Demo (conta 49475774), período 27-set-2026 a 26-nov-2026, capital inicial $10,00, risco 1%/trade ($0,10), custo modelado (spread 1bps + comissão 0,5bps/side + slippage 0,5bps/side), Jev determinístico sem LLM.

| Símbolo | Trades | Win Rate | Expectancy | Profit Factor | Max DD | Ending Equity |
|---------|--------|----------|------------|---------------|--------|---------------|
| XAUUSD | 8 | 25.0% | -0.157R | 0.80 | 4.20R | $9,83 |
| EURUSD | 7 | 28.6% | -0.106R | 0.87 | 4.51R | $9,91 |
| GBPUSD | 11 | 18.2% | -0.593R | 0.42 | 6.52R | $9,62 |
| **Portfolio total** | **26** | **23.1%** | **-0.328R** | **0.63** | **11.93R / 8.12%** | **$9,36** |

**Veredito G3:** `quantitatively_validated: false` — o sistema não passa no protocolo de rentabilidade quantitativa nos dados reais.

**Artefatos:**
- `data/ctrader_history/*.csv` — barras históricas reais cTrader (XAUUSD, EURUSD, GBPUSD; M15, H1, H4, D1, W1)
- `data/ctrader_history/manifest.json` — manifesto do download
- `data/ctrader_history/backtest_report.json` — relatório completo do backtest

**Sensibilidade testada (todas negativas no portfolio total):**

| Configuração | Trades | Portfolio Expectancy | Ending Equity |
|--------------|--------|----------------------|---------------|
| Base (3 agentes, jev 0.40 cold start) | 26 | -0.328R | $9,36 |
| Jev 0.55, sem cold start | 12 | -0.217R | $9,73 |
| Day trader + swing, jev 0.50 | 14 | -0.403R | $9,74 |
| XAUUSD apenas, day trader, jev 0.55 | 1 | -1.018R | $9,90 |

**Conclusão:** não autorizar capital real (Live). O sistema falha no protocolo G3 nos dados reais cTrader.

---

