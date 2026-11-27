# Tasks

## 1. Motor global

- [ ] 1.1 Implementar event queue cronológico multi-símbolo/timeframe; testar que nenhum símbolo é esgotado antes dos outros. — sem evidência reproduzível; código existente pode estar parcial. Concluir com evidence_id.
- [ ] 1.2 Modelar entrada no próximo quote executável, com latência configurável; testar que o close do sinal não é o fill. — sem evidência reproduzível; código existente pode estar parcial. Concluir com evidence_id.
- [ ] 1.3 Integrar reservas e equity mark-to-market; testar concorrência e exposição agregada.

## 2. Custos e fills

- [ ] 2.1 Implementar custos spread/comissão/slippage/swaps sem dupla contagem; testar valores conhecidos. — sem evidência reproduzível; código existente pode estar parcial. Concluir com evidence_id.
- [ ] 2.2 Modelar gaps, partial fills, rejects e mesma barra SL/TP (conservador); reportar sensibilidade. — sem evidência reproduzível; código existente pode estar parcial. Concluir com evidence_id.
- [ ] 2.3 Reportar unresolved/censored com MTM; testar fim de período. — sem evidência reproduzível; código existente pode estar parcial. Concluir com evidence_id.

## 3. Walk-forward e holdout

- [ ] 3.1 Implementar split 70/15/15 com purge/embargo; testar ausência de overlap. — sem evidência reproduzível; código existente pode estar parcial. Concluir com evidence_id.
- [ ] 3.2 Implementar walk-forward rolling/expanding; testar reprodutibilidade.
- [ ] 3.3 Fixar o holdout e impedir reoptimização após observação. — sem evidência reproduzível; código existente pode estar parcial. Concluir com evidence_id.

## 4. Ablation

- [ ] 4.1 Implementar grupos A–H com os mesmos snapshots, custos e política. — sem evidência reproduzível; código existente pode estar parcial. Concluir com evidence_id.
- [ ] 4.2 Comparar baseline `sma_cross` e no-trade.
- [ ] 4.3 Reportar métricas por grupo, agente, símbolo, regime e carteira.
- [ ] 4.4 Medir discordância e routing em shadow.

## 5. Evidência e segurança

- [ ] 5.1 Produzir manifesto reproduzível com commit, dados/hashes, período, versões, custos, seed, folds e output. — sem evidência reproduzível; código existente pode estar parcial. Concluir com evidence_id.
- [ ] 5.2 Bloquear flags de research em Live; testar.
- [ ] 5.3 Reproduzir os resultados documentados do day_trader e explicar diferenças.
- [ ] 5.4 Executar o protocolo `02-quant-protocol.md` e registar PASS/FAIL/BLOCKED.
