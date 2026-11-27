# Caminhos dos Dados Usados no Backtest Real cTrader

**Data:** 26 de novembro de 2026  
**Repositório:** `Vibe-Trading v2`  
**Commit de referência:** `c8d98b9` + alterações locais não commitadas

> Todos os arquivos abaixo estão no diretório de trabalho do repositório:
> `C:\Users\estud\OneDrive\Documents\Guitchi Habi\Vibe-Trading v2`

---

## 1. Diretório de Dados (Cache das Barras Históricas)

```
data/ctrader_history/
```

Este diretório contém os CSVs baixados da cTrader Open API (conta Demo 49475774). Cada arquivo tem colunas: `timestamp, open, high, low, close, volume`.

### 1.1 Barras Históricas (15 arquivos CSV)

| Caminho | Símbolo | Timeframe | Barras | Período |
|---------|---------|-----------|--------|---------|
| `data/ctrader_history/XAUUSD_M15.csv` | XAUUSD | M15 | 4 038 | 27-set-2026 → 26-nov-2026 |
| `data/ctrader_history/XAUUSD_H1.csv` | XAUUSD | H1 | 1 010 | 27-set-2026 → 26-nov-2026 |
| `data/ctrader_history/XAUUSD_H4.csv` | XAUUSD | H4 | 771 | 31-mai-2026 → 26-nov-2026 |
| `data/ctrader_history/XAUUSD_D1.csv` | XAUUSD | D1 | 1 060 | 18-out-2022 → 24-nov-2026 |
| `data/ctrader_history/XAUUSD_W1.csv` | XAUUSD | W1 | 214 | 16-out-2022 → 15-nov-2026 |
| `data/ctrader_history/EURUSD_M15.csv` | EURUSD | M15 | 4 220 | 27-set-2026 → 26-nov-2026 |
| `data/ctrader_history/EURUSD_H1.csv` | EURUSD | H1 | 1 055 | 27-set-2026 → 26-nov-2026 |
| `data/ctrader_history/EURUSD_H4.csv` | EURUSD | H4 | 773 | 31-mai-2026 → 26-nov-2026 |
| `data/ctrader_history/EURUSD_D1.csv` | EURUSD | D1 | 1 067 | 18-out-2022 → 24-nov-2026 |
| `data/ctrader_history/EURUSD_W1.csv` | EURUSD | W1 | 214 | 16-out-2022 → 15-nov-2026 |
| `data/ctrader_history/GBPUSD_M15.csv` | GBPUSD | M15 | 4 220 | 27-set-2026 → 26-nov-2026 |
| `data/ctrader_history/GBPUSD_H1.csv` | GBPUSD | H1 | 1 055 | 27-set-2026 → 26-nov-2026 |
| `data/ctrader_history/GBPUSD_H4.csv` | GBPUSD | H4 | 773 | 31-mai-2026 → 26-nov-2026 |
| `data/ctrader_history/GBPUSD_D1.csv` | GBPUSD | D1 | 1 067 | 18-out-2022 → 24-nov-2026 |
| `data/ctrader_history/GBPUSD_W1.csv` | GBPUSD | W1 | 214 | 16-out-2022 → 15-nov-2026 |

### 1.2 Manifesto do Download

```
data/ctrader_history/manifest.json
```

Contém metadados de cada download: conta, símbolo, symbol_id, dígitos, timeframe, número de barras, timestamp inicial e final.

---

## 2. Relatórios de Backtest (Gerados)

| Caminho | Conteúdo |
|---------|----------|
| `data/ctrader_history/backtest_report.json` | Relatório completo do backtest base (3 símbolos, Jev 0.40 cold start) |
| `data/ctrader_history/sensitivity_jev055.json` | Sensibilidade: Jev 0.55, sem cold start |
| `data/ctrader_history/sens_day_swing_050.json` | Sensibilidade: day_trader + swing, Jev 0.50 |
| `data/ctrader_history/sens_xau_day_only_055.json` | Sensibilidade: XAUUSD apenas, day_trader, Jev 0.55 |

---

## 3. Scripts que Produzem e Consomem os Dados

| Caminho | Função |
|---------|--------|
| `backend/fetch_ctrader_history.py` | Baixa barras históricas da cTrader Open API e grava os CSVs acima |
| `backend/run_backtest_real.py` | Carrega os CSVs acima e executa o backtest completo (agentes → Jev → Orchestrator → Risk Gate) |

---

## 4. Como Reproduzir o Download dos Dados

```powershell
# Executar a partir da raiz do repositório
python -m backend.fetch_ctrader_history `
  --symbols XAUUSD,EURUSD,GBPUSD `
  --timeframes M15,H1,H4,D1,W1 `
  --days 60 `
  --output-dir data/ctrader_history
```

Requer credenciais configuradas (`CTRADER_CLIENT_ID`, `CTRADER_CLIENT_SECRET`, `CTRADER_ACCESS_TOKEN`, `CTRADER_ACCOUNT_ID`) via Windows Credential Manager ou `backend/.env`.

---

## 5. Como Executar o Backtest

```powershell
# Configuração base (o resultado reportado: -6,38% sobre $10,00)
python -m backend.run_backtest_real `
  --symbols XAUUSD,EURUSD,GBPUSD `
  --data-dir data/ctrader_history `
  --equity 10
```

---

## 6. Resumo dos Resultados (para referência rápida)

| Símbolo | Trades | Win Rate | Expectancy | Profit Factor | Max DD | Ending Equity |
|---------|--------|----------|------------|---------------|--------|---------------|
| XAUUSD | 8 | 25.0% | -0.157R | 0.80 | 4.20R | $9,83 |
| EURUSD | 7 | 28.6% | -0.106R | 0.87 | 4.51R | $9,91 |
| GBPUSD | 11 | 18.2% | -0.593R | 0.42 | 6.52R | $9,62 |
| **Portfolio total** | **26** | **23.1%** | **-0.328R** | **0.63** | **11.93R / 8.12%** | **$9,36** |

**REMAINING TOTAL: $9,36** (de $10,00) — retorno de **-6,38%**  
**Veredito G3:** `quantitatively_validated: false` — não autorizar capital real.
