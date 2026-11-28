# Tasks

Todas as tarefas estão pendentes. Trabalhar em ordem de dependência; cada checkbox exige evidência executada no código real, não apenas ficheiro criado. Ver audit.md e design.md. P0 antes de novos playbooks ou optimização.

## 0. Baseline, integridade e rastreabilidade (G0)

- [ ] 0.1 Ler AGENTS.md, arquitectura, config OpenSpec, changes abertas, dossier de produção; confirmar HEAD e worktree.
- [ ] 0.2 Inventariar entradas API/engine e todos os paths replay/runtime; produzir grafo de chamadas real com funções/ficheiros.
- [ ] 0.3 Mapear VT-FX-001–010 a requisitos, testes e changes existentes; classificar confirmado/refutado/já corrigido/pendente, sem duplicar tarefas.
- [ ] 0.4 Reproduzir baseline com dados cacheados e comandos documentados; guardar hashes, parâmetros e resultados sem sobrescrever originais.
- [ ] 0.5 Executar checks OpenSpec/contrato/evidência e suite; identificar placeholders e tarefas sem prova, resolver ou reabrir com justificação.
- [ ] 0.6 Inspeccionar referências e licenças de audit.md; criar matriz de padrões adoptados/adaptados/rejeitados.
- [ ] 0.7 Adicionar checks relevantes à CI existente, incluindo ausência de evidência e estados inválidos; não forçar PASS em G0.

## 1. Avaliação causal e experimental (G1; VT-FX-001–003,010)

- [ ] 1.1 Criar red test para grupos A–H indistinguíveis e para train_data sem efeito; provar activação por traces e fixtures.
- [ ] 1.2 Implementar factory de pipeline por grupo, baseline sem IA, H shadow, unavailable como NOT_RUN.
- [ ] 1.3 Criar red test multi-timeframe por índices diferentes; substituir por janelas UTC e warmup separado.
- [ ] 1.4 Testar barras incompletas, pivots confirmados, DST, gaps, timestamps available_at e prefix invariance.
- [ ] 1.5 Testar R vs % vs moeda e métrica ausente/NaN; corrigir tipos e cálculos de drawdown, sem defaults permissivos.
- [ ] 1.6 Implementar splits por intervalos de labels, purge/embargo e bloqueio de holdout; testar eventos e trades de duração longa.
- [ ] 1.7 Testar paridade das decisões no replay/runtime sob inputs congelados; identificar caminho autoritativo e limitar legados.
- [ ] 1.8 Registar artefactos e executar regressão de causalidade; não declarar G3 PASS.

## 2. Realismo cTrader, sizing e carteira (G1/G2; VT-FX-004,008)

- [ ] 2.1 Criar fixtures independentes de volume mínimo, step, lote/protocol units, conversão de moeda e stop risk.
- [ ] 2.2 Extrair/reutilizar contrato de reality model comum com quantity_rules e financial_units.
- [ ] 2.3 Revalidar preço de execução, RR líquido, risco, margem e reserva; rejeitar quantidade não executável.
- [ ] 2.4 Implementar Bid/Ask, taxas, spread sem duplicação, slippage, gaps, swaps e latência; marcar OHLC aproximação.
- [ ] 2.5 Testar partial fills, reject, cancel, timeout, reserva idempotente e recuperação sem dupla exposição.
- [ ] 2.6 Calcular MTM contínuo, PnL realizado/não realizado, drawdown %, moeda e R; reconciliar ledger.
- [ ] 2.7 Testar candidatos simultâneos, permutação de símbolos e limites de exposição agregada/moeda.
- [ ] 2.8 Testar capital $10 contra metadados reais ou fixtures explicitamente hipotéticas; não simular lotes impossíveis.
- [ ] 2.9 Comparar custos modelados com broker Demo autorizado; ausência de dados mantém T017/Q11 pendentes.

## 3. Oportunidades e playbooks (G1/G2; VT-FX-005,006)

- [ ] 3.1 Reproduzir duplicação do mesmo setup após cooldown e restart.
- [ ] 3.2 Introduzir identidade persistente e estados Pattern/Setup/Signal/Intent/Position; migrar armazenamento se necessário.
- [ ] 3.3 Testar expiração, invalidação, confirmação, idempotência e regra de reentrada explícita.
- [ ] 3.4 Reconciliar PlaybookContract/registry com runtime, PO3 e replay; testar dispatch da implementação real.
- [ ] 3.5 Corrigir inconsistência strength/type/level e anchors de stop do Day Trader com fixtures concorrentes.
- [ ] 3.6 Clarificar SMA crossover vs estado; corrigir RSI monotónico/flat e validar EMA/ATR/warmup contra referência.
- [ ] 3.7 Separar playbooks candidatos PO3, trend pullback, breakout e mean reversion; sem criar regras novas até P0 resolvidos e hipóteses pré-registadas.
- [ ] 3.8 Testar fixtures long/short, positivas, negativas e casos limite; medir MFE/MAE e deteccões com ground truth quando disponível.

