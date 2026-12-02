# Spec Delta

## Purpose

Garantir que dados, unidades, sessão e pré-ordem cTrader respeitam o contrato Spotware e expõem incompletude antes de afetar risco ou execução.

## ADDED Requirements

### Requirement: Field-specific protocol units

O boundary cTrader SHALL decodificar spot bid/ask e OHLC de trendbar com escala fixa de `100000`, preços absolutos de posições/ordens/deals como preços decimais, volume protocolar em centésimos da unidade do símbolo e dinheiro segundo `moneyDigits`. O sistema SHALL NOT inferir escala de preço de `digits` ou `moneyDigits`.

#### Scenario: Quote from a three-digit symbol

- **GIVEN** USDJPY com `digits=3` e bid protocolar `15731000`
- **WHEN** o spot é decodificado
- **THEN** o bid é `157.31`, independentemente de `digits`

#### Scenario: Absolute price with money precision

- **GIVEN** uma posição com preço decimal `15731.0` e `moneyDigits=2`
- **WHEN** a posição é reconciliada
- **THEN** o preço continua `15731.0`
- **AND** `moneyDigits` só escala os campos monetários

#### Scenario: Protection distance and volume

- **GIVEN** um MARKET com stop relativo e volume derivados de um contrato verificado
- **WHEN** a mensagem é serializada
- **THEN** a distância inteira respeita a granularidade protocolar e o step do símbolo
- **AND** a perda no stop após arredondamento não excede o orçamento autorizado

### Requirement: Complete or explicitly incomplete historical reads

Os leitores de deals, ordens, deals por posição e trendbars SHALL observar `hasMore` e SHALL paginar com dedup, limite e progresso verificável, ou devolver incompletude explícita. Consumidores de P&L, reconciliação, calibração e elegibilidade SHALL NOT tratar um fragmento como histórico completo.

#### Scenario: More pages exist

- **GIVEN** uma resposta com `hasMore=true`
- **WHEN** o consumidor pede histórico integral no intervalo
- **THEN** o leitor prossegue até cobrir o intervalo ou falha explicitamente
- **AND** itens repetidos nas fronteiras contam uma única vez

#### Scenario: Pagination cannot advance

- **GIVEN** eventos demais no mesmo timestamp ou falha numa página
- **WHEN** o leitor não consegue progredir
- **THEN** informa `complete=false` ou erro com intervalo e causa
- **AND** não produz um P&L ou veredicto de promoção como se fosse completo

### Requirement: Session readiness and account semantics

O transporte SHALL manter heartbeat dentro do intervalo recomendado, orçamentos distintos para pedidos históricos e comuns e isolamento entre conexões. Após reconnect, a entrada SHALL aguardar autenticação, metadados e reconciliação. O tipo de conta SHALL ser observado antes de executar uma ordem oposta.

#### Scenario: Reconnection

- **GIVEN** uma desconexão seguida de nova sessão
- **WHEN** o socket volta a conectar
- **THEN** nenhuma nova entrada é enviada até verificar conta, metadados e exposição

#### Scenario: Netted or unknown account

- **GIVEN** uma posição aberta e uma ordem em direção oposta
- **WHEN** a conta é NETTED ou o tipo não foi verificado
- **THEN** o dispatch só prossegue segundo uma política explícita compatível com a conta
- **AND** não presume que a ordem abrirá uma segunda posição

### Requirement: Verified pre-order valuation and margin

A autorização final de entrada SHALL usar contrato e moeda do símbolo verificados, conversão fresca para a moeda da conta, volume final na grade do broker, margem esperada reportada pelo broker e free margin verificada com buffer configurado. Dados ausentes ou obsoletos SHALL bloquear novas entradas sem bloquear saídas protetoras.

#### Scenario: Cross-currency sizing

- **GIVEN** um símbolo cuja quote asset difere da moeda da conta
- **WHEN** o risco é dimensionado
- **THEN** a conversão usa asset IDs e uma cadeia de quotes verificadas
- **AND** o risco final é recalculado depois de ajustar o volume para baixo

#### Scenario: Margin unavailable

- **GIVEN** um candidato aprovado pela estratégia mas sem resposta de margem esperada
- **WHEN** o gate final avalia a entrada
- **THEN** a entrada é bloqueada com motivo observável
- **AND** gestão e saída de posições existentes permanecem disponíveis

### Requirement: Controlled SDK and protocol compatibility

O projeto SHALL fixar e testar a versão instalada do SDK e os descriptors usados em produção. Campos presentes apenas no `.proto` recente SHALL permanecer desativados até prova de serialização, suporte do broker e leitura de retorno.

#### Scenario: New feature absent from installed descriptor

- **GIVEN** `advancedTakeProfit` ausente no SDK instalado
- **WHEN** uma configuração pede esse recurso
- **THEN** o sistema recusa a configuração com motivo explícito
- **AND** não simula que o broker o ativou
