# Production Readiness — Índice

**Data:** 26 de novembro de 2026
**Brief:** `VIBE_TRADING_MASTER_PROMPT_OPENSPEC_V2.md` v2.1

Este dossier responde a três perguntas separadas:

1. **O que existe e o que está provado?** → `00-audit.md`
2. **Em que ordem se fecha o que falta?** → `01-roadmap.md`
3. **O que teria de acontecer para dizer “rentável”?** → `02-quant-protocol.md`

E mantém a evidência de execução em `tests-evidence.md`.

---

## Documentos

| Documento | Conteúdo |
|---|---|
| `00-audit.md` | Inventário, matriz requisito→estado→evidência→delta→gate, matriz §22.1, integração dos seis documentos, cobertura TA-01…TA-15, GAP-01…12, riscos P0/P1/P2 |
| `01-roadmap.md` | DAG de 12 changes, ondas, critérios de saída, blockers do operador |
| `02-quant-protocol.md` | Protocolo pré-registado: label, split, custos, ablation A–H, métricas, thresholds, leakage |
| `tests-evidence.md` | Comandos, resultados, PASS/FAIL/NOT_RUN/BLOCKED |

---

## Changes OpenSpec

| # | Change | Gate |
|---|---|---|
| 0 | `audit-production-baseline` | G0 |
| 1 | `harden-market-data-and-time` | G1/G2 |
| 2 | `formalize-strategy-registry` | G1/G3 |
| 3 | `harden-risk-and-portfolio` | G1/G2 |
| 4 | `harden-ctrader-execution` | G1/G2/G4 |
| 5 | `implement-model-intelligence-contracts` | G2/G3 |
| 6 | `persist-outcomes-and-calibration` | G3 |
| 7 | `unify-replay-and-quant-evaluation` | G3 |
| 8 | `secure-research-and-promotion` | G1/G5 |
| 9 | `harden-operator-controls-and-observability` | G5 |
| 10 | `validate-demo-shadow-and-production` | G4 |
| 11 | `go-live-eligibility-and-release` | G6 |

A change existente `add-multi-agent-trading` (56/62) permanece aberta e é a base funcional. As 12 changes novas não a substituem.

---

## Regras de leitura

- `VERIFIED` = reproduzido nesta sessão com comando/artefacto.
- `PARTIAL` = existe, mas falta um requisito material.
- `MISSING` = não existe.
- `CONFLICTING` = código e requisito divergem.
- `BLOCKED_EXTERNAL` = depende de autorização/conta/provider.
- `NOT_RUN` = não executado; nunca é `PASS`.

**Nenhum documento deste dossier autoriza capital real.** Live exige G0–G6 e aprovação humana explícita.
