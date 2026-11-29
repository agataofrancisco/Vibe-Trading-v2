# Design

## Context

A pesquisa de 28/11/2026 cruzou três corpos de evidência com o estado do repositório:

1. **Avaliação de estratégias com LLM.** Na arXiv 2608.27734, nenhuma estratégia descoberta por LLM sobrevive a avaliação honesta. Um oráculo com look-ahead passa DSR e PBO, e só um espaço de ações validado e um ledger completo resolvem o problema. Outras referências: López de Prado, *Backtesting* (SSRN 2606462); FINSABER; *The Alpha Illusion*.
2. **Arquitetura de sistemas de trading.** NautilusTrader, Tesser e qkt usam o mesmo kernel em backtest e live, trocam só adaptadores, e o estado é função do stream de eventos e não do relógio. Por trás está o padrão Functional Core / Imperative Shell.
3. **Desenvolvimento assistido por IA.**
   - Boas práticas do Claude Code: dar ao agente algo que devolva passa/falha, usar hooks para regras sem exceção e manter o `CLAUDE.md` abaixo de ~200 linhas.
   - *Context Before Code* (EASE 2026): existem zonas de não-delegação.
   - GitClear 2024–2026: com IA, a duplicação sobe e o refactoring cai.
   - Relatos sobre swarms: consomem 4–220× mais tokens e raramente superam um escritor mais um revisor mais uma barreira automática.

O repositório tem as specs certas, mas as garantias não são estruturais. Esta change fecha essa distância.

## Goals / Non-Goals

**Goals**

- Tornar o look-ahead **impossível por construção** no caminho de replay e research, e não apenas detetável.
- Tornar o `N` do DSR **completo por construção**: nenhuma avaliação com métricas escapa ao ledger.
- Ter **um** motor de eventos, com a paridade com os motores antigos provada antes de os remover.
- Impedir a regressão arquitetural com gates de CI determinísticos e ratchets que só podem melhorar.
- Fazer com que os agentes de trading vejam exatamente os mesmos dados e a mesma hora em live e em replay.

**Non-Goals**

- Refactor big-bang dos ficheiros grandes.
- Novas estratégias, novos agentes ou alterações de risco e execução.
- Substituir o `engineering-contract` ou o registo de evidência existente.

## Decisions

### D1. `Clock` como única fonte de tempo

`backend/core/clock.py` expõe:

```python
class Clock(Protocol):
    def now(self) -> datetime: ...   # sempre UTC, tz-aware

class SystemClock: ...               # runtime / paper / live
class ReplayClock:                   # replay, avançado só pelo kernel
    def advance_to(self, t: datetime) -> None: ...  # monotónico; recua → erro
class FrozenClock: ...               # testes
```

O `Clock` é passado por construtor ou por contexto explícito. É proibido obtê-lo de um singleton global dentro do domínio. A proibição de `datetime.now`, `datetime.utcnow`, `time.time`, `date.today` e `pd.Timestamp.now` fora de `backend/core/clock.py` é verificada por `backend/tests/test_wall_clock_guard.py`, um teste AST que corre na suíte normal, com allowlist em `backend/tests/wall_clock_allowlist.txt`. A allowlist começou com 39 ficheiros depois da fase 3 e só pode diminuir. `backend/agents/`, `backend/core/` e `backend/domain/` têm de estar limpos. O wall clock vive só em `SystemClock`; `utcnow_naive()` delega nele.

*Alternativa rejeitada:* `freezegun` nos testes. Mascara o problema nos testes sem tornar o replay determinístico.

### D2. `MarketDataGateway` recusa o futuro

Todo o acesso a barras, quotes e features no replay e na research passa por `MarketDataGateway(clock, source)`. Cada pedido devolve só registos com `available_at <= clock.now()` (o campo `available_at` vem de `market-data-causality`). Um pedido explícito por intervalo que ultrapasse `clock.now()` levanta `FutureDataAccessError`. Não há truncagem silenciosa.

O registo de features disponível a agentes e estratégias geradas (Strategy Studio, loops LLM) é um **allowlist** de features com contrato causal. Uma feature fora do registo não é invocável.

### D3. Trial ledger com ponto de entrada único

