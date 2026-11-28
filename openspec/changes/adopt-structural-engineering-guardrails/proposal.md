# Proposal

## Why

As 15 changes ativas especificam corretamente **o que** o sistema deve garantir: point-in-time (`harden-market-data-and-time`), replay global (`unify-replay-and-quant-evaluation`), DSR/PBO com `N` do registo (`enforce-production-engineering-contract`). O defeito recorrente é outro. As garantias vivem em texto (specs, `CLAUDE.md`, dossiers) e não em estruturas que o código não consiga contornar. A auditoria de 26/11/2026 e a pesquisa de 28/11/2026 convergem no mesmo diagnóstico:

- **O replay não é determinístico por construção.** Há `datetime.now`/`time.time()` em 52 ficheiros de produção (31 em `backend/services/`, incluindo `engine.py`). Nenhum relógio é injetado, por isso o mesmo código não pode ser reexecutado com o mesmo resultado.
- **Há cinco motores de replay.** São eles `replay.py`, `replay_pipeline.py`, `pipeline_replay.py`, `global_replay.py` e `confluence_replay.py` (3157 linhas). O backtest de evidência já usou o motor errado (`pipeline_replay`, fill no close do sinal). Os dados da GitClear (2024–2026) mostram que o desenvolvimento assistido por IA multiplica duplicação e quase elimina refactoring, e é exatamente este o padrão.
- **A contagem de tentativas não é completa por construção.** O DSR exige `N` vindo do registo, mas scripts, Strategy Studio e o otimizador podem correr backtests fora de qualquer registo. `docs/research/` tem `_patterns_v2` a `_v7` mais variantes `no_pause`, e nenhuma destas iterações está contada. O estudo arXiv 2608.27734 mostra que (i) um oráculo com look-ahead e Sharpe 35 passa DSR e PBO intacto, e (ii) só um ledger completo e um espaço de ações validado detetam a inflação.
- **A arquitetura não tem fitness functions.** Há 30 ficheiros com mais de 500 linhas (`execution_engine.py` tem 2375, `repositories.py` 2312, `router.py` 2094), e nenhum contrato de imports impede que o domínio dependa de adaptadores ou storage.
- **Live e replay não veem os mesmos dados (encontrado na fase 3).** O pedido de barras ao cTrader vai até "agora", por isso a última barra devolvida pode ainda estar em formação, e o `build_market_snapshot` entregava-a aos agentes. O replay só mostra barras fechadas (`open + duração <= decisão`). Além disso, o engine ao vivo passava aos agentes `now = abertura da última barra`, e o replay `now = fecho`. Os mesmos agentes decidiam sobre dados e horas diferentes nos dois modos.

Esta change converte as garantias já especificadas em **estruturas verificáveis por máquina**. Não acrescenta funcionalidades de trading.

## What Changes

- **Relógio injetado e acesso causal:** uma interface `Clock` única (`SystemClock` em runtime, `ReplayClock` em replay) e um `MarketDataGateway` que recusa leituras com `available_at > clock.now()`. Proíbe-se `datetime.now`/`time.time()` fora do módulo de relógio através de lint com allowlist decrescente.
- **Trial ledger completo por construção:** um único ponto de entrada (`evaluate_candidate`) para qualquer backtest que produza métricas. Cada avaliação é registada com config hash, data hash, commit e família de hipótese. Os scripts e serviços que chamem o kernel diretamente falham no contrato de imports. As iterações históricas de `docs/research/` entram no ledger. Um oráculo plantado tem de ser recusado pela fronteira estrutural.
- **Kernel de replay único:** `global_replay` passa a ser o único motor de eventos. `pipeline_replay`, `replay_pipeline` e `replay` são removidos ou reduzidos a adaptadores finos, com testes de paridade golden. `confluence_replay` mantém-se como estudo de cohort separado (conforme `quant-replay-evaluation`), mas consome o mesmo kernel de eventos.
- **Architecture fitness gates em CI:**
  - contratos `import-linter` por camadas;
  - orçamento de linhas por ficheiro (novos ≤ 500; existentes acima do limite não podem crescer);
  - deteção de duplicação com baseline decrescente;
  - proibição de relógio de parede.
  Cada gate falha o CI com uma mensagem que diz como reparar.

**BREAKING:**
- Scripts que corram backtests sem `evaluate_candidate` deixam de produzir resultados válidos como evidência.
- Código novo que use relógio de parede fora do módulo `clock` falha o CI.
- `pipeline_replay` deixa de existir como motor independente.

## Capabilities

### New Capabilities

- `injected-clock-causal-access`: relógio injetado, gateway de dados que recusa o futuro e proibição verificável de relógio de parede.
- `trial-ledger`: registo completo de tentativas por construção, famílias de hipótese e espaço de ações validado.
- `single-replay-kernel`: um motor de eventos para backtest, shadow e runtime, com paridade provada.
- `architecture-fitness-gates`: contratos de camadas, orçamento de tamanho, duplicação e relógio verificados em CI com ratchet.

### Modified Capabilities

Nenhuma em `openspec/specs/`, que está vazio. Esta change **implementa estruturalmente** requisitos já declarados em `market-data-causality`, `quant-replay-evaluation`, `statistical-edge-protocol` e `engineering-contract`, sem os substituir. O mapeamento está em `design.md` §Relação com changes existentes.

## Impact

- **Código:** novo `backend/core/clock.py`, `backend/core/market_data_gateway.py` e `backend/research/trial_ledger.py`; `backend/agents/{global_replay,pipeline_replay,replay_pipeline,replay,walk_forward,quant_evaluation}.py`, `backend/services/engine.py` e os 52 ficheiros com relógio de parede (por fases); `backend/run_backtest*.py` e `scripts/backtest_*`.
- **Ferramentas:** `import-linter` e um detetor de duplicação em `[dev]`; `scripts/fitness/` com baselines versionados.
- **CI:** novo job `architecture-fitness` em `.github/workflows/ci.yml`.
- **Base de dados:** tabela ou JSONL append-only do trial ledger; sem alterar o ledger operacional.
- **Operação:** nenhuma alteração de risco, execução ou Live. `ctrader_autotrade` e Live permanecem desativados.

## Out of Scope

- Reescrever `execution_engine.py`, `repositories.py` ou `router.py` de uma vez. O orçamento de linhas só impede crescimento, e a divisão é feita de forma oportunista.
- Configuração de ferramentas de desenvolvimento com IA (`CLAUDE.md`, hooks do Claude Code, limites de WIP). Foi proposta como capability `agent-development-workflow` e retirada por decisão do operador em 28/11/2026: não altera o código que corre na Railway.
- Novos critérios estatísticos. DSR, PBO e os limiares continuam definidos em `statistical-edge-protocol`.
- Garantir rentabilidade.
