# Proposal

## Why

O replay atual (`replay_pipeline_walk_forward(symbol, …)`) corre um símbolo de cada vez e o script itera símbolos separadamente. Isto não é uma carteira: não modela reservas concorrentes, equity mark-to-market, exposição agregada nem a ordem global de eventos. Também não existe ablation Jev/DeepSeek/Qwen, nem um protocolo de holdout. Consequentemente, os 17 trades reportados não podem sustentar uma alegação de rentabilidade. O brief v2.1 exige um event queue global e uma avaliação quantitativa honesta.

## What Changes

- Substituir o replay por símbolo por um event queue global cronológico (quotes/bar close, signal availability, intent, fill, close, outcome availability).
- Modelar entrada após a informação estar disponível e no próximo quote executável; sem fill no close que gerou o sinal.
- Aplicar custos realistas (spread, comissão, slippage, swaps) sem duplicar spread; tratar gaps e partial fills.
- Reportar unresolved/censored com mark-to-market; não excluir silenciosamente.
- Implementar walk-forward com purge/embargo e holdout final intocado.
- Implementar ablation A–H com os mesmos snapshots, custos e política.
- Separar métricas por símbolo e por carteira.
- Produzir manifesto reproduzível por experiência.
- Bloquear flags de research (`--loss-streak-limit 0`, `--jev-min-probability 0.40`) em Live.

**BREAKING:** nenhuma para o CLI; os flags existentes permanecem compatíveis. O comportamento de replay muda para carteira, o que é intencional.

## Capabilities

### New Capabilities

- `quant-replay-evaluation`: replay global de carteira, custos, walk-forward, ablation e evidência reproduzível.

### Modified Capabilities

Nenhuma.

## Impact

- **Código:** `backend/agents/{pipeline_replay,walk_forward,replay}.py`, `scripts/backtest_multi_agent_pipeline.py`, `scripts/replay_multi_agent_walk_forward.py`.
- **Base de dados:** artefactos de experiência e métricas; sem alterar o ledger operacional.
- **API:** exportação de resultados e manifesto.
- **Configuração:** perfis research vs production.
- **Operação:** permite decidir com números honestos.
- **Documentação:** `docs/production-readiness/02-quant-protocol.md`, `docs/research/`.
