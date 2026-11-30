# Tasks

Todas as tarefas estão pendentes. Esta change é apenas a spec; marcar cada tarefa após execução e evidência no código real.

## 1. Preparar a experiência

- [ ] 1.1 Congelar histórico read-only EUR/USD M15, UTC, cobertura, gaps, custos disponíveis e hash; reportar insuficiência de dados.
- [ ] 1.2 Fixar versão da regra, quatro configurações máximas, janelas 70/15/15 e holdout sem acesso durante ajustes.
- [ ] 1.3 Inventariar o caminho de replay existente e criar perfil research de um símbolo, sem novo motor nem dependência de Jev/DeepSeek.

## 2. Implementar e verificar a regra

- [ ] 2.1 Implementar breakout causal N=12 e SMA50, long/short espelhados, apenas M15 e horário UTC fixado.
- [ ] 2.2 Implementar entrada seguinte, stop da barra, 1,5R e saídas por stop/target/tempo/fim do dia, reutilizando contratos de custo e risco.
- [ ] 2.3 Testar fixtures de barra fechada, warmup, rompimento repetido, empate stop/target, gap, ausência de dados futuros e simetria long/short.
- [ ] 2.4 Confirmar limites de volume EUR/USD da conta Demo e rejeição com 10 USD, sem forçar sizing.

## 3. Backtest e decisão

- [ ] 3.1 Executar baseline no-trade, breakout sem SMA e regra principal sobre os mesmos dados/custos; registar todos os trials.
- [ ] 3.2 Ajustar apenas a grelha pré-registada em desenvolvimento/validação; guardar versão seleccionada antes do holdout.
- [ ] 3.3 Executar holdout uma vez, stress de custos e análise de número de trades/uncertainty; reportar resultados negativos e insuficiência.
- [ ] 3.4 Publicar relatório com R líquido, equity realizada/aberta, drawdown, custos, rejeições, origem dos dados e conclusão de viabilidade a 10 USD.
- [ ] 3.5 Validar OpenSpec strict e testes relevantes; manter ordens Demo/Live fora da experiência.
