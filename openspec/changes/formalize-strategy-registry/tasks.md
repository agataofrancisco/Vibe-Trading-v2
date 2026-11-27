# Tasks

## 1. Contrato

- [ ] 1.1 Definir `StrategyDefinition` com ID/versão, mercados, timeframes, sessões, parâmetros, warmup, condições, trigger, invalidação, entry/stop/target, expiry, custos, conflito, reason codes e testes; validar com Pydantic. — sem evidência reproduzível; código existente pode estar parcial. Concluir com evidence_id.
- [ ] 1.2 Implementar validação de causalidade e warmup no registry; rejeitar detetores que usem barras futuras.
- [ ] 1.3 Adaptar `sma_cross`, `rsi_reversal`, `breakout` ao contrato sem alterar comportamento; testar regressão.

## 2. Agentes MULTI

- [ ] 2.1 Adaptar `scalper`, `day_trader` e `swing` ao contrato; declarar parâmetros e reason codes.
- [ ] 2.2 Garantir que cada proposta inclui `strategy_id`, `strategy_version` e `snapshot_id`. — sem evidência reproduzível; código existente pode estar parcial. Concluir com evidence_id.
- [ ] 2.3 Testar que uma estratégia sem versão é recusada pelo runtime.

## 3. Manifesto composto

- [ ] 3.1 Definir o manifesto `strategy+model+policy` com hashes SHA-256, parâmetros, universo, risco, model IDs, prompts e calibração. — sem evidência reproduzível; código existente pode estar parcial. Concluir com evidence_id.
- [ ] 3.2 Gerar o manifesto por script e validar em CI.
- [ ] 3.3 Implementar invalidação de evidência quando o hash muda; testar cenário v1→v2.
- [ ] 3.4 Expor versão/hash em `/api/agents/status` e na UI.

## 4. Verificação

- [ ] 4.1 Testar cenários normativos: hash alterado, versão paper a tentar Live, versão sem registry, mudança de modelo/política.
- [ ] 4.2 Reexecutar testes single-strategy e multi-agent.
- [ ] 4.3 Atualizar `docs/STRATEGY_LIFECYCLE.md` e `docs/MULTI_AGENT_PLAN.md`.
