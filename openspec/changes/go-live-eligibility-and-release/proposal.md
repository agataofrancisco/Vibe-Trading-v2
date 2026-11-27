# Proposal

## Why

O sistema tem rotas e guards Live, mas não existe um dossier que prove G0–G6 nem um processo de release que instale o binário **desarmado** e exija aprovação humana fora do agente. Sem isso, “Live” é apenas uma flag, não uma decisão governada. O brief v2.1 proíbe capital real antes de autorização humana explícita e exige que a release não faça uma ordem Live para “demonstrar” que funciona.

## What Changes

- Criar `GO_LIVE_REPORT.md` como dossier de elegibilidade com evidência por gate G0–G6, incluindo `NOT_RUN`/`BLOCKED` explícitos.
- Definir o pacote de release: commit/SHA, binário/container, config versionada, migrations, manifesto composto, modelo/prompt, calibração e rollback.
- Instalar a release **desarmada**: `LIVE_ARMED=false`, auto-trade desligado, kill switch ativo por defeito.
- Exigir aprovação humana explícita, registada com identidade, timestamp, janela, instrumentos, cap de capital e política de risco.
- Definir critérios de suspensão automática e manual, com rollback e reconciliação.
- Invalidar a elegibilidade e desarmar quando muda código, conta, modelo, estratégia, calibração, política de risco ou configuração material.
- Iniciar com o menor tamanho, universo restrito e limites conservadores; sem promessa de lucro.
- Proibir ordens Live em testes de aceitação; a prova é Demo + shadow + dossier.

**BREAKING:** nenhuma. A release desarmada é o estado por omissão e não altera o comportamento Demo/paper.

## Capabilities

### New Capabilities

- `live-eligibility-release`: dossier G0–G6, release desarmada, aprovação humana, suspensão, rollback e invalidação.

### Modified Capabilities

Nenhuma.

## Impact

- **Código:** `backend/services/live_trading_guard.py`, `backend/api/router.py`, `backend/app_bootstrap.py`, scripts de release.
- **Base de dados:** registo de aprovações, suspensões e releases; sem migração destrutiva.
- **API:** endpoints de estado de elegibilidade e suspensão, protegidos por RBAC.
- **Configuração:** perfil Live explícito, cap de capital, instrumentos e política de risco.
- **Operação:** decisão de capital real passa a ser humana, auditável e reversível.
- **Documentação:** `GO_LIVE_REPORT.md`, `docs/operations/`, `docs/production-readiness/01-roadmap.md`.
