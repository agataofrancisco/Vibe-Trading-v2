# Spec Delta

## Purpose

Permitir aprender com amostras e ferramentas oficiais da Spotware sem confundir demonstrações de API com evidência de estratégia ou execução autorizada.

## ADDED Requirements

### Requirement: Traceable sample comparison

Cada exercício SHALL indicar repositório, commit, exemplo, conceito, implementação correspondente no Vibe-Trading, diferença de comportamento e teste de paridade. Uma estratégia de amostra SHALL NOT ser promovida por lucro de backtest isolado.

#### Scenario: Breakout sample

- **GIVEN** o cBot Breakout Python da Spotware
- **WHEN** é comparado com `BreakoutStrategy`
- **THEN** são documentados trigger, momento de decisão, sizing, proteção, custos e regra de posição
- **AND** qualquer divergência intencional é registrada

### Requirement: Guarded CLI and MCP experimentation

CLI/MCP SHALL ser usados primeiro para inspeção e backtest em Demo. Se futuramente ligados ao produto, chamadas que alteram ordens SHALL respeitar a mesma autorização, identidade de conta, ledger, reconciliação e kill switch do adapter existente.

#### Scenario: Natural-language trade proposal

- **GIVEN** uma proposta de trade gerada por IA
- **WHEN** o operador a submete pelo fluxo conversacional
- **THEN** ela atravessa os gates financeiros e de execução existentes
- **AND** o canal CLI/MCP não envia ordem por um caminho paralelo sem trilha de auditoria
