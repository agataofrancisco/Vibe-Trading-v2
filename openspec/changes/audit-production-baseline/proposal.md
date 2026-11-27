# Proposal

## Why

O brief v2.1 exige uma auditoria de produção baseada em evidência antes de qualquer alteração material. O repositório já tem um multi-agent funcional, mas não existe um mapa único que separe o que foi reproduzido nesta sessão do que é documentação histórica, nem uma decomposição aprovada de changes com dependências e gates. Sem isso, é impossível distinguir “demonstração funcional” de “pronto para produção” ou de “rentável”.

## What Changes

- Criar `docs/production-readiness/00-audit.md` com inventário, matriz requisito→estado→evidência→delta→gate e riscos P0/P1/P2.
- Criar `docs/production-readiness/01-roadmap.md` com DAG de changes, ondas de trabalho, critérios de saída e blockers do operador.
- Criar `docs/production-readiness/02-quant-protocol.md` com protocolo pré-registado de rentabilidade (label, split, ablation, custos, métricas, critérios de passagem).
- Registar a baseline de testes/lint/build com comando, resultado e commit, distinguindo `NOT_RUN` de `FAIL`.
- Definir a matriz de evidência com as etiquetas `DOCUMENTED`, `MOCK_VERIFIED`, `HISTORICAL_BROKER_READ_ONLY`, `DEMO_FIELD_VERIFIED`, `EXACT_HEAD_CI_VERIFIED`, `CURRENTLY_REPRODUCED` e `BLOCKED`.

**BREAKING:** nenhuma. A change é documental e não altera runtime, defaults ou execução.

## Capabilities

### New Capabilities

- `production-readiness-audit`: auditoria reproduzível, mapa de requisitos, baseline de testes e decomposição de changes com dependências e gates.

### Modified Capabilities

Nenhuma.

## Impact

- **Código:** nenhum ficheiro de runtime alterado.
- **Documentação:** `docs/production-readiness/00-audit.md`, `01-roadmap.md`, `02-quant-protocol.md`, `tests-evidence.md`.
- **Base de dados:** nenhuma migração.
- **API:** nenhum endpoint.
- **Configuração:** nenhum default alterado.
- **Operação:** estabelece G0 e o plano para G1–G6.
