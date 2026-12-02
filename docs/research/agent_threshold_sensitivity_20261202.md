# Sensibilidade do limiar Jev — EURUSD / $1.000

Mesmos dados, agentes, custos e broker-reality; apenas o limiar mínimo de
probabilidade foi alterado. Nenhuma ordem foi enviada.

| Limiar | Equity final | Trades fechados | Win rate | PF | Rejeições Jev | Rejeições Risk | Cancelamentos broker |
|---:|---:|---:|---:|---:|---:|---:|---:|
| 55% (baseline) | $1.011,43 | 16 | 37,5% | 1,22 | 3 | 13 | 9 |
| 50% | $1.061,72 | 18 | 44,4% | 1,97 | 0 | 12 | 11 |
| 35% | $1.061,72 | 18 | 44,4% | 1,97 | 0 | 12 | 11 |
| 30% | $1.061,72 | 18 | 44,4% | 1,97 | 0 | 12 | 11 |

O limiar de 55% bloqueava exatamente três propostas swing com probabilidades
de 51,4%, 51,8% e 52,7%. Baixar para 50% já as admite; baixar abaixo disso
não mudou este conjunto de dados.

Isto não prova que 50% seja o novo valor de produção: a melhoria vem de duas
operações fechadas adicionais numa amostra pequena. O gargalo restante é o
Risk Gate diário do `day_trader` e o broker-reality de volume/risco mínimo,
não apenas o limiar Jev.
