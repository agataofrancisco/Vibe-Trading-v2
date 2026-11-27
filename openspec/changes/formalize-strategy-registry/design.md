# Design

## Context

`backend/strategies/registry.py` é o runtime confiável para estratégias built-in. `backend/services/strategy_lifecycle.py` implementa `draft → backtested → validated → paper → eligible` com evidência e gates. Os agentes MULTI (`scalper`, `day_trader`, `swing`) são detectores determinísticos, mas não têm o mesmo contrato de versão. `backend/strategies_generated/` não existe neste repositório; a ausência é registada, não corrigida por invenção.

## Goals / Non-Goals

**Goals:**

- Um contrato único para estratégias built-in e detectores MULTI.
- Um manifesto composto que torna a versão reproduzível.
- Invalidar evidência quando o hash muda.

**Non-Goals:**

- Reescrever o lifecycle existente.
- Importar código gerado para o runtime confiável.
- Alterar o comportamento das estratégias single-strategy.

## Decisions

### 1. `StrategyDefinition` como contrato

Campos obrigatórios: `strategy_id`, `version`, `markets`, `timeframes`, `sessions`, `parameters`, `warmup`, `required_conditions`, `trigger`, `invalidation`, `entry_construction`, `stop_construction`, `target_construction`, `expiry`, `cost_model`, `conflict_policy`, `reason_codes`, `tests`.

**Porquê:** o brief exige que cada strategy tenha estes elementos e que não entre no runtime sem versão.

### 2. Manifesto composto, não apenas código

O manifesto inclui hashes de estratégia/detector, parâmetros, agent identity, universo, política de execução/risco, model IDs/revisões, prompts, calibração, dados e metodologia.

**Porquê:** uma mudança de prompt ou calibração pode alterar o comportamento sem mudar o código.

### 3. Hash invalida evidência

Se o SHA-256 mudar, a versão nasce `draft`, não herda evidência e não executa como a anterior.

**Porquê:** cenário normativo do brief 22.3.

### 4. Preservar o lifecycle

Não criar uma segunda máquina de estados. `LIVE_ELIGIBLE`, `HUMAN_APPROVED`, `LIVE_ARMED` e `SUSPENDED` são flags/gates separados.

**Porquê:** o brief proíbe substituir a máquina existente.

### 5. Detetores causais

Cada detector declara warmup e disponibilidade; um detector que usa barras futuras é rejeitado pelo registry.

**Porquê:** sem causalidade, a versão não é elegível.

## Architecture

```mermaid
flowchart TD
  DEF[StrategyDefinition] --> REG[Registry]
  MAN[Composite manifest] --> REG
  REG --> LIFE[Lifecycle draft→...→eligible]
  LIFE --> RUN[Runtime trusted]
  GEN[Generated code] -.->|never auto-import| SANDBOX[Sandbox]
  SANDBOX -.->|review+promotion| REG
```

## Failure handling

- Definição inválida → registry recusa carregar; runtime não arranca essa estratégia.
- Hash em falta → versão `draft`; sem execução Live.
- Código gerado sem sandbox → bloqueado.

## Risks / Trade-offs

| Risco | Mitigação |
|---|---|
| Burocracia excessiva | Validação automática no registry e CI |
| Migração de built-ins | Adaptador compatível com defaults atuais |
| Manifesto desatualizado | Gerar por script e validar em CI |
| Confusão com lifecycle | Documentar flags de release separadas |

## Migration Plan

1. Adicionar `StrategyDefinition` e validação.
2. Adaptar built-ins e agentes MULTI.
3. Gerar manifesto composto.
4. Ativar recusa de estratégias sem versão.
5. Reexecutar testes de regressão single-strategy.

**Rollback:** manter o registry antigo atrás de flag; nenhuma evidência é apagada.

## Open Questions

- O manifesto deve ser um ficheiro versionado ou uma tabela?
- Quem aprova a versão composta: operador, CI ou ambos?
