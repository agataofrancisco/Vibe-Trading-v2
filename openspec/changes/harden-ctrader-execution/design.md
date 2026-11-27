# Design

## Context

O `execution_engine` já bloqueia entradas quando o inventário do broker não é verificável, tem `submission_reserved` e reconciliação. O `reconciler`, `position_truth`, `protection_safety` e `close_safety` cobrem parte do ciclo. O que falta é formalizar estados, provar idempotência e recuperação com contract tests reais.

## Goals / Non-Goals

**Goals:**

- Ciclo de vida monotónico e auditável.
- Nenhuma posição sem proteção verificada.
- Recuperação segura após restart/reconnect/timeout.
- Single-writer.

**Non-Goals:**

- Introduzir um segundo reactor ou microserviço.
- Alterar a semântica de arm Live.
- Fazer trading Live em testes.

## Decisions

### 1. Intenção durável antes do envio

Persistir `order_intent` com `clientOrderId`, conta, ambiente, símbolo, quantidade, SL/TP e correlação antes de enviar.

**Porquê:** um crash após o envio não pode perder a intenção.

### 2. ACK ≠ fill

O estado só avança para `FILLED` com evento de execução/deal confirmado; ACK é `ACKNOWLEDGED`.

**Porquê:** o brief exige não confundir acknowledgment com fill.

### 3. Proteção verificada

Após fill, confirmar SL/TP efetivos, direção, quantidade e trigger method. Se falhar, bloquear novas entradas e aplicar política protetora.

**Porquê:** stop normal não garante limite absoluto, mas a ausência de stop é incidente.

### 4. Reconciliação antes de retry

Antes de reenviar, reconciliar com o broker. Estado ambíguo → não resubmit.

**Porquê:** o broker é a verdade de posição real.

### 5. Fencing single-writer

Lease com fencing token; um worker sem lease não executa.

**Porquê:** múltiplas réplicas não podem duplicar ordens.

### 6. Gestão independente de IA

Position Manager determinístico para trailing/stop moves/exit; sem LLM.

**Porquê:** o brief proíbe IA em exits de emergência.

## Architecture

```mermaid
stateDiagram-v2
  [*] --> CREATED
  CREATED --> VALIDATED
  VALIDATED --> RESERVED
  RESERVED --> DISPATCHED
  DISPATCHED --> ACKNOWLEDGED
  DISPATCHED --> REJECTED
  ACKNOWLEDGED --> PARTIALLY_FILLED
  ACKNOWLEDGED --> FILLED
  PARTIALLY_FILLED --> FILLED
  FILLED --> PROTECTION_VERIFIED
  FILLED --> PROTECTION_FAILED
  PROTECTION_VERIFIED --> MANAGED
  MANAGED --> CLOSED
  CLOSED --> SETTLED
  DISPATCHED --> UNKNOWN
  UNKNOWN --> RECOVERY_REQUIRED
```

## Failure handling

- Timeout → `UNKNOWN`; reconciliar antes de qualquer retry.
- Proteção rejeitada → `PROTECTION_FAILED`; bloquear entradas, tentar reparação limitada, alertar.
- Broker disconnect → manter posição; broker-side protection é crítica.
- Evento duplicado → dedup por ID broker-scoped.
- Conta trocada → invalidar pedidos e resubscribe.

## Risks / Trade-offs

| Risco | Mitigação |
|---|---|
| Contract tests exigem SDK real | Fixtures de mensagens protobuf + smoke Demo autorizado |
| Latência de reconciliação | Reconcile periódico e em eventos críticos |
| Complexidade de estados | Projeção append-only e testes de transição |
| Falsa sensação de proteção | Verificação explícita e incidente se ausente |

## Migration Plan

1. Adicionar estados e persistência sem alterar o fluxo.
2. Ativar verificação de proteção em shadow.
3. Ativar bloqueio em Demo.
4. Contract tests com mensagens reais.
5. Live só após G4/G5.

**Rollback:** desativar a verificação estrita; o fluxo antigo permanece.

## Open Questions

- Qual o lease TTL e o mecanismo de fencing no host atual?
- O operador autoriza smoke Demo para contract tests?
