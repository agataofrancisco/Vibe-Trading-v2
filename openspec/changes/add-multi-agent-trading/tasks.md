# Tasks

## 1. Fundações

- [x] 1.1 Criar `backend/domain/agent_models.py` com `AgentFeatures`, `TradeProposal`, `JevVerdict`, `OrchestratorDecision`, `GlobalRiskDecision` e `AgentCycleResult`; verificar com testes de validação Pydantic para propostas válidas e inválidas.
- [x] 1.2 Adicionar os campos multi-agente a `EngineConfig` e as variáveis de ambiente a `backend/.env.example`; verificar que uma configuração antiga carrega com os defaults e que os novos campos persistem.
- [x] 1.3 Adicionar suporte W1 ao adapter cTrader e ao `ctrader_client`, com fallback de agregação a partir de D1; verificar com um teste que mocka a rejeição de W1 e confirma a origem `aggregated_d1`.
- [x] 1.4 Implementar o helper de snapshot multi-timeframe com cache, timeout por símbolo e degradação por timeframe; verificar com teste unitário que mocka `get_bars` para M1–W1 e para um timeframe em falta.
- [x] 1.5 Implementar em `backend/agents/features.py` os indicadores base (ATR, EMA, body/wick ratios, volume relativo, doji); verificar com fixtures sintéticas e valores esperados.
- [x] 1.6 Implementar as features ICT (liquidity sweep, estrutura, BOS/CHOCH, FVG, order block, premium/discount, Power of Three, sessão); verificar com testes para cada cenário e para dados insuficientes.
- [x] 1.7 Documentar os contratos e as features em `docs/MULTI_AGENT_PLAN.md`; verificar que os nomes, campos e limites documentados correspondem aos modelos implementados.

## 2. Agentes

- [x] 2.1 Criar `backend/agents/base.py` com o protocolo de agente e validação comum de direção, RR e níveis; verificar com testes de propostas inválidas rejeitadas.
- [x] 2.2 Implementar o Scalper (M1–M15, doji, rejeição, engulfing, sweep, spread, sessão); verificar com fixtures de setup válido e de `no_trade`.
- [x] 2.3 Implementar o Day Trader (M15–H4, Power of Three, deslocamento, BOS + FVG, EMAs); verificar com fixtures de distribuição, conflito com EMA H4 e `no_trade`.
- [x] 2.4 Implementar o Swing (H4–W1, tendência 50/200, estrutura, pullback, Po3); verificar com fixtures de pullback válido, preço estendido e `no_trade`.
- [x] 2.5 Criar um harness de replay que corre os três agentes sobre barras históricas e devolve propostas e métricas; verificar que duas execuções do mesmo dataset produzem os mesmos resultados.
- [x] 2.6 Documentar as regras, limiares e limites de cada agente em `docs/MULTI_AGENT_PLAN.md`; verificar que a documentação corresponde aos testes.

## 3. Jev

- [x] 3.1 Implementar o scorer determinístico com probabilidade, confiança, recomendação e size multiplier; verificar monotonicidade e limiares `approve`/`reduce`/`reject`.
- [x] 3.2 Implementar `backend/agents/jev_llm.py` com cliente do Jev Decisions API (`state` + `questions` tipadas Choice/Score/Noul), timeout, retry e parsing; verificar com `httpx` mockado para sucesso, timeout, resposta inválida e HTTP 4xx.
- [x] 3.3 Adicionar cache por hash, circuit breaker e limite de chamadas por minuto; verificar que uma falha repetida abre o circuito e usa o determinístico.
- [x] 3.4 Implementar a composição híbrida e o registo de calibração/Brier; verificar que o Jev nunca recebe ou altera preços e que divergências fortes preservam o determinístico.
- [x] 3.5 Documentar `AGENT_JEV_MODE`, `OPENROUTER_*` e o comportamento de fallback em `docs/MULTI_AGENT_PLAN.md`; verificar que as variáveis documentadas são as lidas pelo código.
- [x] 3.6 Corrigir a integração após research do OpenRouter: usar `typesafe/jev-1.14` no Decisions API, não `/chat/completions`; mapear Choice/Score/Noul, manter o código como decisor e expor `signals`; verificar com testes focados.
- [x] 3.7 Implementar `backend/agents/llm_analyst.py` com `AnalystSettings`/`AnalystClient` (chat completions + strict JSON schema `trade-analyst-v1`) e os modelos `AnalystVerdict`/`AnalystRiskFlag`; verificar com `httpx` mockado o shape do request, o parsing tipado e o estado sem preços.
- [x] 3.8 Adicionar cache, rate limit, circuit breaker, fallback e as variáveis `AGENT_ANALYST_*` ao `backend/.env.example`; verificar que preços e segredos são removidos recursivamente do estado e que chaves de preço na resposta são ignoradas.
- [x] 3.9 Compor `deterministic + Jev + analyst` em `evaluate_proposal`/`compose_with_analyst` (downgrade-only, sem upgrade e sem vetar o Risk Gate), perseguir o veredicto como `verdict_json` e expor o analyst na API e UI; verificar com testes focados e `npm --prefix frontend run build`.

