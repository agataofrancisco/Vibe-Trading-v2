# 02 — Protocolo Quantitativo Pré-Registado (G3)

**Data:** 26 de novembro de 2026
**Estado:** `PRE_REGISTERED` — não executado; não há resultado de rentabilidade nesta data.
**Regra:** este protocolo é fixado **antes** de observar o holdout. Alterações exigem nova versão e justificação escrita.

---

## 1. Hipótese

> O pipeline determinístico (agentes → score local → Risk Gate) com custos realistas produz expectancy líquida positiva fora da amostra em XAUUSD, EURUSD e GBPUSD; o Jev externo e o analista DeepSeek só são promovidos se acrescentarem valor incremental mensurável.

Hipóteses nulas:
- H0a: expectancy líquida ≤ 0.
- H0b: o modo híbrido não supera o baseline determinístico.
- H0c: o resultado é explicado por leakage, seleção ou custos subestimados.

---

## 2. Universo e dados

| Item | Definição inicial |
|---|---|
| Instrumentos | XAUUSD, EURUSD, GBPUSD (universo documentado; não é recomendação) |
| Timeframes de trigger | M1 (scalper), M15 (day_trader), H4 (swing) |
| Contexto | M5, H1, H4, D1, W1 conforme agente |
| Fonte | cTrader Demo, read-only, barras fechadas |
| Período alvo | 12–24 meses quando disponível; alargar H1/H4/D1 antes de M1 |
| Dados em falta | Excluir do cálculo; reportar `missingness`; nunca preencher com futuro |
| Cache | Versionado por hash, intervalo e `source` |

**Limitação atual:** M1/M5/M15 têm ~2 meses; H1 ~8 meses; H4/D1/W1 ~1,5 anos. O período será alargado antes da decisão G3.

---

## 3. Label (definição única)

Para cada oportunidade elegível:

- **Entrada:** primeira barra estritamente posterior à decisão, no open (ou next executable quote).
- **Saída:** stop, target, ou fim do horizonte (`5m`, `30m`, `4h`, `1d` conforme estratégia).
- **Label binário:** `1` se target antes de stop dentro do horizonte, líquido de custos; `0` caso contrário.
- **Unresolved:** posição não fechada no fim do período → reportar como censored/MTM; **não** contar como win/loss.
- **Custos:** `spread + 2×commission + 2×slippage` por round-trip; swaps para swing; gaps adversos no open.
- **Mesma barra com SL e TP:** cenário conservador (stop vence); reportar sensibilidade.

Este label é de **investigação**. Não é P(win) de produção até calibração validada.

---

## 4. Desenho experimental

### 4.1 Split cronológico
- **Development:** primeiros 70% cronológicos.
- **Validation:** 15% seguintes (purge/embargo pelo horizonte do label).
- **Holdout final:** últimos 15%, intocado até à decisão.
- **Walk-forward:** rolling/expanding, com purge/embargo; sem sobreposição de labels.

### 4.2 Ablation obrigatória (mesmos snapshots, custos e política)

| Grupo | Componentes |
|---|---|
| A | Estratégias determinísticas, sem IA |
| B | A + score local existente |
| C | B + Jev externo |
| D | B + DeepSeek |
| E | B + Qwen (challenger) |
| F | B + Jev + DeepSeek |
| G | B + Jev + Qwen |
| H | Jev e reasoning em shadow independente (discordância/routing) |
| Baseline | `sma_cross` e no-trade |

**Regra:** nenhum grupo é promovido por retorno bruto. A IA só é ativa se `F/G` superar `B` fora da amostra, com incerteza reportada.

### 4.3 Carteira vs símbolo
- Replay **global** com event queue cronológica, um evento por vez.
- Uma posição líquida por símbolo em MULTI.
- Reservas concorrentes e equity mark-to-market.
- Resultados por símbolo **e** por carteira; não confundir os dois.

---

## 5. Métricas obrigatórias

Por grupo, agente, símbolo, regime e carteira:

