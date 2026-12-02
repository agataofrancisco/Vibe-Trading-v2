# Tasks

Implementação de 2026-11-30. Smoke determinístico (sem API, sem ordens) em `data/ctrader_history`, EURUSD+GBPUSD, M15, 3 folds, 3,0 bps. Os testes com Jev+DeepSeek ficam para a próxima execução.

## 1. Detecção e scoring por setup

- [x] 1.1 Mover `detect_confirmed_triangle` e `detect_hammer` para `backend/agents/pattern_setups.py` (features.py volta ao orçamento de linhas) e expor a geometria do triângulo: toques, compressão, distância do breakout em ATR, corpo da vela.
- [x] 1.2 Implementar `detect_confirmed_hammer`: martelo na barra anterior, sweep do mínimo de 20 barras com reclaim, fecho da barra de decisão acima do máximo do martelo; suporte e espaço até à resistência medidos só com barras anteriores.
- [x] 1.3 Criar `backend/agents/setup_scoring.py` com `score_triangle` / `score_hammer`, gates fixos (55/0,50 e 60/0,55) e bónus de confluência limitado a +9.
- [x] 1.4 Ligar o scoring ao `day_trader` apenas quando `setup_filter` ∈ {triangle, hammer}; o caminho legado (`setup_filter=None`) não muda.

## 2. Gate único

- [x] 2.1 `BaseAgent.propose` usa o gate do setup quando existe e grava `quality_gate` em todas as propostas.
- [x] 2.2 O orquestrador não repete `below_agent_quality/confidence` para propostas com `setup_gate_passed`.
- [x] 2.3 Jev e DeepSeek usam `below_model_prefilter`; a omissão de um modelo fica no verdict (`llm_fallback_detail:<razão>`).
- [x] 2.4 Remover do script de backtest o zerar dos limiares genéricos para braços de padrão.

## 3. Veto e divergência

- [x] 3.1 `EngineConfig.jev_veto_policy` (`absolute` por omissão) e `backend/agents/veto_policy.py`.
- [x] 3.2 Aplicar a política no replay e no runtime; orquestrador e Risk Gate distinguem `jev_rejected`, `jev_abstained`, `manual_review_divergence` e não re-vetam via probabilidade quando o veto foi recusado.
- [x] 3.3 Guardar a recomendação do Jev antes do DeepSeek (`signals.jev_recommendation`).

## 4. Trace, contrafactual e braços

- [x] 4.1 `backend/agents/decision_trace.py`: um trace por proposta com gate, componentes, sinais Jev, DeepSeek e etapa final; `metrics.decision_stages`.
- [x] 4.2 `backend/research/model_arms.py`: contrafactual (barra seguinte, stop vence empate, gap adverso, 5 dias, mesmos custos) e braços A/B/C, independentes e sem sobreposição.
- [x] 4.3 Payload do walk-forward com `decision_traces` e `model_arms`; script imprime a tabela de braços e aceita `--jev-veto-policy`.
- [x] 4.4 Testes: `backend/tests/test_pattern_decision_pipeline.py` (18) e suites de agentes existentes verdes.

## 5. Próximos testes (pendentes)

- [x] 5.1 Correr triângulo com `--jev-mode hybrid --analyst` (`confidence_gated`), mesmos dados e custos; comparar braços A/B/C. Resultado em `docs/research/forex_triangle_hybrid_refine_20261130.json`: 31 propostas, 31/31 vereditos Jev e DeepSeek, 0 fallbacks. O Jev nunca rejeitou (reject_p máx. 0,35), por isso `absolute` e `confidence_gated` são idênticos nesta amostra. O DeepSeek recomendou `reduce` em 31/31 (confiança 0,40–0,68): só reduz o tamanho, não selecciona. Só 4 propostas foram filtradas por `below_jev_probability` (qualidade 57–58), com contrafactual +2,38R. Nenhum sinal do Jev, do DeepSeek ou da qualidade do setup separa vencedores de perdedores (médias quase iguais). Contrafactual das 31: +8,17R, 13 ganhos (42%).
- [ ] 5.2 Decidir o papel do martelo: com o filtro de tendência H1/H4 em alta, o martelo estrutural deu 0 propostas (20 sweeps confirmados, todos contra a tendência). Não relaxar regras sem nova hipótese versionada.
- [ ] 5.3 Medir o efeito do `agent_loss_streak_pause`: no smoke GBPUSD bloqueou 13 triângulos após 3 perdas seguidas (confirmado no híbrido: 5 desses 13 teriam atingido o alvo, +11,8R vs -9,2R).
- [ ] 5.4 Alargar histórico/pares até 30–50 trades de triângulo fora da amostra antes de qualquer promoção; não ajustar pesos nos folds de 2026-11-30.
- [x] 5.5 Validar OpenSpec strict (`openspec validate refine-pattern-decision-pipeline --strict`).
- [x] 5.6 Triângulo determinístico em 6 pares (EURUSD, GBPUSD, USDJPY, USDCAD, AUDUSD, USDCHF), 7 meses de M15 (`data/ctrader_history_v2`, 5 folds, 3,0 bps, sem limites de posições): `docs/research/forex_triangle_det_6pairs_20261130.json`. 349 propostas. O replay executado não é utilizável: `agent_loss_streak_pause` bloqueou 242 propostas (5 pares ficam sem trades a partir do fold 2). O contrafactual com uma posição por símbolo dá 144 trades, **-9,13R**, expectativa -0,063R, win 34,7%, PF 0,92, drawdown 32,6R. Custos 25,5R no total (0,177R/trade) contra +16,3R brutos (+0,113R/trade): o custo consome a vantagem bruta. Por par: AUDUSD +9,46R, USDCAD +1,50R, GBPUSD +0,11R, USDCHF -1,65R, EURUSD -4,44R, USDJPY -14,11R. A qualidade do setup não prevê o resultado (tercil alto: -0,276R/trade; baixo: -0,063R). O +10,67R do híbrido em EURUSD/GBPUSD (5000 barras) não se reproduz num histórico maior.
- [x] 5.7 `triangle-costgate-v1` (`max_cost_r=0.10`, protocolo pré-registado em design.md D6), 6 pares, 5 folds, 3,0 bps, `docs/research/forex_triangle_costgate_v1_20261201.json`. O gate rejeitou 82% das propostas (349 → 64). Contrafactual com uma posição por símbolo: desenho (< 2026-10-01) 18 trades, +1,75R, +0,097R/trade; bloco final (>= 2026-10-01, lido uma vez) 26 trades, +0,26R, +0,010R/trade, win 38%; com custos a 3x o bloco final dá -3,97R (-0,153R/trade). Sem gate, o bloco final dava -2,41R (-0,029R/trade). **Critérios do bloco final: 26 trades < 30 (falha), expectativa > 0 (passa por 0,01R), positiva a 3x custos (falha), nenhum par > 50% do R (falha: USDCAD +4,83R e USDJPY -2,96R com total +0,26R). Resultado: `INSUFFICIENT_EVIDENCE`, sem promoção.** O gate remove os custos piores (custo mediano 0,157R → 0,082R), mas o bruto restante é ~+0,09R/trade, que mal cobre o custo. O bloco final não é virgem (ver D6.4): a decisão real depende de dados >= Dezembro 2026.
- [ ] 5.8 Validação futura: descarregar histórico de Dezembro 2026 em diante com `scripts/fetch_ctrader_history.py` e avaliar `triangle-costgate-v1` sem alterar a regra, até >= 30 trades sem sobreposição.
