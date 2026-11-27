# Tasks

## 1. Dossier G0–G6

- [ ] 1.1 Criar `GO_LIVE_REPORT.md` com secções G0–G6 e campos comando/resultado/data/commit/artefacto.
- [ ] 1.2 Preencher cada gate apenas com evidência reproduzida; usar `NOT_RUN`/`BLOCKED` onde aplicável.
- [ ] 1.3 Anexar ou referenciar `tests-evidence.md`, relatórios de replay, Demo e incidentes.
- [ ] 1.4 Confirmar que nenhum gate depende de uma ordem Live de demonstração.

## 2. Pacote de release

- [ ] 2.1 Definir release manifest: commit/SHA, imagem/binário, config, migrations, manifesto composto, modelo/prompt e calibração.
- [ ] 2.2 Implementar instalação desarmada (`LIVE_ARMED=false`, auto-trade off, kill switch on).
- [ ] 2.3 Garantir que o arm é volátil e não sobrevive a restart.
- [ ] 2.4 Definir e testar rollback para a release anterior.

## 3. Aprovação humana

- [ ] 3.1 Implementar registo de aprovação com identidade, timestamp, janela, instrumentos, cap de capital e política.
- [ ] 3.2 Exigir RBAC `admin` para aprovar/armar e `operator` para suspender.
- [ ] 3.3 Recusar arm sem aprovação válida e não expirada.
- [ ] 3.4 Testar auto-aprovação pelo agente (deve falhar).

## 4. Suspensão e invalidação

- [ ] 4.1 Definir critérios de suspensão automática (perda diária, drawdown, posição desprotegida, auth, DB, modelo, broker mismatch).
- [ ] 4.2 Implementar suspensão manual com motivo e auditoria.
- [ ] 4.3 Invalidar elegibilidade e desarmar quando código/conta/modelo/estratégia/calibração/política/config material muda.
- [ ] 4.4 Testar cada gatilho de suspensão e invalidação.

## 5. Rollout restrito e verificação

- [ ] 5.1 Configurar menor tamanho, universo limitado e limites conservadores.
- [ ] 5.2 Definir janela de revisão pós-arm e critérios de continuação/paragem.
- [ ] 5.3 Testar que a release desarmada não envia ordens Live.
- [ ] 5.4 Registar a decisão final e atualizar `docs/production-readiness/01-roadmap.md`.
