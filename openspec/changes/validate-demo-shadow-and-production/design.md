# Design

## Context

A change `add-multi-agent-trading` tem 9.3 e 9.4 abertas. O brief v2.1 exige G4: shadow em dados não vistos, Demo com fills reais simulados, proteção, restart, reconciliação, métricas e incidente recovery. A duração/amostra devem ser aprovadas antes; se faltarem, o estado é `BLOCKED`.

## Goals / Non-Goals

**Goals:**

- Provar que o sistema opera em Demo sem ordens duplicadas e com proteção.
- Provar recuperação após restart/outage.
- Produzir evidência auditável.

**Non-Goals:**

- Executar ordens Live.
- Fabricar exposição para “testar”.
- Substituir a decisão humana de G6.

## Decisions

### 1. Shadow primeiro

Shadow em dados não vistos, sem ordens, antes de Demo.

**Porquê:** mede decisões sem risco operacional.

### 2. Demo só com autorização

A Demo é explicitamente autorizada e identificada; sem autorização, `BLOCKED_EXTERNAL`.

**Porquê:** o brief proíbe E2E automático.

### 3. Posição natural

Não criar exposição artificial; aguardar uma posição naturalmente qualificada ou marcar bloqueio.

**Porquê:** 22.8.

### 4. Fault injection obrigatória

Rede, clock, DB, provider, broker, shutdown, ordering, concorrência.

**Porquê:** 17.

### 5. Evidência com NOT_RUN

`tests-evidence.md` distingue PASS/FAIL/NOT_RUN e inclui comandos e ambiente.

**Porquê:** não inventar resultados.

### 6. Rollback com posição aberta

Desativar MULTI com posição aberta devolve 409/guard e exige flatten/reconcile autorizado; nunca fecha implicitamente.

**Porquê:** TA-11.

## Architecture

```mermaid
flowchart LR
  SH[Shadow unseen] --> PAP[Paper local]
  PAP --> DEMO[Demo authorized]
  DEMO --> FI[Fault injection]
  FI --> EV[tests-evidence.md]
  EV --> G4[G4 gate]
```

## Failure handling

- Sem posição qualificada → `BLOCKED_EXTERNAL`; cobrir com fault injection.
- Broker disconnect → posição protegida no broker; alerta.
- Restart → reconciliar antes de novas entradas.
- Rollback com posição → 409 e gestão protetora.

## Risks / Trade-offs

| Risco | Mitigação |
|---|---|
| Demo sem posição natural | Bloqueio explícito, sem fabricar |
| Custo de tempo | Amostra aprovada antes |
| Incidente em Demo | Runbooks e kill switch |
| Evidência fraca | PASS/FAIL/NOT_RUN e artefactos |

## Migration Plan

1. Shadow.
2. Paper local.
3. Demo autorizada.
4. Fault injection.
5. Relatório e G4.

**Rollback:** desativar MULTI; proteger posições; reconciliar.

## Open Questions

- Qual a duração/amostra mínima de shadow/Demo que o operador aprova?
- O operador autoriza a Demo nesta fase?