`backend/research/trial_ledger.py` define `evaluate_candidate(candidate, family_id, window, data, run, ledger, origin, scenario) -> TrialRecord`. É o **único** caminho que devolve métricas de desempenho. Cada chamada grava uma linha append-only:

```json
{
  "trial_id": "TR-<sha256[:12]>",
  "family_id": "<hipótese pré-registada ou 'exploratory:<slug>'>",
  "candidate_hash": "<sha256 da config canónica / código>",
  "data_hash": "<sha256 do dataset>",
  "window": {"role": "design|validation|holdout", "start": "...", "end": "..."},
  "commit": "<sha>", "dirty_snapshot_sha256": null,
  "metrics": {"sharpe": 0.0, "trades": 0},
  "origin": "script|studio|optimizer|llm_loop|manual",
  "created_at": "<SystemClock>"
}
```

- O `N` e a dispersão de Sharpe usados no DSR (`statistical-edge-protocol`) são calculados por `family_id` a partir do ledger (`backend/research/family_report.py`). Nunca são declarados à mão. Só contam trials `ok` de janelas `design`/`validation` no cenário `base`. Trials `invalid_leakage` e `error` ficam registados mas não contam, e o holdout mede o que sobreviveu à pesquisa.
- **Holdout:** a família é congelada com os braços finais antes de o holdout ser tocado. Só esses braços podem ser avaliados no holdout, e cada um apenas uma vez por cenário de custo. O cenário (`base`, `cost_x1.5`, `cost_x2.0`) é separado do `candidate_hash`, para que o cost stress continue possível sem abrir uma segunda pesquisa no holdout. O `QuantEvaluator` congela automaticamente os 8 braços de ablation antes do holdout, e um segundo `evaluate()` na mesma família é recusado.
- As famílias `exploratory:*` nunca são elegíveis para promoção sem uma nova família pré-registada (`scripts/research_ledger.py register`).
- **Estatística** (`backend/research/statistics.py`): Sharpe por observação, PSR, DSR (Bailey & López de Prado 2014) e PBO por CSCV com 16 partições sobre retornos diários alinhados (Bailey et al. 2014). Os testes reproduzem os dois resultados centrais da arXiv 2608.27734: o melhor de 100 ruídos tem PSR > 0,95 mas DSR < 0,95, e um oráculo com look-ahead passa o DSR (só a fronteira estrutural o trava).
- **Guarda** em vez de `import-linter`: `backend/tests/test_trial_ledger_guard.py` (AST) falha se um módulo fora de `backend/agents/` e `backend/research/` correr o kernel (`GlobalReplayEngine`, `ReplayPipelineDriver`, `replay_*_walk_forward`) sem `evaluate_candidate`/`run_recorded`, ou criar um `QuantEvaluator` sem `ledger=`. Três scripts de diagnóstico antigos estão numa lista que só pode encolher. O resultado deles não conta como evidência.
- **Pontos de entrada ligados:** `QuantEvaluator` (folds, holdout, cost stress), `run_backtest_real.py` (`--family`, `--window-role`), Strategy Studio (backtest, walk-forward, otimizador: `backend/research/studio_trials.py`) e `run_backtest.py` (demo sintética com ledger temporário).
- **Histórico:** `scripts/research_ledger.py import-history` converteu 57 runs de `docs/research/` em trials `origin=manual`, de forma idempotente. Resultado: `day_trader M15` tem N = 29 e o melhor resultado histórico (+0,97R em 7 trades) dá PSR 0,885 mas DSR 0,426. A pesquisa está esgotada.
- **Produção (Railway):** o ledger escreve em `docs/research/ledger` por omissão, que no container é efémero. Para guardar os trials do Studio entre deploys, define-se `TRIAL_LEDGER_DIR` num volume persistente. Se o ledger não puder ser escrito, o Studio responde 503 (falha fechada).

### D4. Kernel único de replay

O kernel é `GlobalReplayEngine` (fila de eventos) mais `ReplayPipelineDriver` (pipeline de agentes), construídos sempre por `backend/agents/agent_replay.run_agent_replay`. Destino dos outros módulos:

