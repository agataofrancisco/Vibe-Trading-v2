# Tasks

Todas as tarefas estão pendentes. Esta change especifica uma investigação aberta; só marcar tarefas após evidência produzida no código/dados reais.

## 1. Inventário antes do PnL

- [ ] 1.1 Listar pares FX da conta Demo, metadados de contrato, volume mínimo/step, moeda e conversão.
- [ ] 1.2 Medir cobertura histórica e gaps por par/horizonte, spreads/comissões/swap disponíveis e qualidade de bid/ask.
- [ ] 1.3 Consolidar estudos e relatos por par, estratégia, indicador, horizonte, custos e força de evidência; registar também resultados negativos.
- [ ] 1.4 Congelar critérios e shortlist de até quatro pares **antes** de correr a matriz; justificar exclusões.

## 2. Hipóteses e dados congelados

- [ ] 2.1 Escolher até três regras de famílias distintas por evidência e viabilidade, sem declarar vencedor; definir fórmula causal, entradas/saídas e até dois horizontes por regra.
- [ ] 2.2 Guardar snapshot read-only de dados, hash, período comum, timezone e manifesto de custos por célula.
- [ ] 2.3 Fixar partições cronológicas de desenvolvimento/validação/holdout e o trial ledger para todas as células; não consultar holdout durante ajustes.

## 3. Comparação e decisão

- [ ] 3.1 Reutilizar o kernel existente para no máximo 24 células; testar paridade causal e custos, sem novo motor.
- [ ] 3.2 Executar baselines no-trade e entradas aleatórias pareadas com os mesmos exits/custos; guardar bruto, líquido e stress de custos.
- [ ] 3.3 Escolher candidato só pela validação com incerteza, drawdown, estabilidade, custos e amostra; abrir holdout uma vez.
- [ ] 3.4 Publicar matriz completa, tentativas perdedoras, ranking ou `NO_WINNER`/`INSUFFICIENT_EVIDENCE`, e viabilidade separada a 10 USD.
- [ ] 3.5 Validar OpenSpec strict e testes relevantes; manter Demo/Live sem ordens.
