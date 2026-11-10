# Design

## Context

Ver `proposal.md` para a motivação. O estado atual relevante:

- O runtime em `backend/services/engine.py` itera sobre linhas da watchlist e executa **uma** estratégia por `symbol:timeframe`.
- A ligação cTrader, autenticação, símbolos, barras, ordens e proteções já existem em `backend/ctrader_client.py` e `backend/adapters/ctrader.py`.
- `backend/services/market_data.py` já tem cache, validação e frescura de barras.
- `backend/services/risk_engine.py` já valida risco por ordem, perda diária, trades/dia, posições e cooldown.
- `backend/services/execution_engine.py` já implementa paper, handoff cTrader, idempotência, proteção e reconciliação.
- A persistência é SQLite direta em `backend/storage/db.py` e `repositories.py`.
- `backend/smc_features.py` já tem primitivas ICT, mas sem contrato tipado nem testes sistemáticos.
- O adapter só aceita M1–D1; W1 não está disponível.

Restrições:

- O modo multi-agente não pode alterar o comportamento das linhas de estratégia única.
- O Jev não pode gerar preços nem contornar o Risk Gate.
- A execução Live continua dependente do arm explícito existente.
- O sistema tem de continuar a funcionar com o broker indisponível, usando `no_trade`.

## Goals / Non-Goals

**Goals:**

- Adicionar um modo multi-agente opt-in, com uma posição líquida por símbolo.
- Manter os agentes determinísticos e testáveis offline.
- Permitir que o Jev use o Decisions API do OpenRouter sem tornar a execução dependente dele.
- Aplicar risco global e por agente antes de qualquer ordem.
- Registar toda a cadeia proposta → decisão → execução → resultado.

**Non-Goals:**

- Microserviços, filas ou agentes como processos independentes.
- Jev a gerar código, preços ou ordens.
- Trailing stops, partial closes, pyramiding ou limit orders na v1.
- Multi-agente para Alpaca na v1.
- Substituir o `risk_engine` ou o `execution_engine` existentes.

## Decisions

### 1. Modo opt-in na watchlist, não um serviço separado

Uma linha da watchlist com `strategy = "multi_agent"` ativa o pipeline. O engine faz um branch antes de `get_strategy()`.

**Porquê:** reutiliza o loop, a configuração, o audit e o ciclo de vida existentes; mantém o modo desligado por omissão.

**Alternativas consideradas:**

- Serviço separado: duplicaria autenticação, estado e audit; rejeitado.
- Uma linha por agente: exigiria coordenação entre linhas e arriscava ordens concorrentes; rejeitado.

### 2. Agentes como geradores puros de propostas

Cada agente é uma função determinística `analyze(snapshot) -> list[TradeProposal]`. Não acede ao broker, não escreve na base de dados e não executa.

**Porquê:** testabilidade, replay, ausência de efeitos colaterais e separação clara entre análise e execução.

**Alternativas consideradas:**

- Agentes com acesso direto ao broker: difícil de testar e de auditar; rejeitado.
- Agentes generativos: latência, custo e não determinismo nos preços; rejeitado para a v1.

### 3. Chave de posição `MULTI`

A execução multi-agente usa `WatchlistItem(timeframe="MULTI")` como chave de posição. A `StrategyAnalysis` mantém o timeframe real do agente.

**Porquê:** garante uma posição líquida por símbolo sem refatorar o modelo de posições nem o `execution_engine`. A frescura e a auditoria continuam a usar o timeframe real.

**Alternativas consideradas:**

- Refatorar `PaperPosition` para uma chave simbólica: mais invasivo e com risco de regressão; adiado.
- Posições por agente/timeframe: permitiria exposição oposta no mesmo símbolo; rejeitado.

### 4. Jev determinístico com Jev Decisions API opcional

O veredicto base é sempre calculado por um scorer determinístico. O OpenRouter é uma camada adicional que chama o **Jev Decisions API** (`POST /api/alpha/decisions`) com `state` e `questions` tipadas (Choice, Score, Noul), não `/chat/completions`. Jev devolve respostas tipadas com probabilidades/confiança; o código compõe o `JevVerdict` e mantém a decisão final.

**Porquê:** a execução não pode depender de disponibilidade, latência ou custo de um modelo externo. Jev faz julgamentos; o código decide. O estado enviado não contém preços, e o parser ignora chaves desconhecidas.

**Alternativas consideradas:**

- LLM-first com JSON gerado: rejeitado por não determinismo, alucinação e parsing frágil.
- `typesafe/jev-router`: rejeitado; é um router que escolhe um modelo de chat, não o modelo de decisão Jev.
- Ollama local: já existe no repo, mas o utilizador escolheu OpenRouter; o adapter pode ser reutilizado para outros providers no futuro.

### 4.1 Analista qualitativo (DeepSeek) como companheiro do Jev

