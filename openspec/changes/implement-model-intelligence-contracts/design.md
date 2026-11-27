# Design

## Context

`jev.py` calcula `sigmoid(-2.2 + 1.5*quality + 1.2*confidence + 0.5*regime + 0.3*session + 0.3*volatility + 0.2*spread + 0.6*recent_expectancy)`. `jev_llm.py` usa `typesafe/jev-1.14` e `/alpha/decisions`. `llm_analyst.py` usa `deepseek/deepseek-v4.1-flash-1017`, remove `_PRICE_KEYS` e devolve `AnalystVerdict`. `orchestrator.py` seleciona uma proposta. `runtime.py` compõe.

O que falta é separação conceptual explícita, modos formais e uma truth table testada.

## Goals / Non-Goals

**Goals:**

- Rótulos e contratos distintos para score, Jev e analista.
- Modos shadow/active auditáveis.
- Composição monotónica e testada.
- Falha segura sem bloquear proteção.

**Non-Goals:**

- Trocar de modelo por benchmark externo.
- Deixar o modelo gerar preços, direção ou tamanho.
- Ativar IA em Live sem evidência.

## Decisions

### 1. Três componentes, três contratos

- `LocalScorer`: determinístico, heurístico, sem rede.
- `JevDecisionProvider`: typed questions, resposta validada, sem chat.
- `ReasoningProvider`: JSON strict, price-free, advisory.

**Porquê:** GAP-01 e GAP-02.

### 2. Perguntas Jev independentes

`regime`, `setup_coherence`, `strategy_fit`, `timeframe_conflict`, `evidence_sufficient`, `advisory_action`, `needs_reasoning`. Não perguntar “BUY ou SELL agora?”. Não tratar confidence de coerência como P(win).

**Porquê:** o brief define estas perguntas e proíbe multiplicar probabilidades correlacionadas.

### 3. Modos explícitos

`DETERMINISTIC`, `JEV_SHADOW`, `ANALYST_SHADOW`, `HYBRID_SHADOW`, `JEV_ACTIVE`, `ANALYST_ACTIVE`, `HYBRID_ACTIVE`. Shadow regista e não influencia.

**Porquê:** permite ablation e evita promoção implícita.

### 4. Composição monotónica

`risk_multiplier = min(1, jev_multiplier, analyst_multiplier)`; `final_action` não pode melhorar um hard reject; cada fator uma vez.

**Porquê:** o brief exige truth table e monotonicidade.

### 5. Falha segura

Se o provider falhar e não houver fallback aprovado, bloquear novas entradas dependentes desse modo; manter gestão de posições.

**Porquê:** TA-04.

### 6. Estado price-free

O analista recebe distâncias em R/ATR, IDs de níveis, features e conflitos; não recebe OHLC absoluto, entry/SL/TP nem conta.

**Porquê:** preservar o boundary existente.

## Architecture

```mermaid
flowchart LR
  P[Proposal] --> LS[LocalScorer]
  P --> JP[JevDecisionProvider]
  P --> RP[ReasoningProvider]
  LS --> COMP[Composition]
  JP --> COMP
  RP --> COMP
  COMP --> ORCH[Orchestrator]
  ORCH --> RG[Risk Gate]
  LS -.shadow.-> LOG[(Decision log)]
  JP -.shadow.-> LOG
  RP -.shadow.-> LOG
```

## Failure handling

- Jev timeout → local score preservado se fallback aprovado; senão bloquear entradas dependentes.
- Analista indisponível → `analyst_fallback`; não upgrade.
- Resposta inválida → rejeitar e registar; não fazer parsing permissivo.
- Custo/latência acima do budget → breaker.

## Risks / Trade-offs

| Risco | Mitigação |
|---|---|
| Latência/custo | Cache, breaker, budget, prefilters |
| Modelo inventa factos | Prompt versionado, schema strict, evidence IDs |
| Composição ambígua | Truth table e testes de todas as combinações |
| Drift de modelo | Model ID pinado; alias mutável não é release |

## Migration Plan

1. Renomear/separar contratos com compatibilidade.
2. Mapear `deterministic|hybrid|llm` para os novos modos.
3. Adicionar shadow logging.
4. Testar truth table.
5. Só depois permitir `*_ACTIVE` com evidência.

**Rollback:** voltar ao modo `deterministic`; nenhuma posição é fechada.

## Open Questions

- Qual o budget mensal aprovado para Jev/DeepSeek?
- Qwen entra já como challenger ou fica para a ablation da Onda 3?
