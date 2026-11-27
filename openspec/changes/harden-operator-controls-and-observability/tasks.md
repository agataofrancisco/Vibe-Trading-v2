# Tasks

## 1. Auth e RBAC

- [ ] 1.1 Tornar auth obrigatória para mutações em produção; falhar fechado se a chave não estiver configurada.
- [ ] 1.2 Adicionar RBAC `viewer/research/operator/admin`, least privilege, identidade e request ID.
- [ ] 1.3 Testar não autenticado, não autorizado, chave errada e dry-run sem efeitos.

## 2. Observabilidade

- [ ] 2.1 Definir métricas de broker/auth, heartbeat, quote age, gaps, reconciliação, posições desprotegidas, risco, reservas, execução, modelos, DB/outbox, disco e CPU/memória.
- [ ] 2.2 Implementar health com `liveness`, `readiness`, `recovery-only` e `new-entry-ready`.
- [ ] 2.3 Redigir segredos em logs/telemetria; testar.

## 3. Alertas e watchdog

- [ ] 3.1 Implementar alertas acionáveis com dedup e rate limit.
- [ ] 3.2 Implementar watchdog independente do runtime; testar processo morto.
- [ ] 3.3 Testar alertas para posição desprotegida, dados stale, broker mismatch, perda diária, DB, budget e auth expiry.

## 4. Runbooks

- [ ] 4.1 Criar runbooks para restart, reconnect, token expiry, partial fill, unknown order, orphan position, stop rejected, DB indisponível, disco cheio, model outage, account switch, kill switch, rollback e recuperação manual.
- [ ] 4.2 Cada runbook define detetar, bloquear entradas, proteger, reconciliar, escalar, recuperar e evidência.
- [ ] 4.3 Testar pelo menos restart e DB indisponível.

## 5. UI

- [ ] 5.1 Mostrar conta/modo/arm/kill switch/risco/exposição/health no System.
- [ ] 5.2 Distinguir score heurístico de probabilidade calibrada; mostrar `NO_TRADE`/stale/incidente.
- [ ] 5.3 Garantir que não há métricas fictícias; testar empty/error/reconnect.