## 4. Orchestrator

- [x] 4.1 Implementar a filtragem de propostas elegíveis por limiares, agente ativo e caps; verificar com propostas abaixo/acima dos limiares.
- [x] 4.2 Implementar prioridade por timeframe, desempate, override e bloqueio do Scalper; verificar com uma matriz de conflitos em testes.
- [x] 4.3 Implementar a seleção de no máximo uma proposta por símbolo e a persistência dos motivos de rejeição; verificar que um ciclo com três propostas elegíveis produz uma seleção e duas rejeições auditadas.
- [x] 4.4 Documentar as regras de conflito em `docs/MULTI_AGENT_PLAN.md`; verificar que cada regra tem um teste correspondente.

## 5. Risk Gate

- [x] 5.1 Implementar snapshots de equity e cálculo do high-water mark/drawdown; verificar com uma série de equity e um drawdown acima do limite.
- [x] 5.2 Implementar limites de exposição total e por grupo de correlação; verificar com posições abertas em USD e índices.
- [x] 5.3 Implementar orçamentos e caps por agente; verificar que um agente no limite é reduzido/rejeitado e um agente desativado é sempre rejeitado.
- [x] 5.4 Implementar o kill switch manual e automático, com bloqueio de entradas e permissão de exits; verificar ambos os caminhos e a persistência do evento.
- [x] 5.5 Implementar o contrato `approve`/`reduce`/`reject` e o comportamento fail-closed; verificar com equity, exposição ou spread indisponíveis.
- [x] 5.6 Documentar todos os limites e defaults em `docs/MULTI_AGENT_PLAN.md`; verificar que os valores documentados coincidem com `EngineConfig`.

## 6. Persistência e Monitoring

- [x] 6.1 Adicionar as tabelas `agent_proposals`, `agent_decisions`, `agent_performance_daily` e `account_equity_snapshots` com índices; verificar com `init_db()` numa base temporária.
- [x] 6.2 Implementar os repositórios de propostas, decisões, performance e equity; verificar com testes de criação, leitura, unicidade e agregação.
- [x] 6.3 Implementar o cálculo de métricas por agente (trades, win rate, expectancy R, profit factor, max DD R, hold, slippage, Brier); verificar com um conjunto de trades conhecido.
- [x] 6.4 Implementar a deteção de degradação de edge e o feedback para Orchestrator/Jev; verificar os limiares de redução, desativação e recuperação.
- [x] 6.5 Documentar as métricas e a janela de degradação em `docs/MULTI_AGENT_PLAN.md`; verificar que a documentação corresponde às queries e aos testes.

## 7. Integração no Engine e Execução

- [x] 7.1 Adicionar o branch `multi_agent` em `engine._scan_item`, com snapshot assíncrono e bar state `symbol|MULTI`; verificar com um teste de engine que mocka o runtime multi-agente.
- [x] 7.2 Implementar a conversão de proposta para `StrategyAnalysis` e `WatchlistItem(timeframe="MULTI")`; verificar que a posição usa a chave `MULTI` e que a análise mantém o timeframe real.
- [x] 7.3 Implementar `proposal_id` determinístico e deduplicação por DB; verificar que o mesmo ciclo não executa duas vezes.
- [x] 7.4 Aplicar o size multiplier do Risk Gate e o orçamento do agente no dimensionamento final; verificar com testes de tamanho base, redução e limite por agente.
- [x] 7.5 Confirmar que os guards existentes (lifecycle, stops, conta, readiness, proteção, reconciliação) continuam ativos no caminho multi-agente; verificar com os testes focados existentes e novos testes de regressão.
- [x] 7.6 Documentar a integração e o rollback em `docs/MULTI_AGENT_PLAN.md`; verificar que o procedimento de desativação está descrito e é executável.

## 8. API e UI

