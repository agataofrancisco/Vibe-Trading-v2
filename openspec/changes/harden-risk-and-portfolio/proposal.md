# Proposal

## Why

O Risk Gate global e o `risk_engine` por ordem existem, mas não há uma reserva atómica de risco por conta/símbolo. Duas propostas simultâneas podem passar o gate antes de qualquer reserva e exceder o orçamento global. Também não está provado que o multiplicador do Jev e o do Risk Gate sejam aplicados exatamente uma vez, nem que o sizing use unidades corretas por instrumento (XAUUSD não é FX). O brief v2.1 trata o Risk Gate como a única autoridade financeira e exige invariantes de concorrência.

## What Changes

- Criar um contrato único de autorização com `policy_version`, snapshot/account state, quantity, `reservation_id`, expiry e reason codes.
- Implementar reserva atómica `reserve → release/settle`, idempotente, por conta e símbolo, incluindo pending orders.
- Auditar e garantir aplicação única do fator Jev e do fator Risk Gate.
- Corrigir unidades de sizing: `loss_per_unit` por instrumento, `contract_multiplier`, conversão de moeda, tick/step, round down.
- Fail-closed quando faltam equity, exposição, spread ou estado de posição.
- Preservar kill switch independente: bloqueia entradas, permite proteção e saídas seguras.
- Testar concorrência, restart, partial fill, mudança de conta e limites.

**BREAKING:** nenhuma. O `risk_engine` existente continua a ser a última verificação por ordem; o novo contrato é uma camada de autorização antes do dispatch.

## Capabilities

### New Capabilities

- `portfolio-risk-authorization`: autorização financeira única, reserva atómica, sizing correto e invariantes de concorrência.

### Modified Capabilities

Nenhuma.

## Impact

- **Código:** `backend/agents/risk_gate.py`, `backend/services/{risk_engine,quantity_rules,execution_engine,financial_units}.py`, `backend/agents/runtime.py`.
- **Base de dados:** tabela de reservas (`risk_reservations`) com estado e expiry; índices por conta/símbolo.
- **API:** expor risco reservado/consumido em `/api/agents/status` e `/api/status`.
- **Configuração:** perfil de research vs perfil Live restritivo; sem valores Live implícitos.
- **Operação:** evita sobre-exposição concorrente e duplicação de risco.
- **Documentação:** `docs/MULTI_AGENT_PLAN.md`, `docs/ARCHITECTURE.md`.
