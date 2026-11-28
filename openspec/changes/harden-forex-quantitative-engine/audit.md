# Auditoria Forex — baseline e rastreabilidade

Baseline: [4b427966](https://github.com/agataofrancisco/Vibe-Trading-v2/commit/4b427966d9329f978e1aa86c524410e208c14762). Análise estática dirigida; não foi executada a suite nem reproduzido o backtest. Linhas referem-se a esse commit. Confirmar no HEAD local e classificar CONFIRMED, REFUTED, ALREADY_FIXED ou NOT_RUN com prova. Não assumir que riscos potenciais são bugs reproduzidos.

| ID | Severidade proposta | Evidência e hipótese | Prova mínima |
|---|---|---|---|
| VT-FX-001 | P0 | [quant_evaluation.py L309–350](https://github.com/agataofrancisco/Vibe-Trading-v2/blob/4b427966d9329f978e1aa86c524410e208c14762/backend/agents/quant_evaluation.py#L309-L350): componentes dos grupos parecem apenas metadados; train_data não utilizado. | Fixture A/B/C/F com respostas controladas, traces de invocação e decisões diferentes quando esperado; verificar treino ou declarar estratégia fixa. |
| VT-FX-002 | P0 | [quant_evaluation.py L285–303](https://github.com/agataofrancisco/Vibe-Trading-v2/blob/4b427966d9329f978e1aa86c524410e208c14762/backend/agents/quant_evaluation.py#L285-L303): iloc comum a M15/H4 e símbolos. | Mesmos limites UTC, warmup separado, gaps e HTF em formação; prefix invariance. |
| VT-FX-003 | P0 | [quant_evaluation.py L597–602](https://github.com/agataofrancisco/Vibe-Trading-v2/blob/4b427966d9329f978e1aa86c524410e208c14762/backend/agents/quant_evaluation.py#L597-L602): compara max_drawdown_r com tolerância percentual e default 0. | Série equity calculada à mão, R e % distintos; ausência de métrica não passa. |
| VT-FX-004 | P0 | [replay_pipeline.py L306–334](https://github.com/agataofrancisco/Vibe-Trading-v2/blob/4b427966d9329f978e1aa86c524410e208c14762/backend/agents/replay_pipeline.py#L306-L334): size contínuo pela distância planeada; [L368–385](https://github.com/agataofrancisco/Vibe-Trading-v2/blob/4b427966d9329f978e1aa86c524410e208c14762/backend/agents/replay_pipeline.py#L368-L385) custo bps. | Gap dentro de SL/TP, volume abaixo do mínimo, margem, moeda e custos bid/ask; comparar quantity_rules e execução. |
| VT-FX-005 | P0 | [replay_pipeline.py L124–134](https://github.com/agataofrancisco/Vibe-Trading-v2/blob/4b427966d9329f978e1aa86c524410e208c14762/backend/agents/replay_pipeline.py#L124-L134) e L569–580: dedup por proposta/barra; dossier refere 95 posições simultâneas no perfil aberto. | Setup persistente por seis barras, restart e cooldown; apenas uma entrada salvo reentrada explícita. |
| VT-FX-006 | P1 | [day_trader.py L107–227](https://github.com/agataofrancisco/Vibe-Trading-v2/blob/4b427966d9329f978e1aa86c524410e208c14762/backend/agents/day_trader.py#L107-L227): strength máximo pode não corresponder ao tipo/nível; stop usa PO3 mesmo sem match. deterministic.py: SMA estado vs cruzamento; RSI loss zero. Dossier indica PO3 ainda desligado do runtime. | Fixtures independentes, long/short, PO3 oposto, padrões concorrentes, RSI monotónico/flat, crossover/warmup; prova de runtime. |
| VT-FX-007 | P1 | [jev.py L41–103](https://github.com/agataofrancisco/Vibe-Trading-v2/blob/4b427966d9329f978e1aa86c524410e208c14762/backend/agents/jev.py#L41-L103) e day_trader L205–227: pesos manuais, scores sobrepostos e sigmoid sem calibração demonstrada. | Score rotulado heurístico; ablation por feature, calibração temporal com Brier/log-loss/reliability e incerteza. |
| VT-FX-008 | P0 | [replay_pipeline.py L236–300](https://github.com/agataofrancisco/Vibe-Trading-v2/blob/4b427966d9329f978e1aa86c524410e208c14762/backend/agents/replay_pipeline.py#L236-L300), L387–389 e L628–645: equity realizada no gate, MTM final; ordem simultânea e reserva a verificar. | MTM intraperíodo, HWM, duas ordens concorrentes, símbolos permutados, reserva/release/partial fill; conservação financeira. |
| VT-FX-009 | P0 | runtime.py L290–304 reserva pela conta configurada; dossier T013 não executado e T017 custos não confirmados. live_trading_guard.py L45–61 deve ser auditado para conta/ambiente desconhecidos. | Troca de conta durante inferência/dispatch, timeout ACK, reconciliação, reconnect, protecção, unknown environment fail closed. |
| VT-FX-010 | P0 | quant_evaluation.py L90–95 purge/embargo 5 barras; L583–669 critérios P1–P6 não demonstram Q1–Q12 completos. | Labels longos cruzando folds, holdout imutável, manifesto de trials, stress, bootstrap, DSR/PBO e relatório inconclusivo quando faltam dados. |

## Baseline reportado (não reproduzido)

Fonte: docs/production-readiness/03-engineering-contract-remediation.md, secções 7–9. Motor antigo: 26 trades, -0,328R, PF 0,63, -6,38%. Motor corrigido, uma posição por carteira: 3 trades, +0,120R, PF 1,17, +0,59%. Uma posição por símbolo: 30 trades, +0,122R, PF 1,16, +1,42%. Perfil aberto: 553 trades, +0,107R, PF 1,14, -8,70%. Nenhum prova edge. Todos research only. G0 FAIL e restantes BLOCKED no último estado documentado; recalcular, não reutilizar como estado actual.

## Referências de engenharia e investigação

| Fonte | Padrão a estudar | Aplicação |
|---|---|---|
| https://github.com/nautechsystems/nautilus_trader | Motor de eventos comum | Paridade de decisões/replay |
| https://nautilustrader.io/docs/latest/concepts/architecture/ | Componentes de execução e risco | Contratos sem reescrita |
| https://github.com/QuantConnect/Lean | Fill, fee, slippage e margin models | cTrader reality model |
| https://www.quantconnect.com/docs/v2/writing-algorithms/securities/asset-classes/forex/handling-data | Bid/Ask Forex | Dados executáveis |
| https://www.freqtrade.io/en/stable/lookahead-analysis/ | Detecção de leakage | Prefix invariance |
| https://www.freqtrade.io/en/stable/recursive-analysis/ | Sensibilidade ao warmup | Indicadores recursivos |
| https://github.com/spotware/OpenApiPy | SDK oficial | Protocolo cTrader |
| https://github.com/spotware/ctrader-python-algo-samples | Indicadores de referência | Fixtures independentes; API Algo distinta da Open API |
| https://help.ctrader.com/open-api/ | Contrato oficial | Heartbeat, volumes, limites, ticks, autenticação |
| https://github.com/XScryer/tick-replay | Replay de ticks experimental | Investigar Bid/Ask; auditar maturidade |
| https://github.com/pst-group/pysystemtrade | Negociação sistemática | Forecasts e risco de carteira |
| https://www.nber.org/papers/w7613 | Formalização de padrões gráficos | Detecção vs poder preditivo |
| https://escholarship.org/uc/item/4w1110bb | Probability of Backtest Overfitting | Seleção múltipla |
| https://doi.org/10.2139/ssrn.2460551 | Deflated Sharpe Ratio | Múltiplos trials e não-normalidade |

Verificar fontes, versões, licenças e aplicabilidade antes de incorporar código. Nenhuma referência demonstra rentabilidade universal. Documentar metodologia e limitações, incluindo custos intradiários e estudos Forex de Neely/Weller.
