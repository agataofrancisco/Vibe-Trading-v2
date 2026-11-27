# Design

## Context

`pipeline_replay.py` tem `CostModel`, `_run_cycle`, `_resolve_pipeline_trade`, `_equity_metrics` e `replay_pipeline_walk_forward(symbol, …)`. `walk_forward.py` e `replay.py` completam o harness. `scripts/backtest_multi_agent_pipeline.py` itera símbolos e escreve JSON em `docs/research/`.

O desenho atual é correto para um símbolo, mas não para carteira. A correção é arquitetural, não um flag.

## Goals / Non-Goals

**Goals:**

- Replay global de carteira com reservas e equity MTM.
- Custos realistas e sem dupla contagem.
- Walk-forward com purge/embargo e holdout.
- Ablation e manifesto reproduzível.

**Non-Goals:**

- Prometer rentabilidade.
- Otimizar parâmetros no holdout.
- Adicionar ticks/L2 pagos.

## Decisions

### 1. Event queue global

Uma fila única ordenada por `event_time` para todos os símbolos/timeframes. O motor avança um evento de cada vez; nunca esgota um símbolo antes dos outros.

**Porquê:** GAP-04 e requisito 12.1.

### 2. Entrada no próximo quote executável

O sinal no close não preenche no mesmo close; entra no open da barra seguinte ou no próximo quote, com latência configurável.

**Porquê:** evita fill otimista.

### 3. Custos sem dupla contagem

`total_bps = spread_bps + 2*commission_bps + 2*slippage_bps`; se o spread já está no bid/ask, não somar de novo.

**Porquê:** o brief alerta para dupla contagem.

### 4. Unresolved com MTM

Posições abertas no fim do período são reportadas com mark-to-market e política de fim; não são apagadas.

**Porquê:** excluir unresolved inflaciona o resultado.

### 5. Purge/embargo

Separar treino/validação/teste pelo horizonte do label; holdout final intocado.

**Porquê:** evita overlap e overfitting.

### 6. Ablation com a mesma lista de oportunidades

Grupos A–H usam os mesmos snapshots e custos; a única diferença é o componente de IA.

**Porquê:** comparação emparelhada.

### 7. Perfis research vs production

Flags de relaxamento são etiquetadas e recusadas em Live.

**Porquê:** GAP-05 e 12.4.

## Architecture

```mermaid
flowchart TD
  EV[Global event queue] --> SNAP[Snapshot at event_time]
  SNAP --> AG[Agents]
  AG --> SCORE[Local scorer]
  SCORE --> AI[Optional Jev/analyst]
  AI --> ORCH[Orchestrator]
  ORCH --> RISK[Risk Gate + reservation]
  RISK --> FILL[Fill model]
  FILL --> OUT[Outcome]
  OUT --> QUEUE[Outcome available_at]
  QUEUE --> EV
```

## Failure handling

- Dados em falta → excluir evento e reportar.
- Broker reject/partial → modelar e reportar.
- Gap → fill no open adverso.
- Fim do período → MTM e censored.

## Risks / Trade-offs

| Risco | Mitigação |
|---|---|
| Replay mais lento | Eventos agregados e cache |
| Complexidade de carteira | Testes de invariantes e paridade com símbolo único |
| Resultado pior | Reportar honestamente; não relaxar risco |
| Ablation custosa | Cache de avaliações e budget aprovado |

## Migration Plan

1. Manter o replay por símbolo como modo de compatibilidade.
2. Adicionar o motor global e comparar num símbolo.
3. Alargar a multi-símbolo.
4. Implementar ablation.
5. Fixar o protocolo G3 e executar.

**Rollback:** voltar ao modo por símbolo; nenhum dado é apagado.

## Open Questions

- Qual o período e universo mínimos aprovados pelo operador?
- Qual o budget para chamadas de IA na ablation?
