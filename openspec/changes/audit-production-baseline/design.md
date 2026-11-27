# Design

## Context

O brief v2.1 substitui versões anteriores e exige: leitura do repositório, classificação de requisitos, baseline sem credenciais Live, e artefactos OpenSpec antes da implementação. O repositório tem 109 ficheiros de teste, um runtime FastAPI, agentes multi-timeframe, Jev determinístico e externo, analista DeepSeek, Risk Gate, execução cTrader, lifecycle e replay por símbolo.

O histórico canónico está em `docs/TRADEAGENT_ROADMAP.md` (~368 KB). Este change não o duplica; cria um dossier de produção que o referencia.

## Goals / Non-Goals

**Goals:**

- Produzir um mapa honesto de `VERIFIED`/`PARTIAL`/`MISSING`/`CONFLICTING`/`BLOCKED_EXTERNAL`.
- Fixar a decomposição de changes e as dependências.
- Fixar o protocolo quantitativo antes de observar resultados.
- Registar a baseline com `NOT_RUN` explícito onde não houve execução.

**Non-Goals:**

- Corrigir código, alterar defaults ou executar ordens.
- Declarar rentabilidade ou prontidão para Live.
- Substituir `docs/TRADEAGENT_ROADMAP.md` como fonte de histórico.

## Decisions

### 1. Dossier separado do roadmap histórico

Criar `docs/production-readiness/` e referenciar o roadmap em vez de o reescrever.

**Porquê:** evita uma segunda fonte concorrente e preserva o histórico de PRs/CI.

**Alternativas:** acrescentar tudo ao roadmap — rejeitado por tamanho e risco de conflito.

### 2. Classificação por evidência, não por existência de módulo

Um ficheiro existir não prova que o requisito está satisfeito. Cada linha da matriz tem ficheiro/símbolo, teste (se existir) e estado de execução.

**Porquê:** o brief proíbe confundir módulo com teste passado.

### 3. Decomposição em 12 changes

Seguir a tabela do brief, adaptando IDs. Uma change monolítica não permite apply/archive incremental nem evidência por gate.

**Porquê:** dependências claras e rollback por área.

**Alternativas:** uma change única — rejeitada por não ser aplicável em sequência e por esconder blockers.

### 4. Protocolo quantitativo pré-registado

Fixar label, split, custos, métricas e thresholds antes do holdout.

**Porquê:** evita p-hacking e permite declarar falha honestamente.

### 5. Baseline com `NOT_RUN`

Se um comando não foi executado, o estado é `NOT_RUN`, nunca `PASS`.

**Porquê:** o brief exige distinguir ausência de execução de falha.

## Architecture

```mermaid
flowchart LR
  B[Brief v2.1] --> A[00-audit.md]
  A --> R[01-roadmap.md]
  A --> Q[02-quant-protocol.md]
  R --> C1[harden-market-data-and-time]
  R --> C2[formalize-strategy-registry]
  C1 --> C3[harden-risk-and-portfolio]
  C2 --> C3
  C3 --> C4[harden-ctrader-execution]
  C1 --> C5[implement-model-intelligence-contracts]
  C5 --> C6[persist-outcomes-and-calibration]
  C3 --> C7[unify-replay-and-quant-evaluation]
  C6 --> C7
  C7 --> C8[validate-demo-shadow-and-production]
  C8 --> C9[go-live-eligibility-and-release]
```

## Failure handling

- Se um comando de baseline falhar, registar `FAIL` com output e não mascarar.
- Se uma dependência externa não estiver disponível, registar `BLOCKED_EXTERNAL` com o que falta.
- Se um requisito não for aplicável, registar `NOT_APPLICABLE` com justificação.

## Risks / Trade-offs

| Risco | Mitigação |
|---|---|
| Auditoria desatualizada | Reexecutar baseline no SHA de cada change |
| Otimismo documental | Etiquetas de evidência obrigatórias; `NOT_RUN` explícito |
| Duplicar o roadmap | Referenciar, não copiar |
| Protocolo G3 demasiado rígido | Pré-registar; alterações exigem nova versão justificada |

## Migration Plan

1. Criar os três documentos.
2. Executar baseline e preencher `tests-evidence.md`.
3. Validar OpenSpec com `--strict`.
4. Apresentar ao operador; não aplicar outras changes sem revisão.

**Rollback:** apagar `docs/production-readiness/` e a change; nenhum runtime afetado.

## Open Questions

- Qual o período histórico mínimo que o operador aceita para G3?
- Qual a tolerância de drawdown inicial (15% research / 10% paper é proposta, não aprovada)?
- O operador autoriza smoke pago de Jev/DeepSeek para G2?