## 4. Segurança operacional (G2; VT-FX-009)

- [ ] 4.1 Auditar cTrader adapter/client contra docs oficiais e cobertura de testes.
- [ ] 4.2 Implementar/verificar binding de conta, ambiente, quote/config e autorização até dispatch; reproduzir T013.
- [ ] 4.3 Testar conta/ambiente desconhecidos, troca durante inferência, ACK timeout e reconnect; bloquear entradas sem duplicar ordens.
- [ ] 4.4 Validar heartbeat, rate limit, OAuth, resubscription e reconciliação broker; mocks no transporte, não na função sob teste.
- [ ] 4.5 Verificar SL/TP reais e fallback seguro, permitir redução de risco sob bloqueio de entradas.
- [ ] 4.6 Mapear O1–O9 aos gates/controlos existentes e testar todos os entrypoints, inclusive manuais e estratégias geradas.
- [ ] 4.7 Verificar que autorização Live depende de evidência actual G0–G6 e aprovação humana; não activar Live.
- [ ] 4.8 Executar testes adversariais e suite de regressão, registar resultados reais e blockers.

## 5. Dados e validação quantitativa (G3; VT-FX-007,010)

- [ ] 5.1 Auditar cobertura cTrader por símbolo/timeframe; backfill read-only paginado e limitado, manifestos e gaps.
- [ ] 5.2 Obter Bid/Ask ticks onde permitido; distinguir replay granular de OHLC e não promover scalper sem evidência.
- [ ] 5.3 Renomear/documentar score heurístico do Jev sem o tratar como P(win); compatibilidade e migração dos consumidores.
- [ ] 5.4 Medir redundância/ablation de features e contribuição dos confirmadores usando dados development.
- [ ] 5.5 Definir label/horizonte, sizing/custos e tolerância pré-aprovada; congelar protocolo, dados e parâmetros antes de holdout.
- [ ] 5.6 Implementar calibração OOS, Brier/log loss/reliability, amostra e IC; bloquear quando insuficiente.
- [ ] 5.7 Executar walk-forward e holdout uma vez conforme protocolo, registar todos os trials, baselines e falhas.
- [ ] 5.8 Executar Q1–Q12, block bootstrap, stress, sensibilidade, DSR/PBO e Monte Carlo conforme requisitos e viabilidade; registar NOT_RUN se necessário.
- [ ] 5.9 Reportar expectancy líquida, PF, drawdown, equity, custos, censored, rejeições, latência, regimes e carteira; nunca confundir R com dinheiro.
- [ ] 5.10 Recalcular dossier G0–G3 sem relaxar thresholds; se edge falhar, manter research/demo e reportar.

## 6. IA incremental e shadow (G3/G4)

- [ ] 6.1 Implementar cassettes, versões, orçamento, timeout, latência e fallback explícito para Jev/DeepSeek/Qwen.
- [ ] 6.2 Testar outputs inválidos, preços inventados, dados externos adversariais e ausência de fornecedor.
- [ ] 6.3 Comparar grupos A–H em oportunidades equivalentes e política fixa; sem provider pago obrigatório.
- [ ] 6.4 Demonstrar ganho incremental com incerteza OOS ou manter IA shadow; não deixar IA alterar risco/config.
- [ ] 6.5 Preparar protocolo forward test Demo/Shadow, autorização do operador, monitorização e reconciliação; sem ordens reais.
- [ ] 6.6 Executar apenas validação Demo autorizada, reportar período, custos observados, incidentes e divergências.

## 7. Fecho e revisão (G0–G6)

- [ ] 7.1 Executar validação strict da change e reconciliar tarefas relacionadas com evidência sem duplicação.
- [ ] 7.2 Executar full suite, checks contratuais, adversarial battery e build frontend; skipped não é PASS.
- [ ] 7.3 Actualizar evidence registry, dossier, documentação, comandos reproduzíveis e matriz VT-FX.
- [ ] 7.4 Comparar baseline e motor corrigido sem escolher perfil apenas pelo retorno; apresentar resultados negativos.
- [ ] 7.5 Revisar migrações, rollback, compatibilidade e blockers externos; entregar relatório final e pedir aprovação para arquivar.
- [ ] 7.6 Manter Live desarmado. G5/G6 são processos existentes separados e exigem aprovação humana; não os marcar por conclusão desta change.
