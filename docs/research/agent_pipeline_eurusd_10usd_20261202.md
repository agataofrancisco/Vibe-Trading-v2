# Replay dos agentes — EURUSD com $10

Este é o backtest que percorre o caminho de agentes, e não a matriz simples
do Strategy Studio.

- Capital inicial: **$10,00**.
- Capital final: **$10,00**.
- Dados: EURUSD M15/H1/H4/D1/W1 locais, três folds forward.
- Agentes: `day_trader` e `swing`.
- Jev: determinístico.
- Orchestrator, Risk Gate e `broker_reality`: ativos.
- Custos: spread 0,3 bps, comissão 0,5 bps, slippage 0,2 bps; stop gap adverso.
- Ordens submetidas: **0**.

## Decisões

- 42 propostas produzidas pelos agentes.
- 3 rejeitadas pelo orchestrator: `below_jev_probability`.
- 39 chegaram a `risk_approved`.
- As 39 foram canceladas antes da execução pela realidade do broker:
  `VOLUME_BELOW_MINIMUM,RISK_BUDGET_INSUFFICIENT`.
- Risk Gate rejeitou 0; não houve trades, P&L, posições abertas ou posições
  não resolvidas.

Os counterfactuals no JSON mostram o que teria acontecido sem o bloqueio de
volume/capital; não são trades executados e não entram no P&L.

O detalhe por proposta está em
`agent_pipeline_eurusd_10usd_20261202.json`, em `decision_traces`.

## Comparação com $1.000 (mesma estratégia)

O mesmo replay, sem alterar dados, agentes, custos ou gates, foi corrido com
capital hipotético de $1.000 em
`agent_pipeline_eurusd_1000usd_20261202.json`:

- equity: **$1.000,00 → $1.011,43**;
- realizado: **$1.011,27** e MTM aberto de **$0,16**;
- 16 trades fechados e 1 posição não resolvida no fim;
- 13 rejeições no Risk Gate por `agent_daily_risk_budget_exhausted`;
- 9 cancelamentos no broker-reality por volume/risco mínimo;
- 3 rejeições do orchestrator por Jev.

Isto mostra que mais capital remove o bloqueio de lote mínimo em algumas
entradas; não prova que a estratégia ficou melhor. O $1.000 é uma simulação,
não o saldo atual da conta Demo.
