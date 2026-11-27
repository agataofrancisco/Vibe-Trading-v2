# 01 — Roadmap de Produção e Rentabilidade

**Data:** 26 de novembro de 2026
**Fonte canónica de histórico:** `docs/TRADEAGENT_ROADMAP.md` (não duplicar; este documento apenas ordena o trabalho novo)
**Brief:** `VIBE_TRADING_MASTER_PROMPT_OPENSPEC_V2.md` v2.1
**Auditoria:** `00-audit.md`

---

## 1. Princípios de execução

1. **Evidência antes de conclusão.** Nenhum item fecha sem comando, resultado, commit e artefacto.
2. **Menor alteração coerente.** Não reescrever o que já funciona; estender com compatibilidade.
3. **Fail-closed.** Se falta auth, conta, dados ou estado do broker, bloquear novas entradas e manter proteção.
4. **Research ≠ produção.** Flags de relaxamento (`--loss-streak-limit 0`, `--jev-min-probability 0.40`) ficam etiquetadas e bloqueadas em Live.
5. **Sem auto-promoção.** Nenhum modelo, coeficiente, threshold ou política sobe para Live sem change, replay, shadow e aprovação humana.
6. **Demo primeiro.** Live só após G0–G6 e autorização humana explícita, fora do agente.

---

## 2. DAG de dependências

```mermaid
flowchart TD
  A[audit-production-baseline] --> B[harden-market-data-and-time]
  A --> C[formalize-strategy-registry]
  B --> D[harden-risk-and-portfolio]
  C --> D
  D --> E[harden-ctrader-execution]
  B --> F[implement-model-intelligence-contracts]
  C --> F
  D --> F
  F --> G[persist-outcomes-and-calibration]
  C --> H[unify-replay-and-quant-evaluation]
  D --> H
  E --> H
  F --> H
  G --> H
  C --> I[secure-research-and-promotion]
  H --> I
  D --> J[harden-operator-controls-and-observability]
  E --> J
  F --> J
  H --> K[validate-demo-shadow-and-production]
  I --> K
  J --> K
  K --> L[go-live-eligibility-and-release]
```

**Regra:** uma change só é aplicada quando as suas dependências estiverem `CODE_COMPLETE` e validadas no SHA atual.

---

## 3. Changes e critérios de saída

| Ordem | Change ID | Depende de | Critério de saída (evidence) | Gate |
|---|---|---|---|---|
| 0 | `audit-production-baseline` | — | `00-audit.md`, `01-roadmap.md`, `02-quant-protocol.md`, baseline de testes com resultado | G0 |
| 1 | `harden-market-data-and-time` | audit | Snapshot/feature com `event_time`/`available_at`/`definition_version`; testes de truncagem causal; DST | G1/G2 |
| 2 | `formalize-strategy-registry` | audit | Manifesto composto `strategy+model+policy`; detectores causais; versões imutáveis | G1/G3 |
| 3 | `harden-risk-and-portfolio` | 1,2 | Reserva atómica `reserve/release/settle`; fator único; monotonicidade; concorrência | G1/G2 |
| 4 | `harden-ctrader-execution` | 3 | Contract tests SDK; idempotência durável; proteção verificada; recovery Demo | G1/G2/G4 |
| 5 | `implement-model-intelligence-contracts` | 1,2,3 | `local_score` vs `jev_external` separados; analista versionado; shadow logging; sem upgrade | G2/G3 |
| 6 | `persist-outcomes-and-calibration` | 5 | Outbox durável; dedup; maturação; calibração com Brier/reliability | G3 |
| 7 | `unify-replay-and-quant-evaluation` | 2,3,4,5,6 | Replay global de carteira; custos; ablation A–G; holdout; stress | G3 |
| 8 | `secure-research-and-promotion` | 2,7 | Sandbox de SO ou bloqueio explícito; promoção com hash/operador | G1/G5 |
| 9 | `harden-operator-controls-and-observability` | 3,4,5 | Auth fail-closed; RBAC mínimo; métricas; alertas; runbooks | G5 |
| 10 | `validate-demo-shadow-and-production` | 7,8,9 | Shadow em dados não vistos; Demo autorizada; fault injection; `tests-evidence.md` | G4 |
| 11 | `go-live-eligibility-and-release` | 10 | `GO_LIVE_REPORT.md`; release desarmada; G6 humano | G6 |

