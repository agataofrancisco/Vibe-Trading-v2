# Design

## Context

O motor actual suporta vários símbolos, agentes e estratégias, mas os backtests recentes com poucas operações não identificam um vencedor. Na conta Demo de 10 USD, o lote mínimo de 0,01 impediu as entradas estudadas. A descoberta deve preceder a simplificação operacional: primeiro uma comparação pequena e honesta, depois um único foco escolhido pelos dados.

## Goals / Non-Goals

**Goals:** pesquisa sem favorito, shortlist por dados/custos, comparações causais com critérios iguais, resultados reproduzíveis, conclusão explícita de `NO_WINNER` quando aplicável.

**Non-Goals:** comparar centenas de variantes, adicionar filtros a cada perda, afirmar que liquidez equivale a lucro, inferir rendimento de 10 USD por percentagens de uma conta grande ou executar ordens.

## Decisions

### D1 — Universo aberto e shortlist anterior ao PnL

Inventariar todos os pares FX da conta Demo que forneçam metadados verificáveis e histórico suficiente. Começar a inspeção por EUR/USD, USD/JPY, GBP/USD, USD/CAD, AUD/USD e USD/CHF devido ao volume global documentado; incluir outros pares ou cruzes se dados, custo e hipótese justificarem. Esta lista é **universo de pesquisa**, não ranking de rentabilidade. Antes dos backtests, seleccionar até quatro pares com regra documentada de cobertura, spread/commission/swap, volume mínimo, conversão e diversidade de sessões. Ausência de dados/custos produz `NOT_TESTABLE`, sem substituição silenciosa por outro par.

### D2 — Famílias e indicadores candidatos

Inventariar evidência para: (a) horário/sessão sem indicador; (b) tendência/momentum com MA; (c) price action em níveis, distinguindo breakout e reversão; (d) reversão à média com RSI ou Bollinger. ATR/volatilidade pode definir escala de stop ou regime, mas só entra se a hipótese e ablação forem registadas. Carry/rate differential fica numa faixa de pesquisa separada porque é normalmente de horizonte mais longo e exige taxas/swap observados; não se compara directamente com um sistema M15.

Após a revisão e **antes de ver resultados próprios**, fixar até três regras com fórmulas completas de sinal, entrada, stop, saída e invalidação, e até dois horizontes apropriados por regra. O primeiro lote terá no máximo 4 pares × 3 regras × 2 horizontes = 24 células, além de no-trade e entradas aleatórias pareadas como controlos. Menos células são preferíveis quando a evidência ou os dados não sustentarem o limite. Os indicadores não são adicionados como filtro pós-hoc para salvar uma regra.

### D3 — Dados e execução comparáveis

Snapshot read-only por par/horizonte com UTC, origem, cobertura, gaps e hash. Reutilizar o kernel de replay, barras fechadas, próxima entrada executável, bid/ask se disponível e custos explícitos (spread, comissão, slippage, swap). OHLC sem ticks é marcado como aproximação conservadora. Medir resultado bruto, líquido e com custos agravados; reportar trades, rejeições e posições abertas separadamente. Comparar regras no mesmo período comum e com a mesma política de risco. Um par com menos dados não recebe vantagem por uma janela diferente.

### D4 — Selecção e validação

Partição cronológica de desenvolvimento, validação e holdout final. Todas as 24 células possíveis e respectivas falhas entram no trial ledger. Ranking na validação considera expectancy líquida em R, incerteza, drawdown percentual, estabilidade temporal, sensibilidade a custos e número de operações; não apenas retorno ou win rate. O holdout é aberto **uma vez** para a configuração escolhida e uma baseline congelada. Se o resultado não resistir, estado `NO_WINNER` ou `INSUFFICIENT_EVIDENCE`; uma nova ideia exige nova versão e dados posteriores, sem reciclar o mesmo holdout para pesquisa.

### D5 — Capital pequeno e decisão final

Após a avaliação de sinal, passar as mesmas entradas pelo contrato real de volume/margem/risco da conta de 10 USD. Reportar `EXECUTABLE` ou `NOT_EXECUTABLE` por par e regra. Não aumentar lote, risco ou alavancagem para fabricar fills. A selecção de uma hipótese promissora não autoriza ordens; só define uma próxima change de implementação ou forward test.

## Risks / Trade-offs

- Estudos interbancários ou antigos podem não sobreviver a custos actuais de retalho.
- Os estudos positivos de MA/Bollinger sem custos não provam ganho líquido.
- Mesmo 24 células criam selecção múltipla; registar todas e manter holdout intocado.
- História limitada por par pode impedir comparação justa; `NOT_TESTABLE` é resultado válido.
- Nenhuma célula pode ser executável com 10 USD sob o lote mínimo actual.

## Migration Plan

Substituir a spec estreita por esta fase de descoberta, sem alterar o motor operativo. Publicar a matriz de evidência e a shortlist antes de correr novos backtests; implementar apenas as células congeladas; publicar decisão ou `NO_WINNER`. Não activar Demo/Live.
