# Tasks

## 1. Separação de contratos

- [ ] 1.1 Renomear/separar `local_score`, `jev_external` e `reasoning` nos modelos e no código, mantendo compatibilidade. — sem evidência reproduzível; código existente pode estar parcial. Concluir com evidence_id.
- [ ] 1.2 Definir `JevQuestionSet` versionado com Choice/Score/Noul e validação de IDs/domínio. — sem evidência reproduzível; código existente pode estar parcial. Concluir com evidence_id.
- [ ] 1.3 Definir `AnalystPolicy` versionada com `RETAIN/REDUCE/ABSTAIN/REJECT_ADVISORY`, evidence IDs e schema strict. — sem evidência reproduzível; código existente pode estar parcial. Concluir com evidence_id.

## 2. Modos e composição

- [ ] 2.1 Implementar os modos `DETERMINISTIC`, `JEV_SHADOW`, `ANALYST_SHADOW`, `HYBRID_SHADOW`, `JEV_ACTIVE`, `ANALYST_ACTIVE`, `HYBRID_ACTIVE`; mapear os atuais. — sem evidência reproduzível; código existente pode estar parcial. Concluir com evidence_id.
- [ ] 2.2 Implementar composição monotónica e truth table; testar todas as combinações, incluindo missing/timeout/forte desacordo/high flags. — sem evidência reproduzível; código existente pode estar parcial. Concluir com evidence_id.
- [ ] 2.3 Garantir `risk_multiplier <= 1` e que nenhum fator melhora um hard reject. — sem evidência reproduzível; código existente pode estar parcial. Concluir com evidence_id.
- [ ] 2.4 Testar que o analista não faz upgrade nem cria/altera preços. — sem evidência reproduzível; código existente pode estar parcial. Concluir com evidence_id.

## 3. Falha e custo

- [ ] 3.1 Implementar política de falha por modo; bloquear novas entradas dependentes sem fallback aprovado. — sem evidência reproduzível; código existente pode estar parcial. Concluir com evidence_id.
- [ ] 3.2 Adicionar budget de tokens/custo/chamadas, max in-flight, cache e breaker.
- [ ] 3.3 Registar model ID, prompt, schema, settings, custo e latência por decisão.

## 4. Shadow e verificação

- [ ] 4.1 Implementar shadow logging de todos os candidatos, incluindo rejeitados.
- [ ] 4.2 Testar prompt injection, IDs inválidos, resposta incompleta e resposta vencida.
- [ ] 4.3 Fazer smoke real de Jev/DeepSeek apenas com orçamento autorizado.
- [ ] 4.4 Atualizar `docs/MULTI_AGENT_PLAN.md` e `docs/CONFLUENCE_DECISION_REPLAY.md`.
