# Tasks

## 1. Contrato e reserva

- [ ] 1.1 Definir `RiskAuthorization` e `RiskReservation` com policy version, account, environment, symbol, snapshot, proposal, quantity, reservation ID, expiry e reason codes. — sem evidência reproduzível; código existente pode estar parcial. Concluir com evidence_id.
- [ ] 1.2 Criar tabela `risk_reservations` com estados `RESERVED`, `SETTLED`, `RELEASED`, `EXPIRED` e índices por conta/símbolo.
- [ ] 1.3 Implementar `reserve`, `settle` e `release` idempotentes; testar duplicação e restart. — sem evidência reproduzível; código existente pode estar parcial. Concluir com evidence_id.
- [ ] 1.4 Integrar a reserva no `runtime` antes do dispatch e no `execution_engine` após fill/reject. — sem evidência reproduzível; código existente pode estar parcial. Concluir com evidence_id.

## 2. Sizing e fatores

- [ ] 2.1 Auditar `derive_auto_quantity` e `evaluate_order_quantity`; garantir `loss_per_unit` por instrumento, conversão de moeda, tick/step e round down. — sem evidência reproduzível; código existente pode estar parcial. Concluir com evidence_id.
- [ ] 2.2 Testar XAUUSD vs EURUSD vs índice com specs reais; testar min/max, step e volume protocol.
- [ ] 2.3 Provar aplicação única do fator Jev e do Risk Gate; adicionar teste de monotonicidade e de fator duplicado.

## 3. Limites e concorrência

- [ ] 3.1 Implementar reserva atómica por conta/símbolo com lock e timeout; testar duas propostas simultâneas.
- [ ] 3.2 Testar orçamento global, exposição, correlação estática, perda diária, drawdown e HWM após restart.
- [ ] 3.3 Testar partial fill, cancelamento, expiração e mudança de conta (TOCTOU).

## 4. Kill switch e falhas

- [ ] 4.1 Garantir kill switch independente: bloqueia entradas, permite proteção/close seguro; testar ambos.
- [ ] 4.2 Fail-closed quando falta equity, exposição, spread ou conversão; testar cada caso.
- [ ] 4.3 Testar DB indisponível e reserva órfã; bloquear entradas e manter proteção.

## 5. Verificação e documentação

- [ ] 5.1 Adicionar testes de invariantes: orçamento conservado, redução não aumenta size, duplicado não debita duas vezes.
- [ ] 5.2 Reexecutar `pytest backend/tests -q -k "risk or agent"` e a suite completa.
- [ ] 5.3 Atualizar `docs/MULTI_AGENT_PLAN.md` e `docs/ARCHITECTURE.md` com o contrato e os limites.
