# Design

## Context

`live_trading_guard.py` e as rotas de arm já existem. O `add-multi-agent-trading` tem 9.3/9.4 abertas e o roadmap define G0–G6. O que falta é o artefacto de decisão e o processo de release que não possa ser contornado por uma flag ou por um agente.

## Goals / Non-Goals

**Goals:**

- Um dossier verificável por gate.
- Release desarmada por omissão.
- Aprovação humana registada e limitada.
- Suspensão e rollback rápidos.
- Invalidação automática por mudança material.

**Non-Goals:**

- Autorizar capital real nesta change.
- Prometer rentabilidade.
- Executar uma ordem Live para provar que o sistema funciona.
- Substituir os gates G0–G5; esta change é o G6.

## Decisions

### 1. Dossier, não narrativa

`GO_LIVE_REPORT.md` referencia comando, resultado, data, commit e artefacto por gate. Uma afirmação sem artefacto é `NOT_RUN`/`BLOCKED`.

**Porquê:** o brief proíbe conclusões sem evidência.

### 2. Desarmado por omissão

A release instala com `LIVE_ARMED=false`, auto-trade desligado e kill switch ativo. O arm é volátil e exige rearm após restart.

**Porquê:** um restart não pode rearmar capital real.

### 3. Aprovação fora do agente

A aprovação é humana, com identidade, timestamp, janela, instrumentos, cap de capital e política. O agente não se auto-aprova.

**Porquê:** o brief separa engenharia de decisão financeira.

### 4. Sem ordem Live de demonstração

A aceitação usa Demo + shadow + fault injection. Não se envia uma ordem Live para “validar”.

**Porquê:** 22.6 do brief.

### 5. Invalidação por mudança material

Código, conta, modelo, prompt, estratégia, calibração, política de risco ou config material mudam → elegibilidade invalidada e release desarmada.

**Porquê:** evita herdar evidência de outra versão.

### 6. Rollout restrito

Menor tamanho, universo limitado, limites conservadores, revisão após janela definida.

**Porquê:** reduz impacto de erro não detetado.

## Architecture

```mermaid
flowchart TD
  G0[G0 auditoria] --> G1[G1 correção]
  G1 --> G2[G2 inteligência]
  G2 --> G3[G3 quantitativo]
  G3 --> G4[G4 Demo/shadow]
  G4 --> G5[G5 operação]
  G5 --> G6[G6 decisão humana]
  G6 --> REL[Release desarmada]
  REL --> ARM[Arm explícito + janela + cap]
  ARM --> MON[Monitorização e suspensão]
  MON -->|incidente| DISARM[Disarm + rollback]
```

## Failure handling

- Gate em falta → release não é elegível.
- Aprovação expirada → desarmar.
- Incidente P0 → suspender entradas, proteger posições, reconciliar.
- Rollback com posição aberta → gerir/reconciliar; nunca fechar implicitamente.
- Conta/modelo/estratégia mudou → desarmar e invalidar.

## Risks / Trade-offs

| Risco | Mitigação |
|---|---|
| Pressão para ir Live cedo | Dossier e aprovação obrigatórios |
| Falsa confiança em 17 trades | G3 exige amostra e holdout |
| Arm acidental | Default desarmado, arm volátil, RBAC |
| Deriva pós-release | Invalidação por hash e monitorização |
| Perda em produção | Cap de capital, menor tamanho, kill switch |

## Migration Plan

1. Criar o template do dossier.
2. Implementar o registo de aprovação/suspensão.
3. Instalar a release desarmada.
4. Validar que nenhuma ordem Live é enviada.
5. Só depois da aprovação humana, armar com janela e cap.

**Rollback:** desarmar, desativar auto-trade, manter proteção e reconciliar; a release anterior fica disponível.

## Open Questions

- Qual o cap de capital inicial que o operador aprova?
- Qual a janela de revisão pós-arm?
- Quem pode suspender e quem pode rearmar?
