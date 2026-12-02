# Tasks

Estado actualizado após a execução read-only de 2026-11-30. As tarefas que dependem de evidência adicional continuam abertas.

## 1. Inventário antes do PnL

- [x] 1.1 Listar pares FX da conta Demo, metadados de contrato, volume mínimo/step, moeda e conversão. evidence_id=EV-ef93a25a7f40
- [x] 1.2 Medir cobertura histórica e gaps por par/horizonte, spreads/comissões/swap disponíveis e qualidade de bid/ask. evidence_id=EV-ef93a25a7f40
- [x] 1.3 Consolidar estudos e relatos por par, estratégia, indicador, horizonte, custos e força de evidência; registar também resultados negativos. evidence_id=EV-ef93a25a7f40
- [x] 1.4 Congelar critérios e shortlist de até quatro pares **antes** de correr a matriz; justificar exclusões. evidence_id=EV-ef93a25a7f40

## 2. Hipóteses e dados congelados

- [x] 2.1 Escolher até três regras de famílias distintas por evidência e viabilidade, sem declarar vencedor; definir fórmula causal, entradas/saídas e até dois horizontes por regra. evidence_id=EV-8e4f89d81d4d
- [x] 2.2 Guardar snapshot read-only de dados, hash, período comum, timezone e manifesto de custos por célula. evidence_id=EV-8e4f89d81d4d
- [x] 2.3 Fixar partições cronológicas de desenvolvimento/validação/holdout e o trial ledger para todas as células; não consultar holdout durante ajustes. evidence_id=EV-8e4f89d81d4d

## 3. Comparação e decisão

- [x] 3.1 Reutilizar o kernel existente para no máximo 24 células; testar paridade causal e custos, sem novo motor. evidence_id=EV-8e4f89d81d4d
- [x] 3.2 Executar baselines no-trade e entradas aleatórias pareadas com os mesmos exits/custos; guardar bruto, líquido e stress de custos. evidence_id=EV-56091dabcc71
- [x] 3.3 Escolher candidato só pela validação com incerteza, drawdown, estabilidade, custos e amostra; abrir holdout uma vez. — USDCAD H1 trend-ma-v1 foi o único candidato com 31 trades e retorno positivo a 3x custos; o holdout único foi positivo, mas falhou o gate de deflated Sharpe e não foi promovido. evidence_id=EV-8e4f89d81d4d
- [x] 3.4 Publicar matriz completa, tentativas perdedoras, ranking ou `NO_WINNER`/`INSUFFICIENT_EVIDENCE`, e viabilidade separada a 10 USD. evidence_id=EV-8e4f89d81d4d
- [x] 3.5 Validar OpenSpec strict e testes relevantes; manter Demo/Live sem ordens. evidence_id=EV-c45914d5fc04
