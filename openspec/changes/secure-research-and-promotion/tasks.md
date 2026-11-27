# Tasks

## 1. Sandbox

- [ ] 1.1 Confirmar os limites atuais (source cap, timeout, max bars, RSS) e documentá-los.
- [ ] 1.2 Implementar isolamento de SO: container sem rede, non-root, FS read-only, temp efémero, limites de CPU/memória/PID/tempo, env filtrado.
- [ ] 1.3 Bloquear execução arbitrária se o isolamento não estiver disponível; permitir apenas revisão estática.
- [ ] 1.4 Testar escapes (filesystem, network, subprocess, dynamic code) e exaustão de recursos.

## 2. Causalidade

- [ ] 2.1 Implementar prefix invariance para código gerado; testar que sinais já disponíveis coincidem.
- [ ] 2.2 Rejeitar código que use barras futuras ou estado global mutável.

## 3. Lifecycle e promoção

- [ ] 3.1 Preservar `draft→backtested→validated→paper→eligible` e `retired`; testar transições.
- [ ] 3.2 Registar promoção com operador, motivo, SHA-256, janela, métricas e política.
- [ ] 3.3 Garantir que código gerado não entra no registry sem revisão e promoção.
- [ ] 3.4 Implementar `HOLD` vs `FLAT`; testar que `HOLD` não fecha e `FLAT` exige pathway.

## 4. Verificação e documentação

- [ ] 4.1 Testar que um hash alterado cria versão `draft`.
- [ ] 4.2 Testar que uma estratégia `paper` não executa em Live.
- [ ] 4.3 Atualizar `docs/GENERATED_STRATEGY_SECURITY.md` e `docs/STRATEGY_LIFECYCLE.md`.
