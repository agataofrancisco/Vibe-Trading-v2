# Proposal

## Why

A comparação de cinco repositórios oficiais Spotware com o Vibe-Trading encontrou discrepâncias verificáveis no boundary da Open API: a cotação spot usa `10 ** digits` em vez da escala protocolar fixa de `100000`; preços decimais de posições podem ser divididos heurísticamente por `moneyDigits`; respostas históricas com `hasMore` são devolvidas sem indicar incompletude. Uma cotação ou posição errada pode contaminar sizing, risco, reconciliação e resultados. O SDK fixado em `ctrader-open-api==0.9.2` contém mensagens anteriores aos `.proto` de 2026.

## What Changes

- Codificar e testar unidades para cada campo da Open API: quote, trendbar, preço absoluto, distância relativa, volume e dinheiro.
- Tornar a leitura histórica completa ou explicitamente incompleta, com paginação limitada, deduplicação e tratamento de falhas.
- Revalidar heartbeat, limites de pedidos, reconexão, identidade de conta e semântica HEDGED/NETTED no transporte e no dispatch.
- Colocar margem estimada, contrato do instrumento e conversão de moeda verificados no gate de pré-ordem, sem duplicar a autoridade de risco existente.
- Manter compatibilidade controlada entre o SDK instalado e os `.proto` oficiais, adicionando capacidades opt-in apenas após testes e suporte real do broker.
- Preparar um percurso de aprendizagem com exemplos Algo Python/C#, CLI e MCP, sem lhes dar acesso direto ao dispatch de produção.

## Capabilities

### New Capabilities

- `ctrader-protocol-contract`: unidades, histórico completo, sessão, compatibilidade e pré-ordem.
- `ctrader-learning-workflow`: exercícios e ferramentas oficiais em Demo, com paridade e governança.

### Modified Capabilities

Nenhuma alteração direta às specs existentes. Esta mudança complementa `harden-ctrader-execution`, `harden-risk-and-portfolio`, `harden-market-data-and-time` e `go-live-eligibility-and-release`.

## Impact

- Código provável: `backend/ctrader_client.py`, `backend/adapters/ctrader.py`, `backend/services/quantity_rules.py`, consumidores de histórico e testes de contrato.
- API/estado: indicar completude, frescura e readiness sem exibir valores não verificados como factos.
- Operação: nenhuma ordem Live é autorizada por esta spec; implantação exige gates já existentes.
- Compatibilidade: manter o SDK atual até uma migração testada; novos campos do protocolo são opcionais e sujeitos a feature detection.

## Out of Scope

Provar rentabilidade de exemplos Spotware, copiar centenas de indicadores, executar cBots, colocar ordens, instalar MCP/CLI ou alterar a política de arm Live.