| Módulo | Destino |
|---|---|
| `pipeline_replay.py` (976) | **Removido.** `CostModel` e o estado de carteira foram para `replay_state.py`, e a regra de barra fechada para `backend/core/market_data_gateway.py`. |
| `replay_pipeline.py` | É o driver do kernel, não um motor à parte. Mantém-se. |
| `walk_forward.py` + `replay.py` | Diagnóstico: um agente isolado contra uma estratégia clássica. Não migrados porque o kernel ainda não corre estratégias clássicas. Ficam na lista do guarda que só encolhe e não contam como evidência. |
| `confluence_replay.py` | Não é um motor de eventos. Avalia decisões gravadas (cohort, separação exigida por `quant-replay-evaluation`). Mantém-se. |

Antes de remover o legacy, o teste golden fixou o kernel e a comparação em dados reais catalogou seis diferenças, todas explicadas (`docs/production-readiness/replay-parity.md`). A mais importante, além do fill no fecho do sinal: o legacy usava o `JevStore` de aprendizagem, que o runtime ao vivo não usa. Os números históricos de `docs/research/` vêm de um motor que não se comportava como o live.

**Ablation no kernel** (`backend/agents/ablation_replay.py`): todos os braços correm os mesmos agentes, snapshots, custos e política de risco. A abre o gate do Jev (limiares 0), e B usa o scorer determinístico com os limiares de produção. C–H exigem clientes de modelos externos e, sem eles, ficam `BLOCKED`: não correm, não entram no ledger e nunca aparecem como resultado.

### D5. Fitness gates com ratchet

Os gates são testes pytest, que correm no job de backend do CI e localmente. Não acrescentam dependências:

1. **Camadas** (`backend/tests/test_architecture_layers.py`, AST sobre todos os imports, incluindo os de dentro de funções):
   - os módulos puros (`domain`, `core`, `strategies`, `agents.features`, `smc_features`, `research.statistics`) não importam I/O (`adapters`, `storage`, `api`, `services`, `ctrader_client`), rede nem SDKs de broker;
   - `backend.domain` só importa `domain`, `config` e `core`;
   - os agentes de decisão não importam I/O. Exceções listadas, só podem diminuir: `runtime`, `snapshot`, `global_replay` e `quant_evaluation` (shell);
   - os SDKs de broker só estão em `adapters/` e na fronteira (`ctrader_client`, `fetch_ctrader_history`, bootstrap Twisted em `app` e `prestart`);
   - só a API e o bootstrap importam `backend.api`.

   Hoje há zero violações: a arquitetura já estava limpa, e o gate impede que deixe de estar.
2. **Orçamento de linhas** (`scripts/code_budgets.py` + `code_budgets_baseline.json`): ficheiros novos ≤ 500 linhas, e os existentes acima disso não podem crescer. `--update` só aperta.
3. **Duplicação:** blocos de 8 linhas significativas, guardados por hash. Os conhecidos ficam no baseline, e um bloco novo falha com as localizações.
4. **Relógio de parede:** D1.

Cada falha imprime um *repair hint*: ficheiro, regra violada e ação esperada.

*Alternativa rejeitada:* `import-linter` e detetores externos. Seriam dependências novas para regras que um AST de 100 linhas verifica, e o detetor externo não permite um ratchet por bloco.

*Alternativa rejeitada:* limites absolutos imediatos. Bloqueariam todo o trabalho até um refactor massivo.

### D6. Paridade live/replay: só barras fechadas, decisão no fecho

O cTrader devolve barras com o timestamp da **abertura**, e o pedido de trendbars vai até "agora". A última barra pode por isso estar em formação.

- `build_market_snapshot` e `build_market_snapshot_async` filtram cada frame com `closed_bars(frame, tf, clock.now())` antes de os agentes o verem, que é a mesma função usada pelo `ReplayPipelineDriver`. Um timeframe que só tenha uma barra em formação fica degradado (`errors[tf]`), e nunca é entregue incompleto.
- O preço da barra em formação fica em `frame.attrs["forming_close"]` e serve **apenas** para marcar posições abertas e sincronizar proteções no engine. Nunca é input de sinal.
- O engine passa aos agentes `now = abertura da última barra fechada + duração do trigger`, igual ao `decision_time` do replay, e não a abertura da barra.
- `V2Engine(clock=...)`, `run_multi_agent_cycle(clock=...)` e `build_market_snapshot(clock=...)` recebem o relógio. Em produção é `SystemClock`.
- Convenção de tempo: `Clock.now()` devolve UTC *naive*, a convenção já usada em todo o código (`utcnow_naive`). Mudar para tz-aware partiria comparações em centenas de sítios sem ganho.

