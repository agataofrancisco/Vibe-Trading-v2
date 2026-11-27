# Tasks

## 1. Shadow

- [ ] 1.1 Executar shadow em dados não vistos, sem ordens; registar decisões, rejeições e discordância.
- [ ] 1.2 Comparar shadow com o baseline determinístico; reportar métricas.
- [ ] 1.3 Confirmar que shadow não influencia execução.

## 2. Paper local

- [ ] 2.1 Executar paper com `multi_agent_enabled=true` e `ctrader_autotrade=false`.
- [ ] 2.2 Verificar uma posição por símbolo, SL/TP, journal, rejeições e isolamento.
- [ ] 2.3 Verificar que propostas não executadas não consomem orçamento.

## 3. Demo autorizada

- [ ] 3.1 Obter autorização explícita do operador e identificar a conta Demo.
- [ ] 3.2 Observar uma posição naturalmente qualificada; não fabricar exposição.
- [ ] 3.3 Verificar ausência de ordens duplicadas, proteção sincronizada, partial/reject e kill switch.
- [ ] 3.4 Se não houver posição qualificada, registar `BLOCKED_EXTERNAL` e cobrir com fault injection.

## 4. Fault injection

- [ ] 4.1 Injetar falhas de rede, clock, DB, provider, broker, shutdown, event ordering e concorrência.
- [ ] 4.2 Testar restart com posição protegida e reconcile antes de novas entradas.
- [ ] 4.3 Testar rollback com posição aberta (409/guard) e gestão protetora.

## 5. Evidência

- [ ] 5.1 Produzir `docs/production-readiness/tests-evidence.md` com PASS/FAIL/NOT_RUN, comandos, commit, ambiente e artefactos.
- [ ] 5.2 Reportar blockers e incidentes sem os esconder.
- [ ] 5.3 Atualizar `docs/TRADEAGENT_ROADMAP.md` e a change `add-multi-agent-trading` (9.3/9.4).
