# Proposal

## Why

O `execution_engine` já tem reserva de submissão, reconciliação, proteção e bloqueio de exposição não rastreada. Mas o brief v2.1 exige contract tests contra o SDK real, um ciclo de vida monotónico de ordens, idempotência durável antes do envio, verificação de proteção após fill, fencing de single-writer e recuperação explícita após restart. Sem isso, um ACK incerto ou um evento duplicado pode gerar reenvio ou posição sem proteção.

## What Changes

- Formalizar o ciclo `CREATED → VALIDATED → RESERVED → DISPATCHED → ACKNOWLEDGED/PENDING → PARTIALLY_FILLED → FILLED → PROTECTION_VERIFIED → MANAGED → CLOSED → SETTLED`, com estados alternativos explícitos.
- Persistir a intenção antes do envio, com chave de idempotência durável e IDs broker-scoped.
- Verificar a proteção efetiva após o fill; se ausente/rejeitada, bloquear novas entradas e aplicar política protetora/close autorizado.
- Reconciliar em startup, reconnect, timeout, gap e periodicamente; nunca reenviar com estado ambíguo.
- Invalidar candidatos quando a conta muda entre autorização e dispatch.
- Implementar single-writer com lease/fencing verificável.
- Manter gestão de posições e proteção quando a IA ou o dashboard estão indisponíveis.

**BREAKING:** nenhuma. Preserva o adapter e os guards existentes; adiciona contract tests e estados.

## Capabilities

### New Capabilities

- `ctrader-execution-recovery`: ciclo de ordens, idempotência, proteção verificada, reconciliação e recuperação.

### Modified Capabilities

Nenhuma.

## Impact

- **Código:** `backend/services/{execution_engine,reconciler,position_truth,protection_safety,close_safety,broker_ledger,broker_position_match,live_trading_guard}.py`, `backend/adapters/ctrader.py`, `backend/ctrader_client.py`, `backend/agents/execution_bridge.py`.
- **Base de dados:** estados de intenção e transições append-only; sem perda de dados existentes.
- **API:** expor estado de proteção e reconciliação em `/api/status`.
- **Configuração:** timeouts, retries, heartbeat e limites de mensagens.
- **Operação:** reduz risco de ordens duplicadas e posições desprotegidas.
- **Documentação:** `docs/ARCHITECTURE.md`, `docs/operations/`.
