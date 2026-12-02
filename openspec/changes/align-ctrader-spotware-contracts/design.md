# Design

## Contexto e evidência

Inventário em `research.md`. O projeto usa OpenApiPy 0.9.2, Twisted e um adaptador externo; os exemplos Algo são programas internos da plataforma. O código já contém ledger durável, reconciliação, proteção, autorização financeira e testes adversariais. Esta mudança foca a fidelidade da informação que entra nessas camadas.

## Goals / Non-Goals

**Goals:** eliminar ambiguidades de unidades e truncamento; provar comportamento por contrato; preservar os gates existentes; permitir aprendizagem e comparação controlada com os exemplos oficiais.

**Non-Goals:** substituir o motor FastAPI por cBots; adotar todos os recursos da Open API; escolher uma estratégia lucrativa com base em amostras; relaxar restrições Live.

## Decisions

### 1. Unidade tipada por campo

Um único codec do boundary SHALL diferenciar: `ProtoOASpotEvent.bid/ask` e OHLC de trendbar em `1/100000`; preços absolutos de ordem/posição/deal em preço decimal; `relativeStopLoss/relativeTakeProfit` em `1/100000` de distância; volume protocolar em centésimos de unidade; dinheiro em `10^-moneyDigits`. `digits` serve para precisão de apresentação/validação, nunca para escalar quote. `moneyDigits` só serve para dinheiro. A função heurística `_decode_px` será eliminada dos preços absolutos após fixtures multiativo.

### 2. Resultado histórico com completude explícita

O leitor SHALL consumir `hasMore` para deals, ordens, deals por posição e trendbars. Paginar por janelas de tempo não sobrepostas, com fronteiras documentadas, IDs/timestamps para dedup, limites de tempo e contagem. Se o broker não permitir completar a janela, devolver erro ou `complete=false` com causa; consumidores financeiros e de calibração SHALL falhar fechado. Uma janela `hasMore=true` sem progresso não pode repetir indefinidamente. O importador offline tem caminho próprio e será auditado separadamente.

### 3. Sessão e pre-trade

Manter o isolamento por instância do `TcpProtocol`. Verificar a recomendação oficial de heartbeat de 10 segundos contra o SDK que aguarda mais de 20; aplicar um intervalo configurado e testável, sem modificar `site-packages`. Separar orçamento de pedidos históricos e comuns por conexão; 429 provoca backoff com jitter apenas em reads idempotentes. Após reconnect, reautenticar, recarregar metadados e reconciliar antes de reabrir entradas.

O snapshot de conta SHALL incluir tipo HEDGED/NETTED e permissões. Uma operação oposta em NETTED ou tipo desconhecido exige semântica explícita e estado atual reconciliado. O gate final SHALL consultar margem esperada para o volume final e comparar com free margin verificada e buffer de política; ausência de resposta bloqueia a entrada, preservando saídas protetoras. A autoridade de sizing e reserva continua em `harden-risk-and-portfolio`.

### 4. Contrato e conversão

Usar IDs de base/quote asset reportados pelo broker, com cadeia determinística de conversão quando não houver par direto, quote fresca, spread conservador, limites de hops e falha fechada. Cálculos monetários críticos passam a usar `Decimal` internamente e só são convertidos para tipos protocolar/API no boundary, com arredondamento para baixo documentado e risco final recalculado.

Congelar fixtures tanto do SDK instalado quanto dos `.proto` oficiais. Uma atualização de mensagens geradas requer teste de descriptor, serialização e compatibilidade de runtime, sem sobrescrever manualmente os arquivos de dependência. Advanced TP/break-even só entram em fase posterior se a versão instalada e o broker comprovarem suporte.

### 5. Sequência e rollback

1. Fixtures e caracterização do comportamento atual; 2. codec e testes; 3. leitores históricos e propagação de completude; 4. sessão/conta/margem/conversão; 5. smoke read-only em Demo e comparação com dados do cTrader; 6. qualquer smoke de ordens Demo segue a spec existente de execução. Em rollback, novas entradas ficam bloqueadas quando a integridade do dado é desconhecida; gestão/saída de posição continua disponível.

## Riscos e questões abertas

- Paginação por tempo com muitos eventos no mesmo milissegundo pode não progredir. O leitor deve sinalizar impossibilidade de completude e exigir uma janela menor ou outra API, nunca descartar silenciosamente.
- Um heartbeat abaixo de 10 segundos deve ser validado no protocolo/servidor em Demo, sem alegar que a mudança isoladamente resolve todas as desconexões.
- A margem esperada pode variar até o envio; o buffer reduz a exposição, mas não garante aceite.
- `accountType` e campos novos precisam de verificação no descriptor instalado e numa resposta real; suporte do `.proto` mais novo não implica suporte imediato do SDK fixado.
