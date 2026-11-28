# Design

## Context

O repositório possui FastAPI/Python, React, cTrader, agentes Scalper/Day Trader/Swing, vários caminhos de replay, registo de evidência e OpenSpec. O objectivo é endurecer contratos existentes, não acrescentar complexidade.

## Goals / Non-Goals

**Goals:** causalidade, paridade, segurança, métricas dimensionalmente correctas e evidência reproduzível; comparar hipóteses com baselines; preservar API e dados.
**Non-Goals:** lucro garantido, activação Live, Crypto, Airflow, novos brokers, novas estratégias antes dos P0, substituição do stack.

## Decisions

### D1 — Um núcleo de decisão e vários adaptadores

Market Data -> Causal Snapshot -> Features -> Pattern Events -> Playbook/Setup -> Signal -> Scoring -> Portfolio Allocator -> Risk Authorization -> Execution Adapter -> Outcome/Evidence.

Scalper, Day Trader e Swing são perfis/consumidores de playbooks; não duplicam regras de preços, risco ou custos. Replay e runtime chamam a mesma função determinística de decisão; adaptadores variam na origem do relógio, dados e fills. Inventariar replay_pipeline, pipeline_replay, global_replay, walk_forward, quant_evaluation, run_backtest_real, studio_backtests e backtesting_agent. Manter paths legados apenas com finalidade explícita, etiqueta research e testes de paridade. Evitar acesso a atributos privados entre motores. Configuração versionada e hash do código/dependências.

### D2 — Tempo e disponibilidade

Cada evento tem event_time UTC, available_at e origem. Barras HTF só depois de fechadas; pivots depois de confirmação. Janela [start,end) por timestamp comum, warmup exclusivamente anterior, sem trades fora da janela. Split 70/15/15 cronológico conforme protocolo existente; purge por sobreposição real de intervalos de labels/outcomes e embargo justificado. Separar treino, validação e final holdout; nunca reoptimizar após acesso. Se faltam dados, bloquear promoção. Usar 12–24 meses como alvo de recolha, não garantia. Dados cTrader Demo read-only, manifests com cobertura, hash, gaps, timezone, custos e versão. Não preencher futuro nem confundir tick volume com volume negociado.

### D3 — Contratos e lifecycle

PatternEvent(id, type, direction, origin, confirmed_at, strength, level, evidence); Setup(id, strategy_version, symbol, direction, origin_structure_id, state, expires_at, invalidation); Signal(setup_id, available_at, entry_rule, stop_rule, target_rule); OrderIntent(account, environment, config_version, signal_id, expiry, quote_version, risk_reservation_id); Fill(broker_order_id, executed_price, quantity, fees, time); Position; Outcome(available_at, gross/net R, currency, reason).

Estados DETECTED -> MONITORING -> CONFIRMED -> RISK_REVIEW -> ORDER_PENDING -> EXECUTED -> MANAGING -> CLOSED; alternativas INVALIDATED, EXPIRED, REJECTED, CANCELLED. Persistência/restart, transições idempotentes e identidade estável sem timestamp da barra corrente como única chave. Reentrada só por regra versionada com novo evento. Utilizar PlaybookContract existente, versionamento e fixtures; separar pattern detection, confirmação, entry/stop/target e sizing. PO3 long/short espelhado; sem anchor de setup alheio; SMA crossover vs trend-state explícito. Validar ATR/EMA/RSI contra cálculo independente, incluindo flat e zero loss.

### D4 — cTrader reality model

Extrair/reutilizar quantity_rules, financial_units, risk_engine e broker adapter. Definir quantidade em lotes/units/protocol volume com conversão inequívoca, arredondar para baixo e rejeitar abaixo do mínimo. Calcular risco monetário no preço executável, incluindo custos estimados e conversão de moeda; validar margem livre e limites no dispatch. Se alteração material de quote ou conta, invalidar autorização/reavaliar. Não alargar stop ou aumentar quantidade para forçar entrada. Compra executa no ask, venda no bid; saída no lado oposto; custos não duplicados. Para candle-only, marcar aproximação e stop primeiro se SL/TP ambos tocados; gap adverso não fica limitado artificialmente a 1R. Modelar comissões, swaps/rollover, slippage, latência, rejects e fills parciais; comparar com dados do broker antes de T017/Q11. Sem dados tick, Scalper não recebe evidência de realismo suficiente.

Exemplo de fixture (hipotética, não recomendação): EURUSD/USD, mínimo 0,01 lote, pip $0,10, stop 20 pips, equity $10, limite 1% => risco $2 antes de custos contra $0,10 autorizado, rejeitar. Os valores reais dependem dos metadados do broker.

### D5 — Carteira, risco e dispatch

Equity = balance + unrealized PnL convertido; marcar posições a mercado a cada evento de avaliação, com HWM e daily loss coerentes. Separar R, %, moeda, pips, bps, lotes. Reservar risco atomicamente, contar pendentes e posições; converter/release idempotente em fill, reject, cancel, reconcile. Não libertar exposição ambígua em timeout. Ordem global determinística e política explícita para candidatos simultâneos (testar permutação). Exposição por moeda/factores e grupos correlacionados, não apenas contagem de símbolos. Sem informação crítica, bloquear entradas e permitir protecção/redução de risco conforme estado confirmado.

