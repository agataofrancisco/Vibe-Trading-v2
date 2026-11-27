# Tasks

## 1. Outcome ledger

- [ ] 1.1 Formalizar `ClosedOutcome` com open/close/available_at, P&L/R líquido, risco inicial, custos, model version e label.
- [ ] 1.2 Implementar identidade e dedup por execução/posição/outcome; testar fechos parciais e retries.
- [ ] 1.3 Implementar maturação explícita; testar que um outcome imaturo não entra em `recent_expectancy`.

## 2. Outbox

- [ ] 2.1 Criar outbox SQLite com estados `PENDING/SENT/FAILED` e worker de replicação. — sem evidência reproduzível; código existente pode estar parcial. Concluir com evidence_id.
- [ ] 2.2 Implementar replay após outage e idempotência no PostgreSQL; testar Aiven indisponível. — sem evidência reproduzível; código existente pode estar parcial. Concluir com evidence_id.
- [ ] 2.3 Isolar por ambiente, conta pseudonimizada, estratégia/agente/modelo/config e experimento.

## 3. Consulta causal

- [ ] 3.1 Garantir `available_at <= decision_at`; testar corte temporal.
- [ ] 3.2 Não misturar folds, símbolos, agentes, modos ou versões; testar.
- [ ] 3.3 Reportar amostra e incerteza; não usar 10/50 trades como aprovação.

## 4. Calibração

- [ ] 4.1 Implementar labels de investigação e dataset point-in-time. — sem evidência reproduzível; código existente pode estar parcial. Concluir com evidence_id.
- [ ] 4.2 Implementar Platt/isotonic com validação temporal e regularização; testar insuficiência. — sem evidência reproduzível; código existente pode estar parcial. Concluir com evidence_id.
- [ ] 4.3 Reportar Brier, log loss, reliability, ECE e bins com n. — sem evidência reproduzível; código existente pode estar parcial. Concluir com evidence_id.
- [ ] 4.4 Gerar versão candidata e bloquear auto-promoção. — sem evidência reproduzível; código existente pode estar parcial. Concluir com evidence_id.

## 5. Verificação e documentação

- [ ] 5.1 Testar migrations, backup/restore, disk full e corrupção.
- [ ] 5.2 Atualizar `docs/MULTI_AGENT_PLAN.md` e `docs/DECISION_AND_SIZING_FOUNDATION.md`.
