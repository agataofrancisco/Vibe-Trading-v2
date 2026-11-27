# Spec Delta

## Purpose

Garantir que ordens cTrader têm ciclo de vida auditável, idempotência durável, proteção verificada e recuperação segura.

## ADDED Requirements

### Requirement: Monotonic order lifecycle

O sistema SHALL representar cada ordem com um estado monotónico e transições append-only, incluindo `CREATED`, `VALIDATED`, `RESERVED`, `DISPATCHED`, `ACKNOWLEDGED`, `PARTIALLY_FILLED`, `FILLED`, `PROTECTION_VERIFIED`, `MANAGED`, `CLOSED` e `SETTLED`, e estados alternativos `REJECTED`, `CANCELLED`, `EXPIRED`, `UNKNOWN`, `RECOVERY_REQUIRED` e `PROTECTION_FAILED`.

#### Scenario: Acknowledgment is not a fill

- **GIVEN** uma ordem com ACK do broker
- **WHEN** ainda não há evento de execução/deal
- **THEN** o estado é `ACKNOWLEDGED`
- **AND** não é tratado como `FILLED`

#### Scenario: Invalid transition

- **GIVEN** uma ordem em `CREATED`
- **WHEN** se tenta transitar diretamente para `CLOSED`
- **THEN** a transição é rejeitada
- **AND** o evento é auditado

### Requirement: Durable intent and idempotency

O sistema SHALL persistir a intenção antes do envio e SHALL usar uma chave de idempotência durável e IDs broker-scoped.

#### Scenario: Crash after send

- **GIVEN** um crash imediatamente após o envio
- **WHEN** o processo reinicia
- **THEN** a intenção persistida é recuperada
- **AND** o sistema reconcilia antes de qualquer reenvio

#### Scenario: Duplicate event

- **GIVEN** o mesmo evento de execução recebido duas vezes
- **WHEN** o sistema processa
- **THEN** o estado não avança duas vezes
- **AND** o evento duplicado é ignorado

### Requirement: Verified protection after fill

O sistema SHALL verificar a proteção efetiva após o fill e SHALL bloquear novas entradas se a proteção estiver ausente ou rejeitada.

#### Scenario: Stop rejected

- **GIVEN** um fill sem stop confirmado
- **WHEN** a verificação de proteção corre
- **THEN** o estado é `PROTECTION_FAILED`
- **AND** novas entradas são bloqueadas
- **AND** é aplicada política protetora/close autorizado

#### Scenario: Protection verified

- **GIVEN** um fill com SL/TP confirmados
- **WHEN** a verificação corre
- **THEN** o estado é `PROTECTION_VERIFIED`
- **AND** a posição entra em `MANAGED`

### Requirement: Reconciliation before retry

O sistema SHALL reconciliar com o broker antes de qualquer retry e SHALL NOT reenviar quando o estado é ambíguo.

#### Scenario: Timeout with unknown state

- **GIVEN** um timeout sem confirmação de fill
- **WHEN** o sistema considera retry
- **THEN** reconcilia primeiro
- **AND** se o estado continuar ambíguo, não reenvia

### Requirement: Account binding at dispatch

O sistema SHALL invalidar candidatos e reservas se a conta ativa mudar entre a autorização e o dispatch.

#### Scenario: Account switch during inference

- **GIVEN** um candidato gerado para a conta A
- **WHEN** a conta ativa muda para B antes do dispatch
- **THEN** o candidato é invalidado
- **AND** a ordem não é enviada

### Requirement: Single writer fencing

O sistema SHALL impedir execução concorrente duplicada através de um lease com fencing verificável.

#### Scenario: Two workers

- **GIVEN** dois workers com acesso ao mesmo ledger
- **WHEN** ambos tentam executar
- **THEN** apenas o detentor do lease executa
- **AND** o outro é bloqueado
