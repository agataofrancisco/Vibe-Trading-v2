# Tasks

## 1. Motor global

- [x] 1.1 Implementar event queue cronológico multi-símbolo/timeframe; testar que nenhum símbolo é esgotado antes dos outros.
- [x] 1.2 Modelar entrada no próximo quote executável, com latência configurável; testar que o close do sinal não é o fill.
- [ ] 1.3 Integrar reservas e equity mark-to-market; testar concorrência e exposição agregada.

## 2. Custos e fills

- [x] 2.1 Implementar custos spread/comissão/slippage/swaps sem dupla contagem; testar valores conhecidos.
- [x] 2.2 Modelar gaps, partial fills, rejects e mesma barra SL/TP (conservador); reportar sensibilidade.
- [x] 2.3 Reportar unresolved/censored com MTM; testar fim de período.

## 3. Walk-forward e holdout

- [x] 3.1 Implementar split 70/15/15 com purge/embargo; testar ausência de overlap.
- [ ] 3.2 Implementar walk-forward rolling/expanding; testar reprodutibilidade.
- [x] 3.3 Fixar o holdout e impedir reoptimização após observação.

## 4. Ablation

- [x] 4.1 Implementar grupos A–H com os mesmos snapshots, custos e política.
- [ ] 4.2 Comparar baseline `sma_cross` e no-trade.
- [ ] 4.3 Reportar métricas por grupo, agente, símbolo, regime e carteira.
- [ ] 4.4 Medir discordância e routing em shadow.

## 5. Evidência e segurança

- [x] 5.1 Produzir manifesto reproduzível com commit, dados/hashes, período, versões, custos, seed, folds e output.
- [ ] 5.2 Bloquear flags de research em Live; testar.
- [ ] 5.3 Reproduzir os resultados documentados do day_trader e explicar diferenças.
- [ ] 5.4 Executar o protocolo `02-quant-protocol.md` e registar PASS/FAIL/BLOCKED.