Além do Jev, existe um **analista qualitativo** opcional (`deepseek/deepseek-v4.1-flash-1017` via `POST /v1/chat/completions`). O analista devolve apenas JSON estruturado (`AnalystVerdict`: summary, regime, conflict, risk_flags com severidade, confidence, recomendação advisory, missing_information) com um strict JSON schema. Cada modelo tem uma função: **Jev quantifica** (probabilidades calibradas), **DeepSeek contextualiza** (síntese e flags de risco); o código compõe `deterministic + Jev + analyst` no modo `hybrid`.

**Segurança:** o analista nunca gera nem altera preços (o estado e o parser removem/ignoram chaves de preço e segredos), nunca faz upgrade e nunca veta diretamente: `compose_with_analyst` faz `min(hybrid, analyst)`, um `reject` advisory rebaixa `approve`→`reduce`, e qualquer flag `high` limita a `reduce`. O Risk Gate continua a ser o único veto. `AGENT_ANALYST_ENABLED=0` por omissão; falha do analista preserva o veredicto híbrido (`analyst_fallback:`).

**Porquê:** o utilizador pediu explicitamente que dois modelos distintos trabalhem juntos nas decisões, mantendo o código como decisor final e sem deixar nenhum modelo gerar preços.

**Alternativas consideradas:**

- Usar apenas o Jev para texto livre: Jev não devolve prosa; um modelo de chat separado é necessário para síntese qualitativa.
- Deixar o analyst alterar probabilidades: rejeitado por não calibração; o analista só afeta recomendação/tamanho por downgrade.

### 5. Orchestrator in-process

O Orchestrator é uma função pura que recebe propostas, veredictos, posição aberta e performance, e devolve uma decisão.

**Porquê:** o volume é baixo (um símbolo, poucos candidatos por ciclo); não justifica filas nem coordenação distribuída.

**Alternativas consideradas:**

- Fila/mensageria: complexidade operacional sem benefício na v1; rejeitado.
- Orquestração no frontend: não auditável e insegura; rejeitado.

### 6. Risk Gate como pré-gate, mantendo o `evaluate_risk` existente

O novo `risk_gate.py` avalia limites globais e por agente antes da execução. O `evaluate_risk()` existente continua a ser a última verificação por ordem.

**Porquê:** evita reescrever regras já testadas e adiciona as regras de portfólio que faltam.

**Alternativas consideradas:**

- Substituir o `risk_engine`: risco de regressão em paper/cTrader; rejeitado.
- Só regras no Orchestrator: misturaria seleção com risco e dificultaria testes; rejeitado.

### 7. W1 com fallback de agregação

Adicionar W1 ao whitelist do adapter e ao lookback do cliente. Se o broker rejeitar W1, agregar a partir de D1 e registar `w1_source="aggregated_d1"`.

**Porquê:** o Swing precisa de contexto semanal, mas nem todos os brokers expõem W1 diretamente.

**Alternativas consideradas:**

- Usar apenas D1: perde contexto semanal; rejeitado.
- Bloquear o Swing sem W1: reduz a cobertura; rejeitado.

### 8. Persistência SQLite com tabelas dedicadas

Adicionar `agent_proposals`, `agent_decisions`, `agent_performance_daily` e `account_equity_snapshots`, com índices por símbolo, agente e data.

**Porquê:** mantém a consistência com o resto do projeto e permite auditoria e métricas sem introduzir um ORM.

**Alternativas consideradas:**

- Reutilizar `analyses` e `trade_audit`: insuficiente para propostas rejeitadas e métricas por agente; rejeitado.
- Base externa: complexidade operacional desnecessária; rejeitado.

### 9. Integração async com `asyncio.to_thread`

O `get_bars` é síncrono. O branch multi-agente corre as leituras num executor limitado e aplica timeout por símbolo.

**Porquê:** evita bloquear o event loop com round-trips ao cTrader e permite degradar por timeframe.

**Alternativas consideradas:**

- Chamar `get_bars` diretamente: já acontece no engine atual, mas o multi-timeframe multiplica o bloqueio; rejeitado para o novo caminho.

### 10. Conversão para o contrato existente

A proposta selecionada é convertida em `StrategyAnalysis` e num `WatchlistItem` derivado com `timeframe="MULTI"`. O `analysis.context` transporta `proposal_id`, agente, Jev, decisão e risco.

**Porquê:** reutiliza o `execute_paper_signal()` sem alterar a assinatura pública nem duplicar a lógica de execução.

## Architecture

```mermaid
graph TD
  ENG[engine._scan_item] -->|strategy == multi_agent| RT[agents/runtime.run_multi_agent_symbol]
  RT --> SNAP[Multi-timeframe snapshot]
  SNAP --> SC[Scalper]
  SNAP --> DT[Day Trader]
  SNAP --> SW[Swing]
  SC --> JEV[Jev deterministic + optional Jev Decisions API]
  DT --> JEV
  SW --> JEV
  JEV --> ORCH[Orchestrator]
  ORCH --> RG[Risk Gate Global]
  RG -->|approved| CONV[Convert to StrategyAnalysis + MULTI item]
  CONV --> EX[execute_paper_signal]
  EX --> BROKER[cTrader / paper]
  RG -->|rejected| AUD[agent_proposals / agent_decisions]
  EX --> MON[agent_performance_daily]
```

