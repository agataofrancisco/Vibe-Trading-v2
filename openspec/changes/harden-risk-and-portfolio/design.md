# Design

## Context

`backend/agents/risk_gate.py` implementa `evaluate_global_risk` com equity/HWM, drawdown, perda diária, exposição, orçamentos por agente, cooldown, perda consecutiva e kill switch. `backend/services/risk_engine.py` valida risco por ordem. `backend/services/quantity_rules.py` deriva quantidade e valida volume. `backend/services/financial_units.py` tem conversões. O `pipeline_replay` aplica `final_risk` uma vez.

O que falta é atomicidade: o gate avalia, mas não reserva. Dois ciclos concorrentes podem ver o mesmo orçamento livre.

## Goals / Non-Goals

**Goals:**

- Uma única autorização financeira, com reserva atómica e idempotente.
- Sizing correto por instrumento.
- Fator Jev e Risk Gate aplicados uma vez.
- Fail-closed e testes de concorrência.

**Non-Goals:**

- Substituir o `risk_engine` por um novo motor.
- Introduzir correlação dinâmica sofisticada na primeira fase.
- Alterar limites Live sem aprovação do operador.

## Decisions

### 1. Contrato de autorização único

`RiskAuthorization` inclui `policy_version`, `account_id`, `environment`, `symbol`, `snapshot_id`, `proposal_id`, `quantity`, `reservation_id`, `expires_at` e `reason_codes`.

**Porquê:** o boundary final precisa de validar tudo num só lugar para evitar TOCTOU.

### 2. Reserva atómica

`reserve()` grava uma reserva com estado `RESERVED`; `settle()` converte em risco consumido; `release()` liberta. Operações idempotentes por `reservation_id`.

**Porquê:** sem reserva, o orçamento é apenas informativo.

### 3. Fator único

O `size_multiplier` do Jev entra no `requested_risk`; o Risk Gate aplica o seu próprio multiplicador uma vez; o bridge não reaplica.

**Porquê:** GAP-03 do brief.

### 4. Sizing por instrumento

`loss_per_unit = stop_distance × contract_multiplier × quote_to_account + cost_per_unit + slippage_allowance`; round down para o step; nunca round up para o mínimo.

**Porquê:** XAUUSD e índices não usam pip value FX.

### 5. Fail-closed

Se falta equity, exposição, spread, estado de posição ou conversão, rejeitar.

**Porquê:** o brief proíbe falsa precisão.

### 6. Kill switch independente

Bloqueia novas entradas, cancela pending entries quando a política aprovar, mantém proteção e close seguro.

**Porquê:** uma posição aberta não pode ficar sem proteção por causa do switch.

## Architecture

```mermaid
sequenceDiagram
  participant O as Orchestrator
  participant R as Risk Gate
  participant DB as Reservation Store
  participant E as Execution
  O->>R: authorize(proposal, account, snapshot)
  R->>DB: reserve(reservation_id, risk)
  DB-->>R: RESERVED
  R-->>O: approved + reservation_id
  O->>E: dispatch(intent, reservation_id)
  E->>DB: settle(reservation_id)
  E-->>O: fill/reject
  O->>DB: release(reservation_id) on cancel
```

## Failure handling

- Reserva expirada → não dispatch; libertar.
- Broker timeout → manter reserva até estado esclarecido; reconciliar antes de retry.
- Partial fill → ajustar risco consumido; não libertar o total.
- Conta mudou → invalidar candidato e reserva.
- DB indisponível → bloquear novas entradas; manter proteção.

## Risks / Trade-offs

| Risco | Mitigação |
|---|---|
| Deadlock/lock contention | Lock por conta/símbolo e timeout |
| Reserva órfã | Expiry e reconciliação periódica |
| Regressão no risk_engine | Testes existentes + novos de concorrência |
| Limites Live errados | Perfil Live separado, aprovado pelo operador |

## Migration Plan

1. Adicionar tabela e contrato sem alterar o gate.
2. Ativar reserva em modo shadow (regista, não bloqueia).
3. Ativar bloqueio em Demo.
4. Ativar em Live apenas após G3/G5.
5. Reexecutar testes de risco e replay.

**Rollback:** desativar reserva por flag; o gate antigo continua.

## Open Questions

- Qual o TTL de reserva por timeframe?
- O perfil Live inicial deve usar 0.25%/1% ou os defaults atuais?
- Correlação dinâmica entra na v1 ou fica para v2?
