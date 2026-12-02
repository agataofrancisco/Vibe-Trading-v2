# Pesquisa comparativa Spotware × Vibe-Trading

Data: 2026-12-01. Repositórios clonados em `C:\swrefs-vibe`; a pasta de referência não é uma dependência do projeto. Os caminhos locais servem para inspeção, e os commits abaixo tornam a análise reproduzível.

## Inventário dos cinco projetos

| Projeto oficial | Commit | Conteúdo relevante | Relação com o projeto |
|---|---|---|---|
| [ctrader-algo-samples](https://github.com/spotware/ctrader-algo-samples) | `0bcec493` | 126 robôs, 251 indicadores, 23 plugins C#; eventos, ordens, proteções, UI e backtesting | Referência de comportamento do Algo interno; não é o SDK do backend |
| [ctrader-python-algo-samples](https://github.com/spotware/ctrader-python-algo-samples) | `929ba68d` | 126 robôs, 245 indicadores, 23 plugins Python; código `_main.py` e bridge C# | Exercícios Python nativos no cTrader; requer `clr/cAlgo.API` |
| [OpenApiPy](https://github.com/spotware/OpenApiPy) | `e944996e` | ClientService Twisted, deferreds, fila, heartbeat, protobuf gerado, auth e exemplos | SDK fixado em `pyproject.toml`; nosso wrapper isola a fila por conexão |
| [openapi-proto-messages](https://github.com/spotware/openapi-proto-messages) | `a9676f27` | Contrato de eventos, conta, ordens, instrumentos, histórico e unidades | Fonte para fixtures de protocolo; comparar com descriptor instalado |
| [ctrader-skills](https://github.com/spotware/ctrader-skills) | `51fc3e93` | Skills MCP/CLI, seis scripts matemáticos, referências de unidades e verificação | Guia para operação conversacional e exercícios; licença própria, não copiar código para produção automaticamente |

Os números de amostras são diretórios de primeiro nível, não estratégias independentes nem evidência de rentabilidade. Python e C# têm grande sobreposição funcional e algumas diferenças de versão/nome. Não se fez revisão linha a linha de todos os indicadores; o inventário abrange estrutura, exemplos de execução e contratos relevantes.

## Matriz funcional

| Domínio | Spotware | Vibe-Trading | Decisão |
|---|---|---|---|
| Sinais e eventos | `BarClosed`, RSI, Breakout, SMA, eventos de posição | `backend/strategies/deterministic.py`, registry e replay | Comparar causalidade e timing com exercícios; não importar estratégia pronta |
| Risco | Amostras de volume, break-even e partial close; skills com sizing/conversão | `quantity_rules`, `risk_engine`, `risk_gate`, proteção e reservas | Preservar autoridade existente; melhorar precisão, contrato e margem |
| Execução | Open API: auth, ordens, eventos, reconcile | `ctrader_client`, adapter, lifecycle durável e recovery | Corrigir unidade/histórico e cobrir conta/tipo com testes |
| História | `hasMore` em deals, ordens, posição e trendbars | getters retornam listas sem consumir `hasMore` | Exigir completude ou falha explícita |
| Conta/mercado | `accountType`, asset IDs, expected margin, spot, profundidade | conta Demo/Live, metadados, moeda inferida pelo nome e `get_expected_margin` em scripts | Incluir account type e valuation no pré-trade; depth é opcional |
| IA/operador | CLI e MCP com dados, ordens, cBots e backtest | Studio e agentes sobre motor FastAPI | Estudar ferramentas em Demo; qualquer integração futura usa gates existentes |
| Testes | Exemplos didáticos e scripts de self-test | testes adversariais, holdout, walk-forward, reconciliação | Nossa governança já é mais ampla; adicionar fixtures protocolar multiativo |

## Achados comprovados no código atual

1. **Spot:** `backend/ctrader_client.py` divide bid/ask por `10**digits` (aprox. linha 1230). `OpenApiMessages.proto` define ambos como `1/100000` (linhas 484–485). Para `digits != 5`, a conversão é incorreta.
2. **Preço absoluto:** `_decode_px` (aprox. linha 241) usa `moneyDigits` e um limiar heurístico; o protocolo representa `ProtoOAPosition.price`, SL/TP e preços de ordem/deal como `double` decimal. A falha depende do valor e da metadata, portanto o impacto por instrumento requer fixture.
3. **Completude:** `get_account_deals`, `get_account_orders` e `get_deals_by_position_id` devolvem arrays sem examinar `hasMore`; `get_ohlc_data` faz o mesmo para trendbars. O `.proto` marca `hasMore` nesses quatro tipos de resposta. Isto prova ausência de sinalização de truncamento, não prova que cada histórico atual esteja truncado.
4. **Heartbeat:** o SDK `tcpProtocol.py` envia heartbeat quando o último envio ultrapassa 20 s; a [FAQ oficial](https://help.ctrader.com/open-api/faq/) recomenda pelo menos um a cada 10 s. O nosso subtipo só isola fila/tarefa/timestamp por instância. Desconexões reais por esta causa ainda requerem medição.
5. **Margem:** `get_expected_margin` existe no cliente, mas só tem chamadas nos scripts `probe_forex_contracts.py` e `observe_forex_paper_signal.py`; não está no gate de dispatch de produção.
6. **Conversão:** `_conversion_rate_to_account` no adapter tenta par direto/inverso; `_quote_currency` infere por sufixo. Faltam asset IDs, conversão multi-hop e validação explícita de frescura nesse caminho.
7. **Tipo de conta:** o `.proto` expõe `ProtoOATrader.accountType`; os caminhos de execução observados não o projetam. O risco concreto depende do tipo de conta usado e da política de flip, a testar.
8. **SDK:** a versão instalada 0.9.2 não expõe `advancedTakeProfit` e `breakEvenProtection` no descriptor de `ProtoOANewOrderReq`, presentes no `.proto` recente. Isso é uma limitação de capacidade, não um bug em operações que não usam esses campos.

## Capacidades opcionais, com prioridade posterior

Pending orders completos, MARKET_RANGE, STOP_LIMIT, trailing stop, advanced TP, break-even nativo, trigger methods, depth, tick history, live trendbars, dynamic leverage, margin call events e CLI/MCP. A presença no protocolo ou em amostra não justifica ativá-las; cada uma exige caso de uso, suporte no SDK e broker, proteção de risco e read-back.

## Bases existentes que não devem ser duplicadas

`openspec/changes/harden-ctrader-execution` define idempotência, proteção e reconciliação; `harden-risk-and-portfolio` define sizing, reserva e autoridade financeira; `harden-market-data-and-time` define causalidade; `go-live-eligibility-and-release` governa promoção. Esta proposta especifica o contrato de entrada desses componentes e testes que os alimentam.

## Verificação da pesquisa

No levantamento anterior, 54 testes selecionados de cTrader, conta e unidades passaram com `python -m pytest`; isto comprova a baseline selecionada, não a ausência das lacunas acima. Os self-tests oficiais de position sizing (21), units encoding (32) e pip math (24) passaram. Nenhuma sessão de broker nem ordem foi usada nesta pesquisa.

## Estado após implementação

Os sete achados de contrato foram corrigidos no cliente/adapter: quotes e
trendbars usam a escala fixa do protocolo, preços absolutos não usam
`moneyDigits`, histórico pagina com cursor/dedup e expõe `complete`, o
heartbeat foi reduzido para oito segundos por conexão, reads têm orçamento e
backoff limitado, `accountType`/NETTED/HEDGED entram no gate, margem/free
margin usam Decimal, e valuation resolve asset IDs por até três saltos. A
comparação operacional está em `docs/research/ctrader-learning-workflow.md`;
os fixtures reproduzíveis estão em `docs/research/ctrader-protocol-fixtures.json`.

O smoke read-only Demo foi executado em 2026-12-02 e está registado em
`docs/research/ctrader_demo_smoke_20261202.json`: autenticação autorizada,
159 contratos completos, `accountType=HEDGED`, quotes e margem esperada
observados, e `orders_submitted=false`. A medição controlada de reconnect está
em `docs/research/ctrader_reconnect_20261202.json`: a queda forçada foi
observada e a reautorização ocorreu em 3.609 s, também sem ordens.
