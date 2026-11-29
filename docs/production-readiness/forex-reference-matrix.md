# Matriz de referências do hardening Forex

Revisão efectuada em 28 de Novembro de 2026 sobre as fontes primárias indicadas em `audit.md`. Esta matriz adopta ideias e contratos; não incorpora código externo.

| Fonte | Licença verificada | Padrão/método | Componente Vibe | Decisão |
|---|---|---|---|---|
| [NautilusTrader](https://github.com/nautechsystems/nautilus_trader) | LGPL-3.0 | Motor de eventos determinístico comum a backtest e live; relógio e mensagens explícitos | `global_replay`, runtime, execução | ADAPTAR o contrato e testes de paridade; REJEITAR cópia de código e reescrita do stack |
| [QuantConnect LEAN](https://github.com/QuantConnect/Lean) | Apache-2.0 | Modelos separados de fill, fee, slippage, buying power e settlement | reality model cTrader e carteira | ADAPTAR interfaces pequenas ao domínio cTrader; não importar o motor |
| [Freqtrade](https://github.com/freqtrade/freqtrade) | GPL-3.0 | Lookahead analysis e recursive analysis | causalidade, prefix invariance e warmup | ADOPTAR a metodologia de teste; REJEITAR código e componentes orientados a crypto |
| [Spotware OpenApiPy](https://github.com/spotware/OpenApiPy) | MIT | Mensagens protobuf, autenticação, dispatch e eventos oficiais da Open API | adapter/client cTrader e contract tests | ADOPTAR tipos/mensagens do SDK instalado e fixtures protobuf reais, preservando avisos MIT |
| [cTrader Python Algo Samples](https://github.com/spotware/ctrader-python-algo-samples) | MIT | Indicadores e exemplos da API Algo | fixtures independentes EMA/ATR/RSI | ADAPTAR apenas valores esperados; a API Algo é distinta da Open API |
| [tick-replay](https://github.com/XScryer/tick-replay) | MIT | Download e replay experimental de ticks bid/ask via cTrader | investigação de ticks e execution stress | INVESTIGAR formato e cobertura; REJEITAR dependência de produção sem auditoria de maturidade |
| [pysystemtrade](https://github.com/pst-group/pysystemtrade) | GPL-3.0 | Forecasts, position sizing e risco de carteira | allocator, exposição e validação | ADAPTAR conceitos e fórmulas independentes; REJEITAR cópia de código GPL |
| [cTrader Open API](https://help.ctrader.com/open-api/) | Documentação oficial/termos Spotware | Heartbeat, rate limits, volume em unidades de protocolo, símbolos, OAuth e histórico | `ctrader_client`, adapter, reality model | ADOPTAR como contrato normativo; confirmar versão efectiva em contract tests |
| [Nautilus architecture](https://nautilustrader.io/docs/latest/concepts/architecture/) | Documentação do projecto LGPL-3.0 | Separação data/risk/execution/portfolio e barramento de mensagens | fronteiras internas | ADAPTAR responsabilidades sem criar microserviços |
| [Freqtrade lookahead analysis](https://www.freqtrade.io/en/stable/lookahead-analysis/) | Documentação GPL-3.0 | Slices de indicadores para detectar dependência futura | testes de causalidade | ADOPTAR como padrão de teste independente |
| [Freqtrade recursive analysis](https://www.freqtrade.io/en/stable/recursive-analysis/) | Documentação GPL-3.0 | Comparação de warmups para estabilidade de indicadores recursivos | EMA/ATR/RSI | ADOPTAR como padrão de teste |
| [Lo, Mamaysky e Wang, NBER 7613](https://www.nber.org/papers/w7613) | Paper académico | Formalização não-paramétrica de padrões e avaliação estatística | pattern detection | ADAPTAR a separação entre detecção e poder preditivo; não assumir edge |
| [Bailey et al., PBO](https://escholarship.org/uc/item/4w1110bb) | Paper académico | Probability of Backtest Overfitting | selecção múltipla e registry de trials | ADOPTAR quando o número de trials e a estrutura dos dados o permitem; caso contrário INSUFFICIENT_EVIDENCE |
| [Bailey e López de Prado, DSR](https://doi.org/10.2139/ssrn.2460551) | Paper académico | Deflated Sharpe Ratio sob múltiplos testes e não-normalidade | avaliação Q1-Q12 | ADOPTAR com todas as tentativas registadas; não calcular com inputs incompletos |

## Regras de incorporação

- Código GPL/LGPL não é copiado para módulos proprietários desta change. Os conceitos são reimplementados a partir de contratos e cálculos independentes.
- Código MIT/Apache só pode ser incorporado se necessário, com atribuição e avisos preservados; a preferência desta change é usar APIs instaladas e fixtures próprias.
- Nenhuma referência externa é evidência de rentabilidade ou substitui testes contra o código real do Vibe Trading.
- Documentação da Spotware prevalece para unidades e protocolo cTrader; metadados da conta Demo prevalecem para limites específicos do símbolo.