Gates operacionais O1 dados, O2 mercado/símbolo, O3 estratégia elegível, O4 setup, O5 viabilidade de execução, O6 carteira/risco, O7 conta/ambiente, O8 broker/reconciliação/protecção, O9 autorização/reserva. São verificações dos controlos existentes, não um framework paralelo. Bind account + environment + version + intent e confirmar imediatamente antes de dispatch; ambiente desconhecido rejeita entrada. Verificar rate limits oficiais (histórico 5/s e restante 50/s por ligação, heartbeat 10s, sujeitos a confirmação da versão), refresh, reconnect/resubscription, ACK, partial fill, timeout e reconciliação antes de retry.

### D6 — Experimentos e inteligência

HeuristicScore separado de ProbabilityEstimate calibrado; incluir label/horizonte, versão e cobertura. Sem calibração válida, não interpretar sigmoid como P(win) nem usar probabilidade para sizing. Medir redundância e ablation de features; separar detecção, predição e valor líquido. Comparar A–H definidos no protocolo existente, no-trade e SMA baseline; cada grupo tem factory de pipeline efectiva, trace de componentes chamados, configuração e oportunidades comuns. H shadow não executa. Para componentes não disponíveis, NOT_RUN, nunca substituir por baseline com nome diferente. Cassettes de IA com hashes de prompt/modelo/inputs e custo, relógio de disponibilidade, latência e fallback explícito; inputs externos não confiáveis. IA não altera preços, política activa, conta ou limites. Manter em shadow até ganho incremental OOS com IC.

Executar Q1–Q12 da spec existente sem reduzir critérios; reconciliar diferenças de versões explicitamente. Protocolo inicial: expectancy líquida positiva e IC95% block bootstrap que exclui zero, PF >=1,2, amostra justificada por poder estatístico (meta inicial 300 resolvidas), drawdown em % com tolerância pré-aprovada, stress de custos, holdout intocado, comparação incremental. DSR/PBO e Monte Carlo quando desenho/amostra permitem; caso contrário insuficiente. Reportar por estratégia/símbolo/regime/carteira, oportunidades rejeitadas separadas de fills, MFE/MAE, censored, latency/costs. Win rate não é lucro. Trials incluindo falhas e alterações; não seleccionar vencedor no holdout.

### D7 — Evidência e integração com changes existentes

Reusar G0 integridade, G1 correcção, G2 segurança, G3 edge, G4 shadow/demo, G5 release, G6 elegibilidade humana. Reconciliar com enforce-production-engineering-contract, unify-replay-and-quant-evaluation, harden-market-data-and-time, formalize-strategy-registry, harden-risk-and-portfolio, harden-ctrader-execution, implement-model-intelligence-contracts, persist-outcomes-and-calibration, secure-research-and-promotion, harden-operator-controls-and-observability, validate-demo-shadow-and-production, go-live-eligibility-and-release e add-multi-agent-trading. Mapear cada tarefa a requisito/teste existente; evitar duplicação de implementação e evidência; não marcar tarefas de outras changes sem validação. Se conflito de contrato, documentar e obter aprovação, não enfraquecer. Verificar que o gate real de entradas consome dossier aplicável; não apenas script offline. CI executa checks contratuais e testes relevantes; G3+ exige evidence limpa. Registar comandos/exit/log hash, commit/worktree, estratégia/modelo/política, dataset e config. Skip, indisponibilidade e ausência são NOT_RUN/BLOCKED/INSUFFICIENT_EVIDENCE. Não mascarar falhas com defaults.

## Risks / Trade-offs

- Ticks históricos podem ser limitados; distinguir pesquisa candle-only de validação executável.
- Custos e regras de broker variam por conta/símbolo; não inventar valores.
- Testes de paridade podem revelar regressões; preservar baseline antes da refactorização.
- IA introduz custo, latência, não-determinismo e leakage por memorização; shadow e cassettes.
- Mudanças de schema requerem migração compatível e rollback. Evitar alterações destrutivas.
- Um resultado negativo é resultado válido, não motivo para relaxar gates.

## Migration Plan

F0 baseline/evidência; F1 janelas, ablation e unidades; F2 reality model e carteira; F3 lifecycle/playbooks; F4 dados e validação; F5 IA shadow; F6 Demo supervisionada. Cada fase: red test -> fix -> green -> regressão -> evidência -> revisão. Separar commits e manter versões anteriores reproduzíveis. Se bloqueado externamente, parar promoção e continuar apenas tarefas independentes. Não armar nem executar Live. Não iniciar Demo com ordens sem autorização do operador.

## Open Questions

Confirmar cobertura histórica por símbolo/timeframe, custos e metadata da conta Demo, política de tolerância de drawdown e horizonte por playbook antes de congelar holdout. Confirmar conflitos entre changes abertas e requisitos actuais. Não assumir que dados de investigação equivalem a condições Live.
