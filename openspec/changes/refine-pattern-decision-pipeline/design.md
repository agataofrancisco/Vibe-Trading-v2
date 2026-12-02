# Design

## D1 — Responsabilidades

```
Código detecta estrutura (pattern_setups)
  → código confirma breakout / reclaim
  → código calcula entrada, stop, alvo
  → setup_scoring pontua o setup e define o gate único
  → Jev avalia (sinais tipados)        ┐ apenas aceitar / reduzir / rejeitar
  → DeepSeek verifica contexto e risco ┘ nunca preços
  → política de veto classifica reject / abstain / manual_review / override
  → Orquestrador e Risk Gate decidem execução
  → decision trace regista cada etapa
```

## D2 — Scoring por setup

`SetupScore(quality, confidence, components, min_quality, min_confidence)`.

Triângulo (pesos somam 100): compressão 20, toques 15, breakout 20 (distância em ATR, penaliza > 1 ATR como perseguição, mais corpo da vela), ajuste estrutural 15 (ascendente→alta, descendente→baixa = 1; simétrico = 0,7; contra = 0,4), tendência H1/H4 10, custo vs stop 10 (custo ≥ 25% do R = 0), espaço/RR 10. Bónus de confluência: +3 por PO3/BOS/FVG alinhado, máximo +9. Gate: qualidade ≥ 55, confiança ≥ 0,50.

Martelo: sweep 25, força do pavio/reclaim 15, confirmação 20, suporte 15, espaço até à resistência 15, custo 10. Gate: qualidade ≥ 60, confiança ≥ 0,55.

Confiança = 0,2 + 0,7 × base/100 (base sem bónus). Os limiares são fixados **antes** do novo teste e não são ajustados sobre os folds de 2026-11-30.

## D3 — Gate único

O agente grava `proposal.context["quality_gate"] = {source, min_quality, min_confidence, passed}` e `setup_gate_passed=True` quando o gate é de setup. `BaseAgent.propose` usa o gate do setup em vez dos limiares genéricos; o orquestrador não repete `below_agent_quality/confidence` e os clientes Jev/DeepSeek não aplicam o seu `min_quality` a essas propostas. Para propostas legadas o prefiltro dos modelos mantém-se (controlo de custo), mas a razão (`llm_unavailable:below_min_quality`) fica no verdict.

## D4 — Política de veto

`apply_veto_policy(verdict, policy)` corre depois de `evaluate_proposal` (replay e runtime). `reject_probability` vem dos sinais do Jev; sem sinal LLM usa-se `1 - probability`.

| Política | reject_p | Resultado | `veto_class` |
|---|---|---|---|
| absolute | qualquer | reject | `reject` |
| confidence_gated | ≥ 0,70 | reject | `reject` |
| confidence_gated | 0,50–0,70 | não executa | `abstain` |
| confidence_gated | < 0,50 | reduce (×0,5) | `override_low_confidence` |

Depois, se ainda for reject/abstain e o DeepSeek aprovar com confiança ≥ 0,70, `veto_class = manual_review`. O orquestrador traduz para `jev_rejected`, `jev_abstained` ou `manual_review_divergence`, e ignora `below_jev_probability` quando o veto foi recusado.

## D5 — Trace, contrafactual e braços

O driver de replay grava um trace por proposta não duplicada com etapa final (`orchestrator_rejected`, `duplicate_active_setup`, `risk_rejected`, `executed`). No payload do walk-forward cada trace recebe um resultado contrafactual na série primária: entrada na abertura da barra seguinte, stop vence em empate, gap adverso, horizonte de 5 dias, custo `total_bps` do mesmo modelo.

Braços sobre as mesmas propostas: A = todas; B = recomendação do Jev antes do DeepSeek ≠ reject; C = verdict final executável. Cada braço reporta trades, R líquido, win rate, profit factor e drawdown, em versão independente e em versão sem sobreposição (uma posição por símbolo). Os braços não substituem o replay executado: são uma comparação pareada.

## Riscos

- O contrafactual ignora limites de risco e sizing; serve para comparar filtros, não como PnL.
- Mais propostas chegam ao Jev → mais custo de API; o trace conta tentativas e fallbacks.
- Amostra continua pequena; a decisão de promoção exige 30–50 trades fora da amostra.

## D6 — Hipótese `triangle-costgate-v1` (pré-registada em 2026-12-01, antes de qualquer resultado com o gate)

**Observação que a motiva** (corrida de 6 pares, 144 trades sem sobreposição): bruto +0,113R/trade, custo 0,177R/trade, líquido -0,063R. O custo consome a vantagem bruta porque os stops são curtos.

**Hipótese:** rejeitar triângulos cujo custo de ida e volta ultrapasse 0,10R torna a expectativa líquida positiva. O limiar **0,10R está fixado por razão económica** (um custo maior que o bruto médio observado nunca pode ser coberto) e **não será ajustado** sobre nenhum dado já visto. Custo em R = `entry * (spread + 2*comissão + 2*slippage) / 10000 / |entry - stop|` (3,0 bps no perfil de investigação). Implementado como `DayTraderAgent(max_cost_r=0.10)`, desligado por omissão; os pesos de qualidade não mudam.

**Protocolo:**
1. Partição cronológica por sinal: bloco de desenho = sinais < 2026-10-01 (Ago-Set); bloco final = sinais >= 2026-10-01 (Out-Nov). O bloco final é lido **uma única vez**, depois de o desenho estar congelado neste texto.
2. Uma só corrida determinística, 6 pares, 5 folds, mesmos custos, contrafactual com uma posição por símbolo (`--loss-streak-limit 0` para o replay executado, que não serve de métrica principal).
3. Critérios de sucesso no bloco final: pelo menos 30 trades sem sobreposição, expectativa líquida > 0, expectativa positiva com custos a 3x, e nenhum par isolado a contribuir com mais de 50% do R. Caso contrário o resultado é `NO_WINNER` ou `INSUFFICIENT_EVIDENCE`.
4. **Limitação declarada:** os resultados agregados dos 6 pares já foram vistos (inclusive o custo médio por trade), portanto o bloco final **não é verdadeiramente virgem**. Serve para detetar falhas grosseiras, não para promover. A validação real é histórico futuro (>= Dezembro 2026) descarregado com `scripts/fetch_ctrader_history.py` e avaliado sem alterar a regra.
