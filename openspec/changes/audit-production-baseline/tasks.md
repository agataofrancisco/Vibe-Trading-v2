# Tasks

## 1. Auditoria e mapa de evidências

- [ ] 1.1 Inventariar runtime, dados, agentes, inteligência, risco, execução, persistência, replay, lifecycle, studio, API/UI e testes; registar em `docs/production-readiness/00-audit.md`. — sem evidência reproduzível; código existente pode estar parcial. Concluir com evidence_id.
- [ ] 1.2 Classificar cada requisito do brief como `VERIFIED`, `PARTIAL`, `MISSING`, `CONFLICTING`, `BLOCKED_EXTERNAL` ou `NOT_APPLICABLE`, com ficheiro/símbolo e delta. — sem evidência reproduzível; código existente pode estar parcial. Concluir com evidence_id.
- [ ] 1.3 Registar os GAP-01…GAP-12 com veredicto e nota de auditoria. — sem evidência reproduzível; código existente pode estar parcial. Concluir com evidence_id.
- [ ] 1.4 Priorizar riscos P0/P1/P2 e dependências externas. — sem evidência reproduzível; código existente pode estar parcial. Concluir com evidence_id.

## 2. Roadmap e protocolo

- [ ] 2.1 Criar `docs/production-readiness/01-roadmap.md` com DAG, ondas, critérios de saída e blockers do operador. — sem evidência reproduzível; código existente pode estar parcial. Concluir com evidence_id.
- [ ] 2.2 Criar `docs/production-readiness/02-quant-protocol.md` com label, split, ablation A–H, custos, métricas, thresholds e testes de leakage. — sem evidência reproduzível; código existente pode estar parcial. Concluir com evidence_id.
- [ ] 2.3 Mapear a change existente `add-multi-agent-trading` e as suas tasks abertas (9.3, 9.4, 10.4–10.7) para as novas changes. — sem evidência reproduzível; código existente pode estar parcial. Concluir com evidence_id.

## 3. Baseline reproduzível

- [ ] 3.1 Executar `python -m pytest backend/tests -q` e registar comando, resultado, duração, commit e falhas preexistentes em `docs/production-readiness/tests-evidence.md`.
- [ ] 3.2 Executar `ruff check .` e registar.
- [ ] 3.3 Executar `npm --prefix frontend run build` e registar.
- [ ] 3.4 Executar `python scripts/validate.py` e comparar cobertura com as suites individuais.
- [ ] 3.5 Executar `openspec validate add-multi-agent-trading --strict` e registar `VERIFIED`. — sem evidência reproduzível; código existente pode estar parcial. Concluir com evidence_id.

## 4. Fecho do G0

- [ ] 4.1 Validar todas as changes novas com `openspec validate <change-id> --strict`.
- [ ] 4.2 Apresentar auditoria, roadmap e protocolo ao operador para revisão.
- [ ] 4.3 Só após revisão, autorizar a aplicação de `harden-market-data-and-time` e `formalize-strategy-registry`.
