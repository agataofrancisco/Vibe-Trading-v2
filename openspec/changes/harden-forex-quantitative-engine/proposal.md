# Proposal

## Why

A auditoria estática do Forex/cTrader no commit 4b427966d9329f978e1aa86c524410e208c14762 encontrou riscos materiais de validade quantitativa, causalidade, sizing, lifecycle e paridade entre replay e runtime. O dossier de remediação de 26–28/11 regista G0 FAIL e G1–G6 BLOCKED, resultados de investigação inconclusivos e reentradas repetidas. A prioridade é provar o comportamento do motor existente, não aumentar a frequência de trading ou criar novos módulos.

## What Changes

- Reproduzir e resolver os achados VT-FX-001–010 de audit.md, incluindo ablation nominal, janelas multi-timeframe por índice e comparação R versus percentagem.
- Unificar contratos determinísticos de decisão, replay, sizing e custos cTrader; adoptar mark-to-market contínuo, identidade de setup e playbooks causais.
- Separar score heurístico de probabilidade calibrada; manter IA em shadow até demonstrar valor incremental.
- Integrar evidência executável e verificações na CI existente, sem enfraquecer G0–G6 nem Q1–Q12.
- Preservar baseline e resultados negativos; preparar validação Demo autorizada, sem executar ordens reais.
- Reconciliar tarefas com as changes existentes, usando esta change como pacote de remediação transversal, não como um segundo sistema de gates.

Fora do âmbito: Crypto, GMGN, Solana, Airflow, novos mercados, microserviços, reescrita integral, promoção de estratégias ou activação Live. Nenhuma credencial ou API paga é necessária para os testes locais.

## Capabilities

### New Capabilities

- `forex-quantitative-hardening`: critérios transversais verificáveis para correcção causal, fidelidade de execução, lifecycle de oportunidades, avaliação estatística e evidência operacional.

### Modified Capabilities

Nenhuma capability arquivada é modificada directamente. As changes abertas relacionadas serão reconciliadas antes de aplicar ou arquivar; ver design.md.

## Impact

Backend Python, adaptadores cTrader, scripts de replay e evidência, testes, CI e documentação. Alterações de API ou persistência apenas se justificadas, com migração reversível e compatibilidade. Sem alteração de código nesta proposta. A validação OpenSpec CLI e a reprodução dos achados são pendentes até execução local.
