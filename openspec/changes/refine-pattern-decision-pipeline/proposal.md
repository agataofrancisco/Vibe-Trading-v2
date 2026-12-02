# Proposal

## Why

O teste isolado de padrões (2026-11-30, `docs/research/forex_pattern_model_backtest_20261130.md`) mostrou que o triângulo confirmado é o único candidato promissor (+4,91R em 5 trades), mas também revelou defeitos de desenho no caminho de decisão, independentes do padrão:

1. A qualidade do `day_trader` é dominada por PO3/BOS/FVG (55 de 100 pontos). Um triângulo perfeito sem essa confluência fica em ~35–45 pontos, abaixo do gate do agente (50) e do prefiltro dos modelos (55). O Jev determinístico usa essa mesma qualidade com peso 1,5 e entra com 70% no modo hybrid, por isso parte dos “rejeitados pelo Jev” eram rejeitados pela pontuação genérica, não pelo modelo.
2. Existem dois gates de qualidade incoerentes (agente vs Jev/DeepSeek). Uma proposta válida podia nunca chegar aos modelos, sem registo explícito.
3. Qualquer `reject` do Jev é veto absoluto, mesmo com probabilidade de rejeição baixa.
4. A composição com o DeepSeek é só de downgrade; divergências fortes não são classificadas para revisão.
5. Não existe trace por proposta (sinais do Jev, opinião do DeepSeek, etapa em que morreu), nem resultado contrafactual das propostas rejeitadas.
6. O martelo é apenas o formato da vela, sem localização estrutural (sweep de liquidez, confirmação acima do máximo, espaço até à resistência).

Sem corrigir isto, a comparação “código vs código+Jev vs código+Jev+DeepSeek” mede os defeitos do scoring e não o valor dos modelos.

## What Changes

- **Scoring por setup**: triângulo e martelo recebem pontuação própria (compressão, toques, força do breakout, ajuste estrutural, custo vs stop, espaço até ao alvo; sweep/suporte/confirmação no martelo). PO3/BOS/FVG passam a bónus limitado, nunca requisito.
- **Gate único**: quando o setup tem gate próprio, esse gate é a única regra de qualidade; agente, orquestrador e prefiltros Jev/DeepSeek respeitam-no. Omissões de modelo passam a registar a razão.
- **Martelo estrutural**: `detect_confirmed_hammer` exige sweep de um mínimo anterior com reclaim e fecho da vela seguinte acima do máximo do martelo; suporte e espaço até à resistência são pontuados.
- **Veto do Jev com política**: `jev_veto_policy = "absolute"` (por omissão, comportamento actual) ou `"confidence_gated"` (reject_p ≥ 0,70 rejeita; 0,50–0,70 abstém; < 0,50 o veto não é permitido e a proposta segue reduzida).
- **Divergência Jev/DeepSeek**: reject do Jev com aprovação forte do DeepSeek (confiança ≥ 0,70) é classificado `manual_review` — não executa, mas não é contado como setup inválido.
- **Decision trace** por proposta no replay: setup, componentes da qualidade, gate, sinais do Jev, recomendação Jev antes do DeepSeek, opinião do DeepSeek, etapa final e razões.
- **Contrafactual e braços A/B/C**: cada proposta traçada é simulada (entrada na barra seguinte, stop vence em empate, custos iguais) e o relatório compara, sobre as mesmas propostas, código determinístico, código+Jev e código+Jev+DeepSeek.

Fora do âmbito: ordens Demo/Live, alteração do caminho legado do `day_trader` sem `setup_filter`, relaxar o triple top, optimizar limiares sobre os folds já vistos, e mudar o limite de posições concorrentes (apenas medido).

## Capabilities

### New Capabilities

- `pattern-decision-pipeline`: scoring por setup, gate único, veto com política, trace por proposta e comparação contrafactual de braços.

### Modified Capabilities

Nenhuma capability arquivada é modificada; o comportamento por omissão (`absolute`, `setup_filter=None`) é preservado.

## Impact

`backend/agents/{day_trader,base,orchestrator,jev,jev_llm,llm_analyst,replay_pipeline,runtime}.py`, novos módulos `pattern_setups.py`, `setup_scoring.py`, `decision_trace.py`, `backend/research/kernel_walk_forward.py`, `backend/domain/models.py` (`jev_veto_policy`), script de backtest e testes.
