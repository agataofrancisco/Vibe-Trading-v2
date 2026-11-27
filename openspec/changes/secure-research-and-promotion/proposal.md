# Proposal

## Why

O Strategy Studio gera código não confiável. O sandbox atual valida AST e corre um subprocesso, mas AST + subprocesso não é isolamento de SO. O brief v2.1 exige container sem rede, utilizador non-root, FS read-only, limites de CPU/memória/PID/tempo e ausência de credenciais. Também exige preservar o lifecycle existente e impedir importação automática de código gerado no runtime confiável.

## What Changes

- Tratar todo o código gerado como untrusted; nunca importar no processo com segredos/broker.
- Implementar sandbox de SO (container sem rede, non-root, FS read-only com temp efémero, limites de recursos) ou bloquear execução arbitrária se o isolamento não estiver disponível.
- Preservar `draft → backtested → validated → paper → eligible` e `retired`; não criar uma segunda máquina de estados.
- Registar cada promoção com operador, motivo, SHA-256, janela, métricas e política versionada.
- Preservar a semântica `HOLD` (não fecha) vs `FLAT` (intenção explícita de saída).
- Testar escapes e exaustão de recursos.
- Validar causalidade por prefix invariance, porque vectorização pode esconder look-ahead.

**BREAKING:** nenhuma. O sandbox atual é mantido como camada de validação estática; o isolamento de SO é adicional.

## Capabilities

### New Capabilities

- `research-sandbox-promotion`: isolamento de código gerado, promoção governada e semântica HOLD/FLAT.

### Modified Capabilities

Nenhuma.

## Impact

- **Código:** `backend/services/{strategy_sandbox,strategy_lifecycle,strategy_policy}.py`, `backend/{programmer_agent,backtesting_agent,studio_tasks,studio_backtests}.py`.
- **Base de dados:** evidência de promoção e hashes; sem migração destrutiva.
- **API:** `/api/studio/*` e lifecycle; sem ressuscitar rotas legadas.
- **Configuração:** limites de sandbox (CPU/mem/PID/tempo/source cap).
- **Operação:** reduz risco de execução arbitrária.
- **Documentação:** `docs/GENERATED_STRATEGY_SECURITY.md`, `docs/STRATEGY_LIFECYCLE.md`.
