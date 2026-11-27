# Tasks

## 1. Ciclo de vida e idempotência

- [ ] 1.1 Formalizar estados e transições monotónicas; adicionar testes de transição inválida. — sem evidência reproduzível; código existente pode estar parcial. Concluir com evidence_id.
- [ ] 1.2 Persistir `order_intent` antes do envio com chave de idempotência durável e IDs broker-scoped. — sem evidência reproduzível; código existente pode estar parcial. Concluir com evidence_id.
- [ ] 1.3 Implementar dedup de eventos duplicados e reordenação; testar.
- [ ] 1.4 Garantir que ACK não é tratado como fill. — sem evidência reproduzível; código existente pode estar parcial. Concluir com evidence_id.

## 2. Proteção e recuperação

- [ ] 2.1 Verificar SL/TP efetivos após fill; testar ausência, rejeição e quantidade/direção erradas.
- [ ] 2.2 Implementar política protetora/close autorizado quando a proteção falha; bloquear novas entradas.
- [ ] 2.3 Reconciliar em startup, reconnect, timeout, gap e periodicamente; testar estados ambíguos.
- [ ] 2.4 Implementar single-writer com lease/fencing; testar dois workers.

## 3. Conta e ambiente

- [ ] 3.1 Invalidar candidatos e reservas quando a conta muda entre autorização e dispatch.
- [ ] 3.2 Testar troca de conta, ambiente Demo/Live e scopes.
- [ ] 3.3 Preservar arm Live volátil e kill switch independente.

## 4. Contract tests e Demo

- [ ] 4.1 Criar contract tests com mensagens protobuf reais do SDK `spotware/OpenApiPy`.
- [ ] 4.2 Testar market order com relative SL/TP e codificação de distâncias.
- [ ] 4.3 Executar smoke Demo autorizado: ordem → fill → proteção → reconcile → close seguro → outcome.
- [ ] 4.4 Testar restart e outage simulado com posição protegida.

## 5. Verificação e documentação

- [ ] 5.1 Reexecutar testes de execução, reconciliação e proteção.
- [ ] 5.2 Atualizar `docs/ARCHITECTURE.md` e runbooks de recovery.