**Estratégias clássicas (tarefa 3.8).** O `V2Engine._scan_item` corre cada estratégia uma vez por barra nova, sobre a última linha. Com a barra em formação, essa corrida acontecia segundos depois da abertura, sobre uma vela quase vazia, e a barra que acabou de fechar nunca era avaliada como última. Na breakout, a barra de rotura passava a fazer parte do range anterior, por isso a rotura não disparava ao vivo, só em gaps, apesar de disparar no backtest. A mesma regra `closed_bars` aplica-se agora a este caminho. `mark_price` e a marcação de posições usam o preço mais recente, e `bar_timestamp` e `bar_snapshot` usam a barra fechada que gerou o sinal.

Prova: `test_live_and_replay_show_agents_the_same_bars` compara, para os mesmos dados e o mesmo instante, as barras do snapshot ao vivo com as do driver de replay. `test_replay_with_real_agents_is_deterministic` corre os agentes reais duas vezes e exige output idêntico.

## Relação com changes existentes

| Esta change | Implementa estruturalmente |
|---|---|
| `injected-clock-causal-access` | `market-data-causality` (point-in-time, prefix invariance) |
| `trial-ledger` | `statistical-edge-protocol` (DSR/PBO com `N` do registo), holdout de `quant-replay-evaluation` |
| `single-replay-kernel` | `quant-replay-evaluation` (event queue global), remediação P0 de `engineering-contract` |
| `architecture-fitness-gates` | regra "files < 500 lines" e "validate at boundaries" do `CLAUDE.md` |

## Architecture

```
            ┌──────────── imperative shell ────────────┐
 adapters ─▶│ MarketDataGateway(clock)   BrokerPort    │
 (cTrader,  │        │                       ▲         │
  Alpaca)   │        ▼                       │         │
            │  GlobalReplayEngine / Runtime loop       │◀── Clock (System|Replay|Frozen)
            └────────┬───────────────────────┬─────────┘
                     ▼                       │
            ┌──────── functional core ───────┴─────────┐
            │ features → agents → orchestrator → risk  │  (puro: sem I/O, sem relógio)
            └──────────────────────────────────────────┘
 research: evaluate_candidate ─▶ kernel ─▶ trial_ledger.jsonl ─▶ DSR/PBO por família
```

## Failure handling

- `FutureDataAccessError` aborta o trial, que é registado com `status=invalid_leakage` e nunca com métricas.
- Se o ledger estiver indisponível, `evaluate_candidate` falha fechado e não devolve métricas.
- Se um fitness gate falhar, o CI falha com um repair hint.
- Se `ReplayClock` recuar no tempo, levanta erro imediato, o que indica ordenação de eventos incorreta.

## Risks / Trade-offs

- **A migração do relógio toca 52 ficheiros.** Mitigação: allowlist decrescente, migração por pacote, começando pelo caminho de replay (`agents/`, `engine.py`).
- **Dropar a barra em formação atrasa o sinal até ao fecho da barra.** É o comportamento pretendido, porque o replay já decidia assim. O freshness check (idade ≤ 3× timeframe + 30 s) continua a aceitar a última barra fechada.
- **Falsos positivos de duplicação.** Mitigação: limiar de ≥ 8 linhas e exclusões de testes e fixtures.
- **Paridade de replay difícil de explicar.** Mitigação: fixtures pequenas e determinísticas, com diferenças catalogadas.
- **O ledger histórico aumenta `N` e piora os DSR atuais.** Esse é o efeito pretendido.

## Migration Plan

1. `Clock`, `MarketDataGateway` e paridade live/replay no caminho dos agentes (feito na fase 3).
2. Fitness gates com baselines atuais (contratos de camadas, tamanho, duplicação).
3. Trial ledger e `evaluate_candidate`, com importação do histórico.
4. Paridade golden e remoção dos motores redundantes.
5. Execução do protocolo `02-quant-protocol.md` só através de `evaluate_candidate`.

Rollback: cada fase é um commit independente, e os baselines podem ser repostos sem perda de dados. O ledger é append-only e nunca é revertido.

## Open Questions

- Que detetor de duplicação usar: `pylint duplicate-code` (só Python) ou `jscpd` (Python e TypeScript)?
