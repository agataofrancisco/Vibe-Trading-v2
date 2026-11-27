# Design

## Context

`strategy_sandbox.py` valida AST, aceita apenas `signals(df, ...)`, permite pandas/numpy, rejeita filesystem/network/process/dynamic code e executa um child process com OHLCV e parâmetros explícitos. `strategy_lifecycle.py` implementa os estados e gates. `strategy_policy.py` e `strategy_performance.py` completam a governação.

O que falta é isolamento de SO e uma promoção que não possa ser contornada por auto-save.

## Goals / Non-Goals

**Goals:**

- Isolamento real ou bloqueio explícito.
- Lifecycle preservado e promoção auditável.
- HOLD vs FLAT correto.

**Non-Goals:**

- Tornar código gerado parte do core multi-agent Live.
- Executar código gerado no processo do broker.
- Criar um segundo lifecycle.

## Decisions

### 1. Untrusted by default

Código gerado não é importado no runtime confiável. A única via é revisão + promoção para o registry.

**Porquê:** o brief proíbe import automático.

### 2. Sandbox de SO ou bloqueio

Container sem rede, non-root, FS read-only, temp efémero, limites de CPU/memória/PID/tempo, env filtrado. Se indisponível, bloquear execução arbitrária; não fazer fallback in-process.

**Porquê:** AST + subprocesso não é sandbox.

### 3. Lifecycle existente

Preservar `draft → backtested → validated → paper → eligible` e `retired`. Flags de release (`LIVE_ELIGIBLE`, `HUMAN_APPROVED`, `LIVE_ARMED`, `SUSPENDED`) são separadas.

**Porquê:** 22.3.

### 4. Promoção como registo

Cada promoção regista operador, motivo, SHA-256, janela, métricas e política. É elegibilidade, não import.

**Porquê:** auditabilidade.

### 5. HOLD vs FLAT

`HOLD` não fecha; `FLAT` exige intenção explícita e pathway determinístico de saída.

**Porquê:** 22.7 / TA-08.

## Architecture

```mermaid
flowchart LR
  GEN[Generated code] --> AST[AST validation]
  AST --> SBX[OS sandbox]
  SBX --> RES[Backtest result]
  RES --> LIFE[Lifecycle]
  LIFE --> PROMO[Promotion record]
  PROMO --> REG[Trusted registry]
  GEN -.->|never direct| BROKER[Broker runtime]
```

## Failure handling

- Sandbox indisponível → recusar execução; permitir revisão estática.
- Limite excedido → matar processo e registar.
- Escape detetado → bloquear e incidente.
- Hash mudou → nova versão `draft`.

## Risks / Trade-offs

| Risco | Mitigação |
|---|---|
| Sandbox indisponível no host | Bloquear, não degradar |
| Custo de container | Executar apenas em research |
| Falsa sensação de segurança | Testes de escape e resource exhaustion |
| Promoção manual | Registos e CI |

## Migration Plan

1. Manter o sandbox atual.
2. Adicionar isolamento de SO.
3. Ativar bloqueio se indisponível.
4. Testar escapes.
5. Integrar promoção no lifecycle.

**Rollback:** desativar execução de código gerado; research estático continua.

## Open Questions

- O host suporta containers com as restrições exigidas?
- Quem aprova a promoção: operador, CI ou ambos?
