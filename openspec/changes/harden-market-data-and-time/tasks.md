# Tasks

## 1. Contrato de snapshot

- [x] 1.1 Definir `SnapshotContract` com `schema_version`, `snapshot_id`, `mode`, `symbol`, `as_of`, `trigger_timeframe`, `quote`, `frames`, `feature_refs`, `data_quality` e `session`; testar serialização e validação.
- [x] 1.2 Adicionar `event_time`, `available_at`, `source_ids`, `definition_version`, `validity`, valor e unidade ao contrato de feature; testar campos obrigatórios.
- [x] 1.3 Propagar `snapshot_id` para `TradeProposal`; testar que uma proposta referencia um snapshot existente.

## 2. Causalidade

- [x] 2.1 Implementar confirmação à direita para swings/pivots; testar que a feature não existe antes da barra de confirmação.
- [ ] 2.2 Garantir que HTF em formação não é usado como fechado; testar H4/D1/W1 com barra parcial.
- [x] 2.3 Implementar teste de truncagem causal para ATR, EMA, BOS/CHoCH, FVG, order block e padrões clássicos.
- [ ] 2.4 Implementar prefix invariance para detectores vetorizados.

## 3. Tempo e sessões

- [x] 3.1 Centralizar sessões em `zoneinfo` (London/New York/UTC); testar transições DST.
- [ ] 3.2 Alinhar H1/H4/D1/W1 ao calendário real e horário do broker.
- [ ] 3.3 Testar mercado fechado, feriados e símbolos suspensos.

## 4. Qualidade de dados

- [x] 4.1 Validar `low <= open/close <= high`, NaN/Inf, duplicação, out-of-order, volume negativo e spread inválido.
- [x] 4.2 Detetar gaps, clock skew e warmup insuficiente; marcar timeframe inválido.
- [ ] 4.3 Falhar fechado: agentes dependentes devolvem `no_trade` e registam motivo.

## 5. Verificação

- [x] 5.1 Adicionar testes de paridade entre cálculo integral e truncado.
- [ ] 5.2 Reexecutar o replay de referência e comparar métricas antes/depois; registar diferenças.
- [ ] 5.3 Atualizar `docs/ARCHITECTURE.md` e `docs/MULTI_AGENT_PLAN.md` com o contrato.