---

## 4. Relação com a change existente

`add-multi-agent-trading` (56/62) permanece **aberta** e é a base funcional. Não arquivar enquanto:

- 9.3 (paper com `multi_agent_enabled=true` e `ctrader_autotrade=false`) não estiver validada;
- 9.4 (Demo com auto-trade e kill switch) não estiver validada;
- 10.4 (ranking de oportunidades entre ativos), 10.5 (política de custo/regime), 10.6 (vista de oportunidade), 10.7 (paper com volumes mínimos reais) não estiverem concluídas ou explicitamente diferidas.

As novas changes **não substituem** a existente. A change `unify-replay-and-quant-evaluation` absorve 10.4/10.5/10.6/10.7 como requisitos de avaliação; a `validate-demo-shadow-and-production` absorve 9.3/9.4.

---

## 5. Ondas de trabalho (para não bloquear tudo)

### Onda 1 — Correção e segurança (G0/G1)
`audit-production-baseline` → `harden-market-data-and-time` → `harden-risk-and-portfolio` → `harden-ctrader-execution`.

Objetivo: eliminar leakage, provar sizing/reserva e garantir que nenhuma posição fica sem proteção.

### Onda 2 — Inteligência e memória (G2/G3)
`implement-model-intelligence-contracts` → `persist-outcomes-and-calibration` → `formalize-strategy-registry`.

Objetivo: separar score local de Jev, versionar política, tornar outcomes duráveis e calibráveis.

### Onda 3 — Prova quantitativa (G3)
`unify-replay-and-quant-evaluation` + `02-quant-protocol.md`.

Objetivo: provar ou refutar edge líquido com carteira, custos, holdout e ablation. **Sem esta onda, não há base para dizer “rentável”.**

### Onda 4 — Operação e release (G4/G5/G6)
`secure-research-and-promotion` → `harden-operator-controls-and-observability` → `validate-demo-shadow-and-production` → `go-live-eligibility-and-release`.

Objetivo: operar em Demo sem incidentes, com auth, alertas, runbooks e dossier. Live desarmado até decisão humana.

---

## 6. Critérios de rentabilidade (resumo; detalhe em `02-quant-protocol.md`)

Não há garantia de lucro. A alegação “rentável” só pode ser feita se, **fora da amostra e após custos**:

1. expectancy líquida por trade > 0 com intervalo de confiança que exclua 0 (block bootstrap);
2. profit factor > 1.2 com denominador não vazio;
3. max drawdown dentro da tolerância pré-aprovada;
4. amostra suficiente por análise de poder (não 17 trades);
5. resultados robustos a stress de spread/comissão/slippage;
6. baseline sem IA não supera o modo híbrido (se superar, a IA não é promovida);
7. holdout final intocado até à decisão.

Se qualquer critério falhar, o estado permanece `DEMO/SHADOW` e o resultado negativo é reportado.

---

## 7. Blockers e decisões que exigem o operador

| Decisão | Porque é do operador | Default seguro |
|---|---|---|
| Autorizar E2E Demo (9.4) | Cria exposição real simulada | Bloqueado |
| Autorizar smoke pago Jev/DeepSeek | Custo externo | Bloqueado |
| Validar `DATABASE_URL` Aiven | Infraestrutura externa | Fallback local |
| Aprovar política Live (risco, instrumentos, cap) | Decisão financeira | Não aplicável |
| Aprovar holdout/thresholds G3 | Evita p-hacking | Pré-registado, não executado |
| Autorizar release/arm Live | Autoridade humana | Desarmado |

---

## 8. Próximo passo permitido

Depois de o operador revisar este roadmap:

1. Aplicar `harden-market-data-and-time` (Onda 1) — não requer credenciais Live.
2. Em paralelo, `formalize-strategy-registry` — não requer broker.
3. Só depois `harden-risk-and-portfolio` e `harden-ctrader-execution`.

Não aplicar a Onda 3 antes de a Onda 1 estar fechada; caso contrário, o replay mede um sistema que ainda pode ter leakage ou sizing incorreto.
