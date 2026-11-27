# Proposal

## Why

O nome “Jev” designa hoje duas coisas distintas: a sigmoid local em `backend/agents/jev.py` e o modelo externo TypeSafe em `backend/agents/jev_llm.py`. O analista DeepSeek existe, é price-free e downgrade-only, mas não tem uma política versionada com abstention/veto advisory explícitos. Também não há modos formais (`DETERMINISTIC`, `JEV_SHADOW`, `ANALYST_SHADOW`, `HYBRID_SHADOW`, …) nem uma truth table testada para falhas. Isto impede comparar componentes e promove ambiguidade sobre quem decide.

## What Changes

- Separar explicitamente `LocalScorer` (score heurístico), `JevDecisionProvider` (System One externo, typed questions) e `ReasoningProvider` (DeepSeek/Qwen).
- Fixar um contrato de perguntas Jev versionado (Choice/Score/Noul), com validação de IDs, domínio, timeout, retry, cache e breaker; nunca `/chat/completions` para Jev.
- Formalizar o analista com schema strict, price-free, `RETAIN/REDUCE/ABSTAIN/REJECT_ADVISORY`, sem upgrade e sem criar/altear preços.
- Introduzir modos explícitos e shadow logging de todos os candidatos.
- Implementar composição monotónica: `risk_multiplier <= 1`, `final_action` não melhora um hard reject, cada fator aplicado uma vez.
- Definir política de falha: sem novas entradas dependentes de IA não aprovada; proteção continua.
- Persistir model ID, prompt, schema, settings, custo e latência por decisão.

**BREAKING:** nenhuma. Os modos atuais `deterministic|hybrid|llm` são mapeados para os novos modos sem regressão.

## Capabilities

### New Capabilities

- `model-intelligence-contracts`: separação de score local, Jev externo e analista, com modos, composição monotónica e política de falha.

### Modified Capabilities

Nenhuma.

## Impact

- **Código:** `backend/agents/{jev,jev_llm,llm_analyst,orchestrator,runtime}.py`, `backend/domain/agent_models.py`, `backend/services/model_service.py`.
- **Base de dados:** registo de avaliações/modelos; sem migração destrutiva.
- **API:** expor modo, modelo, veredicto e custo em `/api/agents/*`.
- **Configuração:** `AGENT_JEV_MODE`, `AGENT_ANALYST_*`, budgets e breakers.
- **Operação:** permite shadow e ablation sem ativar IA em produção.
- **Documentação:** `docs/MULTI_AGENT_PLAN.md`, `docs/CONFLUENCE_DECISION_REPLAY.md`.