## Module responsibilities

| Module | Responsibility |
|---|---|
| `backend/domain/agent_models.py` | Contratos Pydantic |
| `backend/agents/features.py` | Features determinísticas e ICT |
| `backend/agents/scalper.py` | Propostas M1–M15 |
| `backend/agents/day_trader.py` | Propostas M15–H4 |
| `backend/agents/swing.py` | Propostas H4–W1 |
| `backend/agents/jev.py` | Scorer determinístico e composição híbrida |
| `backend/agents/jev_llm.py` | Cliente Jev Decisions API, respostas tipadas, cache, circuit breaker |
| `backend/agents/orchestrator.py` | Filtragem, prioridade e conflitos |
| `backend/agents/risk_gate.py` | Limites globais e por agente |
| `backend/agents/runtime.py` | Orquestração do ciclo e conversão para execução |
| `backend/agents/monitoring.py` | Métricas, degradação e feedback |

## Data flow

1. `engine._scan_item` deteta `strategy == "multi_agent"`.
2. `runtime.run_multi_agent_symbol()` obtém o snapshot multi-timeframe com cache.
3. Cada agente ativo produz propostas.
4. `jev.score()` produz um veredicto por proposta.
5. `orchestrator.select()` escolhe no máximo uma proposta por símbolo.
6. `risk_gate.evaluate()` aprova, reduz ou rejeita.
7. Se aprovada, `runtime.to_analysis()` converte e chama `execute_paper_signal()`.
8. `monitoring.record_*()` persiste propostas, decisões, risco e resultados.

## Failure handling

- **Broker indisponível:** snapshot incompleto → agentes afetados devolvem `no_trade`; nenhuma ordem é criada.
- **W1 indisponível:** agregação D1; se também falhar, Swing não emite proposta.
- **Jev/OpenRouter indisponível:** veredicto determinístico com `source="fallback"`.
- **SQLite ocupado antes da execução:** bloquear a execução e registar incidente; nunca executar sem decisão durável.
- **SQLite ocupado depois da submissão:** aplicar o comportamento existente de reconciliação e não ressubmeter automaticamente.
- **Dados stale/malformados:** gates existentes; `no_trade`.
- **Kill switch:** bloquear entradas, permitir exits e gestão de proteções.

## Risks / Trade-offs

| Risco | Mitigação |
|---|---|
| Regras dos agentes sobreajustadas | Walk-forward, out-of-sample, mínimo de amostras e replay |
| Latência do Jev | Timeout 8 s, cache, circuit breaker e fallback determinístico |
| Custo do Jev | Limite de chamadas/min, modelo `typesafe/jev-1.14` e modo advisory |
| Duplicação de ordens | `proposal_id` determinístico, UNIQUE na DB e `clientMsgId` existente |
| Exposição correlacionada subestimada | Grupos estáticos na v1, correlação móvel na v2 |
| Complexidade do modo multi-agente | Branch isolado, modo desligado por omissão e testes de regressão |
| W1 não suportado | Fallback D1 e registo da origem |
| Regressão no runtime atual | Testes existentes + testes de integração do novo branch |

## Migration Plan

1. Adicionar contratos, features e testes sem alterar o runtime.
2. Adicionar W1 e snapshot multi-timeframe.
3. Adicionar agentes e Jev determinístico; validar em replay.
4. Adicionar o Jev Decisions API do OpenRouter como camada opcional.
5. Adicionar Orchestrator e Risk Gate.
6. Adicionar tabelas, repositórios e endpoints.
7. Integrar o branch no engine com `multi_agent_enabled=false` por omissão.
8. Validar em paper e depois em demo cTrader.
9. Atualizar documentação e roadmap.

**Rollback:** desativar `multi_agent_enabled` e remover a linha `strategy="multi_agent"` da watchlist. As tabelas novas podem ficar sem uso; não afetam o runtime existente.

## Defaults and deferred items

Estes valores ficam configuráveis e não alteram a arquitetura:

- **Símbolos iniciais:** XAUUSD, EURUSD, GBPUSD, US30 e NAS100.
- **Sessões:** Scalper e Day Trader em Londres/Nova Iorque; Swing em qualquer sessão.
- **Modelo Jev por omissão:** `typesafe/jev-1.14`, configurável por ambiente. `~typesafe/jev-latest` é opt-in para drift; `typesafe/jev-router` não é o modelo de decisão.
- **Lockout de notícias:** fora do âmbito da v1; candidato a v2.
- **UI:** endpoints primeiro; painel na fase 8, sem bloquear a validação em demo.
