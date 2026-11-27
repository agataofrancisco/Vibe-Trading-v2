# Proposal

## Why

As tasks 9.3 (paper com `multi_agent_enabled=true` e `ctrader_autotrade=false`) e 9.4 (Demo com auto-trade) continuam abertas. O replay read-only e os 17 trades não substituem validação forward. Sem shadow em dados não vistos, Demo autorizada, fault injection e um relatório de testes com PASS/FAIL/NOT_RUN, o sistema não pode passar de `CODE_COMPLETE` para `OPERATIONALLY_READY`.

## What Changes

- Executar shadow em dados não vistos, sem ordens, com métricas e discordância registadas.
- Executar paper local com `multi_agent_enabled=true` e `ctrader_autotrade=false`, verificando uma posição por símbolo, SL/TP, journal, rejeições e isolamento.
- Executar Demo cTrader apenas com autorização explícita do operador, observando uma posição naturalmente qualificada (sem fabricar exposição), sincronização, proteção, partial/reject e kill switch.
- Executar fault injection em rede, clock, DB, provider, broker, shutdown, event ordering e concorrência.
- Produzir `docs/production-readiness/tests-evidence.md` com PASS/FAIL/NOT_RUN, comandos, commit, ambiente e artefactos.
- Testar restart e outage com posição protegida; testar rollback com posição aberta (HTTP 409 / guard equivalente).

**BREAKING:** nenhuma. Live continua bloqueado; a validação é Demo/shadow.

## Capabilities

### New Capabilities

- `demo-shadow-validation`: validação forward em shadow/paper/Demo, fault injection e evidência de testes.

### Modified Capabilities

Nenhuma.

## Impact

- **Código:** testes E2E e harness de fault injection; correções mínimas encontradas.
- **Base de dados:** evidência de validação; sem migração destrutiva.
- **API:** nenhum endpoint novo obrigatório.
- **Configuração:** perfis shadow/paper/Demo.
- **Operação:** evidência para G4.
- **Documentação:** `tests-evidence.md`, runbooks.