| Métrica | Definição |
|---|---|
| Net expectancy (R/trade) | média de `pnl_net_r` |
| Net expectancy por oportunidade | inclui rejeitadas (contrafactual simulado, separado) |
| Profit factor | gross profit R / gross loss R; denominador zero explícito |
| Win rate | wins / resolved |
| Average win/loss | em R |
| Max drawdown | equity e R; time underwater |
| Sharpe/Sortino | frequência e annualization documentadas |
| Sample size | resolved, unresolved, censored |
| Confidence interval | block bootstrap (dependência serial) |
| Calibration | Brier, log loss, reliability, ECE; bins com n |
| Rejection/false rejection | taxa e custo de oportunidade |
| Latency | p50/p95/p99 por agente/modelo |
| Cost | spread/comissão/slippage realizados vs assumidos |
| AI cost | tokens, chamadas, USD por decisão |

---

## 6. Critérios de passagem (fixados antes do holdout)

Para declarar `QUANTITATIVAMENTE_VALIDATED` num grupo:

1. **Expectancy líquida > 0** no holdout, com IC 95% (block bootstrap) que exclua 0.
2. **Profit factor ≥ 1.2** no holdout.
3. **Max drawdown ≤** tolerância pré-aprovada pelo operador (proposta inicial: 15% em research, 10% em paper).
4. **Amostra suficiente** por análise de poder; meta inicial ≥ 300 oportunidades resolvidas por grupo, não 17.
5. **Robustez:** expectancy mantém-se > 0 em stress de custos (spread +50%, slippage +100%, comissão +50%).
6. **Holdout intocado:** nenhuma reoptimização após observação.
7. **Baseline:** `B` não é superado por `A` de forma material; se `A > B`, o score local não é promovido.
8. **IA:** `F/G` só é promovido se superar `B` com IC que exclua 0; caso contrário, fica shadow.

**Relação com o lifecycle existente:** estes critérios G3 são **adicionais** e não substituem os gates de lifecycle já documentados (≥30 fechados em development, ≥20 em holdout, ≥10 em alternate-regime; ≥20 fechados em paper; drawdown máximo 15% em research e 10% em paper). Não reduzir esses mínimos para obter elegibilidade; alterações exigem política versionada, migração e autorização explícita.

Falha de qualquer critério → `DEMO/SHADOW`, resultado negativo reportado. **Não** se ajustam regras de passagem depois de ver os resultados.

---

## 7. Testes de leakage (obrigatórios)

1. **Truncagem causal:** cortar a série em `t`, recalcular features e comparar com o cálculo integral até `t`.
2. **Pivots confirmados:** swing high/low com N barras à direita só disponível após confirmação.
3. **HTF incompleto:** H4/D1/W1 em formação não entram como fechados.
4. **Outcomes:** `recent_expectancy` usa apenas `available_at <= decision_at`.
5. **Cache:** nenhum barras futuras no cache.
6. **Modelos:** anonimizar símbolo/tempo e normalizar candles num experimento separado; confirmar com forward data.
7. **Prefix invariance:** recalcular em cada prefixo e comparar sinais já disponíveis.

---

## 8. Stress e fault injection

- Spread/comissão/slippage elevados; latência de inferência; dados em falta.
- Broker reject, partial fill, gap, rollover, outage, múltiplos símbolos concorrentes.
- DST e sessões (London/New York/UTC).
- Conta/ambiente trocado durante inferência (TOCTOU).
- Provider indisponível (Jev/DeepSeek) → fallback explícito, não silencioso.

---

## 9. Artefactos por experiência

Cada execução produz um manifesto com:

- commit/SHA, `git status`;
- fonte de dados, hashes, intervalo, `missingness`;
- `experiment_id`, `policy_version`, `strategy_version`, `model_id`, `prompt_version`;
- parâmetros, custos, seed, folds, thresholds;
- logs, trades/eventos exportáveis, métricas, falhas;
- comando reproduzível e `output_path`;
- separação `research/` vs `production/`.

Nenhum artefacto de research é usado como evidência Live.

---

## 10. Estado atual vs protocolo

| Requisito | Estado |
|---|---|
| Label único | `MISSING` |
| Split 70/15/15 com purge | `MISSING` |
| Replay global de carteira | `MISSING` |
| Ablation A–G | `MISSING` |
| Custos realizados | `PARTIAL` (modelo existe; sem validação contra broker) |
| Calibração/Brier | `MISSING` |
| Holdout intocado | `MISSING` |
| Amostra ≥300 | `MISSING` (17 trades) |

**Conclusão:** o sistema ainda **não pode** ser declarado rentável. Este protocolo define o que falta para o poder ser, honestamente.
