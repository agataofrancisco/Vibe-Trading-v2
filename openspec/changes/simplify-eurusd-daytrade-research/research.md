# Research

Pesquisa de 30/11/2026. Não existe uma estratégia intradiária universalmente «melhor» demonstrada para EUR/USD. A escolha de breakout + SMA é uma **hipótese de engenharia**: preço, nível e média móvel têm definições causais simples e permitem medir a contribuição de cada componente.

| Evidência primária | Resultado relevante | Implicação para a change |
| --- | --- | --- |
| Hsu, Taylor e Wang, *Journal of International Economics* (2016), https://www.sciencedirect.com/science/article/pii/S0022199616300472 | Estudaram mais de 21 mil regras técnicas em FX, com controlo de data snooping e validação fora da amostra; a rentabilidade variou por período. | Testar uma hipótese pequena e preservar holdout, sem declarar que MA é vencedora. |
| Neely e Weller, Federal Reserve Bank of St. Louis (1999), https://fraser.stlouisfed.org/files/docs/publications/frbsl_wp/1999-016.pdf | Para as regras técnicas intradiárias estudadas, custos e horários realistas eliminaram evidência de retornos excedentes. | Custos e horário pertencem ao resultado principal, não a uma nota de rodapé. |
| *Technical Trading and Testing of Intra-day Market Efficiency in the Foreign Exchange Market* (2014), https://acta.ef.jcu.cz/pdfs/aub/2014/01/01.pdf | No EUR/USD estudado, EMAs em 5 minutos sofreram com baixo ganho por trade e custos; médias em horizontes mais longos tiveram resultados melhores naquele período. | Começar em M15 e testar MA como filtro, não presumir que cruzamentos frequentes ganham. |
| Bailey et al., *Pseudo-Mathematics and Financial Charlatanism* (2014), https://papers.ssrn.com/sol3/Delivery.cfm/SSRN_ID2423465_code434076.pdf?abstractid=2308659&mirid=1 | Mais configurações testadas elevam o risco de escolher por sorte uma estratégia com mau desempenho futuro. | Limitar a grelha, registar tentativas e não reutilizar o holdout para ajustes. |

Alternativas investigadas mas adiadas: cruzamento de duas médias (mais entradas e custos), reversão à média (hipótese de mercado diferente), padrões visuais/ICT não formalizados e IA como filtro. Se o breakout + SMA falhar, o resultado será documentado antes de abrir uma nova hipótese.