- [x] 8.1 Adicionar os endpoints `/api/agents/status`, `/proposals`, `/performance`, `/config`, `/run-once` e `/{agent}/enable`; verificar com testes de contrato e de autenticação.
- [x] 8.2 Adicionar o painel de agentes na workspace Trade com estado, proposta selecionada, rejeições, Jev e Risk Gate; verificar com `npm --prefix frontend run build`.
- [x] 8.3 Documentar os endpoints e o painel em `docs/MULTI_AGENT_PLAN.md`; verificar que os exemplos de request/response correspondem aos testes.

## 9. Validação de Integração

- [x] 9.1 Correr `python -m pytest backend/tests -q` e confirmar que a suite completa passa sem regressões. (Passa com a única exceção de ambiente `test_git_tracks_no_sqlite_runtime_state`, que requer um repositório Git; o workspace não tem `.git`. A suite sem esse teste passou. Ver `docs/TRADEAGENT_ROADMAP.md` §18.)
- [x] 9.2 Correr o replay walk-forward e comparar as métricas por agente com o baseline de estratégia única; verificar que os resultados são reprodutíveis e documentados. (`backend/agents/walk_forward.py`, `scripts/replay_multi_agent_walk_forward.py`, 6 testes e `docs/research/multi_agent_walk_forward.json`; resultados em `docs/MULTI_AGENT_PLAN.md` §16.3.1.)
- [ ] 9.3 Validar o modo multi-agente em paper com `multi_agent_enabled=true` e `ctrader_autotrade=false`; verificar uma posição por símbolo, SL/TP corretos e audit completo.
- [ ] 9.4 Validar em conta cTrader Demo com auto-trade ativo; verificar ausência de ordens duplicadas, proteção sincronizada e kill switch funcional.
- [x] 9.5 Atualizar `docs/ARCHITECTURE.md` e `docs/TRADEAGENT_ROADMAP.md` com o novo modo, evidências e estado das fases; verificar que os diagramas e links continuam válidos. (A arquitetura canónica está em `ARCHITECTURE.md`; `docs/ARCHITECTURE.md` é um pointer estável. Roadmap atualizado em §18.)

## 10. Operação orientada a oportunidades e capital reduzido

- [x] 10.1 Separar risco por entrada de orçamento diário por agente (`agent_daily_risk_budget_pct`); permitir várias propostas qualificadas enquanto houver orçamento e preservar caps como circuit breakers; verificar redução/rejeição quando o orçamento é parcialmente/totalmente consumido.
- [x] 10.2 Persistir e calcular o risco inicial reservado apenas para propostas efetivamente executadas no dia UTC; expor o uso por agente no estado do painel; verificar que propostas selecionadas, mas não executadas, não consomem orçamento.
- [x] 10.3 Construir `JevContext` a partir de contexto histórico disponível no momento da decisão (estrutura, sessão, ATR e spread), sem preços executáveis nem dados futuros; verificar que o fallback determinístico recebe o mesmo contexto.
- [x] 10.3a Persistir o agente responsável no tracker de posição e usar essa atribuição ao calcular exposição e concorrência; manter posições antigas como `legacy` para migração segura.
- [ ] 10.4 Implementar um ranking de oportunidades entre ativos da watchlist antes da execução: filtrar mercado/dados/spread, pontuar setups comparáveis e reservar apenas os melhores candidatos não correlacionados; validar com replay multiativo realista.
- [x] 10.4a Implementar pré-ranking determinístico de liquidez, cobertura de dados e alinhamento de regime multi-timeframe; ordenar a avaliação multiagente por score e expor `GET /api/agents/opportunities`; verificar com fixtures de mercado alinhado, spread ausente e spread largo.
- [ ] 10.5 Criar uma política configurável de pausas por perdas consecutivas, degradação por regime e limite de custo (spread + comissão + slippage), sem usar um número fixo de trades como único controlo; validar em paper trading.
- [x] 10.5a Implementar uma pausa configurável por sequência de perdas realizadas por agente e expor limite/streak no painel; validar que apenas o agente afetado é bloqueado. A política de custo completo depende da comissão/slippage reais da corretora.
- [ ] 10.6 Adicionar ao painel uma vista de oportunidade por ativo: score, regime, custo estimado, correlação, risco restante e motivo de não seleção.
- [x] 10.6a Expor no painel a lista de oportunidades com score, regime, spread e motivos determinísticos; os dados de correlação e risco restante permanecem dependentes do ranking global de execução 10.4.
- [ ] 10.7 Executar paper trading com volumes mínimos e especificações reais da cTrader; documentar tamanho mínimo, margem, comissão e sizing possível para uma conta de 10 USD por símbolo.

## Workflow follow-up

- Arquivar a change depois de a revisão do projeto estar satisfeita.
- Verificar o resultado arquivado e a consistência das specs principais.
