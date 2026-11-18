# Missão Terra: Lunar Eyes

## Escopo do Hackathon — MVP

### Princípio

O hackathon deve entregar um **MVP enxuto, científico e demonstrável**, suficiente para provar a visão futura sem tentar construir a plataforma completa.

> **Uma investigação muito bem executada vale mais do que um simulador enorme e superficial.**
> 

### Núcleo do MVP

**Pergunta central:**

> Como está a mudar a nossa Terra — e o que essas mudanças podem significar para quem vive nela?
> 

O MVP começa em **Angola** e usa **temperatura** como porta de entrada para investigar relações com:

- precipitação;
- umidade do solo;
- vegetação;
- agricultura;
- pecuária;
- água/ecossistemas;
- qualidade de vida, quando a evidência disponível permitir.

### Pipeline científico

```mermaid
flowchart LR
    A[NASA Data] --> B[Trend Detection]
    B --> C[System Relationships]
    C --> D[Angola Context]
    D --> E[Human / Sector Impacts]
    E --> F[Decision]
    F --> G[Scenario Simulation]
    G --> H[Learning]
```

O sistema separa rigorosamente:

1. **Observação** — o que os dados mostram que aconteceu.
2. **Inferência** — relações/associações suportadas pelos dados.
3. **Simulação** — cenários condicionais; não são previsões determinísticas.

### Dados prioritários

| Variável | Fonte inicial | Papel no MVP |
| --- | --- | --- |
| 🌡️ Temperatura | NASA POWER | variável principal / tendência histórica |
| 🌧️ Precipitação | GPM IMERG | relação com temperatura e disponibilidade hídrica |
| 💧 Umidade do solo | SMAP | camada complementar de stress hídrico |
| 🌱 Vegetação | MODIS NDVI | resposta/ecossistema e contexto agrícola |

**Regra de escopo:** não processar o planeta inteiro em alta resolução. Começar com Angola e selecionar um pequeno conjunto de regiões/casos representativos depois de analisar os dados.

### Caso investigativo

O sistema deverá encontrar **um caso real de mudança ambiental em Angola** em vez de fabricar um cenário genérico.

Exemplo de estrutura:

```mermaid
flowchart TD
    A[🌡️ Temperatura] --> B{Mudança significativa?}
    B -->|Sim| C[🌧️ Investigar precipitação]
    C --> D[💧 Investigar umidade do solo]
    D --> E[🌱 Investigar vegetação]
    E --> F[🌾 Avaliar setores potencialmente expostos]
    F --> G[🧑🏾‍🚀 Tomada de decisão]
    G --> H[🔬 Simulação educativa]
```

A seleção da região, período e fenómeno será orientada pelos dados, não escolhida arbitrariamente.

## Experiência do utilizador

### Lunar Mission / Game Mode

A Lua funciona como **centro narrativo de observação remota**, não como um segundo jogo independente.

Loop:

**Detectar → Diagnosticar → Decidir → Simular → Comparar → Aprender**

O jogador recebe um alerta sobre Angola, investiga pistas, identifica possíveis relações, escolhe uma decisão e observa o resultado de um cenário educativo.

Não construir para o hackathon:

- base lunar 3D complexa;
- crafting;
- economia completa;
- multiplayer;
- dezenas de missões.

Construir **uma missão completa e polida**.

### Explorer Mode

Para crianças, estudantes e público geral:

- linguagem simples;
- pistas visuais;
- perguntas e decisões;
- progressive disclosure;
- conceitos científicos introduzidos gradualmente.

Exemplo:

> “Está ficando mais quente.” → “A temperatura aumentou X.” → “Land Surface Temperature.”
> 

### Scientist Mode

Uma camada analítica compacta, baseada nos mesmos dados:

- série temporal;
- tendência/slope;
- anomalia;
- significância estatística;
- comparação entre variáveis;
- mapa;
- dataset/fonte;
- metodologia;
- limitações e incerteza.

Não construir um Power BI da NASA. Uma análise profunda de **um caso** é suficiente.

## Complexidade científica: limite desejado

O projeto **não deve ficar superficial** só porque é educativo.

A complexidade será colocada no **motor de análise**, não no volume de funcionalidades.

O núcleo analítico deve, quando os dados permitirem, responder:

- O que mudou?
- Onde mudou?
- Quanto mudou?
- A mudança é estatisticamente significativa?
- Outras variáveis mudaram junto?
- Em que período ocorreu a mudança?
- O que podemos e não podemos inferir?
- Que setores podem estar expostos?

### O que NÃO fazer

- apresentar correlação como causalidade;
- usar LLM para inventar conclusões científicas;
- afirmar previsões determinísticas;
- adicionar datasets só para parecer tecnicamente complexo;
- criar uma simulação cuja lógica não possa ser explicada.

### Papel da IA

A IA pode apoiar:

- explicação dos resultados em linguagem natural;
- adaptação da experiência educativa;
- geração de perguntas/pistas;
- tradução entre linguagem simples e linguagem científica;
- narrativa.

**Cálculos científicos e métricas principais devem permanecer determinísticos e auditáveis.**

## O que torna o projeto competitivo

Não competir apenas com “dashboard + trend line”.

A diferenciação está na cadeia completa:

**NASA Data → Trend Detection → Earth System Relationships → Angola → Impacto humano/setorial → Decisão → Simulação → Educação.**

O produto também cria uma ponte entre dois challenges:

- **Earth System Trend Detective** fornece o núcleo científico.
- **Build a Junior Astronaut Mission Trainer** fornece a interface narrativa/gamificada.

A Lua é o contexto que une ambos.

## Impacto local e potencial global

### Angola primeiro

Usar:

- geografia e províncias angolanas;
- contextos agrícolas relevantes;
- pecuária;
- épocas de chuva;
- água e condições ambientais;
- referências culturais adequadas para educação científica.

Objetivo: ajudar crianças angolanas a perceber que **observar a Terra do espaço está diretamente ligado à vida que acontece no chão**.

### Escala global depois

A arquitetura deve permitir trocar Angola por outra região sem reescrever o motor científico.

> **Localização é a primeira aplicação; não é o limite do produto.**
> 

## Critério de sucesso da demo

Em aproximadamente 3 minutos, o jurado deve conseguir ver:

1. um alerta real sobre Angola;
2. dados NASA;
3. uma tendência detectada;
4. relação com outras variáveis;
5. interpretação contextualizada;
6. decisão do utilizador;
7. cenário simulado;
8. explicação educativa;
9. acesso à análise técnica.

## Visão futura

O hackathon prova apenas o primeiro caso.

```mermaid
flowchart LR
    A[🇦🇴 Angola / Mission 01] --> B[🌍 África]
    B --> C[🌎 Global Earth]
    C --> D[Earth System Intelligence]
    D --> E[Education + Decision Support]
```

A visão futura é uma plataforma em que diferentes regiões e problemas do Earth System podem ser investigados através da mesma infraestrutura científica e educativa.

## Próximo passo técnico — pesquisa orientada pelos dados

A próxima etapa é **pesquisar e validar os dados antes de fechar o caso investigativo**. Não vamos escolher previamente uma história e depois procurar dados que a confirmem.

### Objetivo

Construir uma matriz técnica **Temperatura × Precipitação × Soil Moisture × Vegetação × Agricultura × Pecuária × Qualidade de Vida**, identificando o que é realmente utilizável no MVP.

Para cada variável/dataset, registrar:

- dataset e produto exato;
- fonte oficial NASA;
- API/acesso e formato;
- período histórico disponível;
- resolução espacial;
- resolução temporal;
- cobertura de Angola;
- lacunas e qualidade dos dados;
- método de agregação necessário;
- método estatístico/análise possível;
- relações que podem ser investigadas;
- afirmações cientificamente defensáveis;
- limitações e incertezas;
- dificuldade de implementação;
- custo/infraestrutura;
- viabilidade dentro das ~48h do hackathon.

### Critério de seleção do primeiro caso

Depois da pesquisa, selecionar **um único caso investigativo real em Angola** que maximize simultaneamente:

1. evidência científica clara;
2. interesse visual/narrativo;
3. relação entre pelo menos 3 variáveis do Earth System;
4. relevância para uma atividade/setor humano;
5. capacidade de gerar uma decisão educativa;
6. possibilidade de explicar a metodologia ao jurado;
7. viabilidade técnica no hackathon.

### Regra científica

O caso deve ser **descoberto nos dados**, não inventado previamente. Se os dados não sustentarem uma relação, o produto deve mostrar essa ausência ou incerteza em vez de forçar uma narrativa.

### Ordem de execução

**1. Pesquisar datasets → 2. Validar acesso e cobertura → 3. Explorar dados de Angola → 4. Detectar candidatos a tendências → 5. Testar relações → 6. Avaliar significância/robustez → 7. Escolher o caso → 8. Definir a missão educativa → 9. Implementar MVP.**

### Hipótese de arquitetura

O motor científico será separado da camada de experiência:

```mermaid
flowchart TD
    A[NASA Datasets] --> B[Data Pipeline]
    B --> C[Trend / Anomaly Detection]
    C --> D[Statistical Validation]
    D --> E[Cross-variable Analysis]
    E --> F[Case Selection]
    F --> G[Educational Mission]
    G --> H[Explorer Mode]
    G --> I[Scientist Mode]
    G --> J[Scenario Simulation]
```

**Decisão atual:** complexidade no motor científico; simplicidade na experiência. O MVP deve provar uma investigação profunda, não uma grande quantidade de funcionalidades.

## Pesquisa preliminar de dados — 04/10/2026

A pesquisa inicial confirma que as quatro variáveis centrais são tecnicamente viáveis, mas **não têm a mesma profundidade temporal**. Isso é importante para não construir uma análise que misture períodos incompatíveis.

### 1. Temperatura — NASA POWER

- APIs temporalmente prontas para análise: diária, mensal/anual e climatologia.
- Dados meteorológicos diários disponíveis desde **1981 até quase tempo real**.
- Resolução dos produtos meteorológicos: aproximadamente **0,5° × 0,625°**.
- Permite JSON/CSV/NetCDF.
- Boa candidata para construir a série histórica principal.
- Fonte: [https://power.larc.nasa.gov/docs/services/api/temporal/](https://power.larc.nasa.gov/docs/services/api/temporal/)

### 2. Precipitação — GPM IMERG

- IMERG V07B atualmente cobre **jan/1998–presente**.
- Grade de **0,1° × 0,1° (~10 km)**.
- Produtos disponíveis em escalas de 30 min, diária e mensal.
- Para o MVP, a opção mais racional é trabalhar com **agregação mensal**, reduzindo ruído e custo de processamento.
- O IMERG Final é o produto de maior qualidade para pesquisa, embora tenha maior latência.
- Fonte: [https://gpm.nasa.gov/data/directory](https://gpm.nasa.gov/data/directory)

### 3. Umidade do solo — SMAP

- Produto Enhanced L3 diário de **9 km**.
- Série começa em **2015**.
- A missão mede a umidade da camada superficial do solo e oferece flags de qualidade.
- É uma excelente camada para explicar por que uma deficiência de precipitação pode ou não aparecer como stress hídrico no solo.
- Limitação: a série é muito mais curta que POWER/IMERG.
- Fonte: [https://www.earthdata.nasa.gov/](https://www.earthdata.nasa.gov/)

### 4. Vegetação — MODIS NDVI

- MOD13Q1 V6.1: **250 m, 16 dias**, desde 2000.
- Existem também produtos a 500 m, 1 km e 0,05°, além de composições mensais.
- Para o MVP, **NDVI mensal/agregado por região** é provavelmente mais adequado que trabalhar com pixels de 250 m individualmente.
- Fonte: [https://search.earthdata.nasa.gov/search?q=mod13](https://search.earthdata.nasa.gov/search?q=mod13)

### Matriz inicial de viabilidade

| Variável | Dataset | Histórico | Resolução | Papel | Viabilidade 48h |
| --- | --- | --- | --- | --- | --- |
| 🌡️ Temperatura | NASA POWER | 1981–presente | ~0,5° × 0,625° | tendência climática | 🟢 Alta |
| 🌧️ Precipitação | GPM IMERG V07B | 1998–presente | 0,1° | stress hídrico / sazonalidade | 🟢 Alta |
| 💧 Soil moisture | SMAP L3 | 2015–presente | 9 km | confirmação de stress hídrico | 🟡 Média |
| 🌱 NDVI | MODIS MOD13Q1 | 2000–presente | 250 m / agregável | resposta da vegetação | 🟢 Alta |

### Primeiro candidato a caso: seca no sul de Angola — 2018/2019

A pesquisa não prova ainda o caso final, mas encontrou um candidato **fortíssimo para investigação com dados reais**:

**Cunene + Huíla + Namibe / época agrícola 2018–2019.**

Evidências independentes já encontradas:

- NASA documentou condições de seca no sul da África em 2018–2019, incluindo **solos especialmente secos no sul de Angola**, stress de vegetação e défices de precipitação.
- A NASA relacionou explicitamente observações de precipitação, temperatura, umidade do solo e vegetação como componentes complementares para monitorar seca e impactos agrícolas.
- Estudos recentes sobre o sul de Angola identificam 2019 como um dos eventos de seca mais extremos das últimas décadas, com sinais particularmente fortes em Cunene e Huíla.
- A FAO documentou impactos sobre segurança alimentar, agricultura e pecuária em Cunene e Huíla durante a seca de 2019.
- A plataforma agroclimática do INAMET monitora especificamente Cunene, Huíla e Namibe, reforçando a relevância operacional dessas regiões.

Fontes-chave:

- NASA — Drought Harms Corn Crops in Southern Africa: [https://science.nasa.gov/earth/earth-observatory/drought-harms-corn-crops-in-southern-africa-144704/](https://science.nasa.gov/earth/earth-observatory/drought-harms-corn-crops-in-southern-africa-144704/)
- NASA — When Drought Threatens Crops: [https://science.nasa.gov/earth/natural-disasters/droughts/when-drought-threatens-famine-warnings/](https://science.nasa.gov/earth/natural-disasters/droughts/when-drought-threatens-famine-warnings/)
- FAO — Drought-affected households in Cunene and Huila: [https://www.fao.org/in-action/drought-portal/project-detail/improved-food-security-for-drought-affected-households-in-cunene-and-huila-province-of-angola/en](https://www.fao.org/in-action/drought-portal/project-detail/improved-food-security-for-drought-affected-households-in-cunene-and-huila-province-of-angola/en)
- INAMET — Monitorização Agro-Climática: [https://agroclima.inamet.gov.ao/](https://agroclima.inamet.gov.ao/)
- Estudo 2026 sobre seca no sul de Angola: [https://www.mdpi.com/2073-445X/15/5/728](https://www.mdpi.com/2073-445X/15/5/728)

### Hipótese de investigação — ainda não validada

A hipótese de trabalho é:

**2018/19 → precipitação abaixo do normal → menor umidade do solo → stress de vegetação → exposição de agricultura/pecuária.**

A temperatura entra como variável adicional para verificar se houve **anomalia/tendência térmica concomitante** e para evitar uma narrativa simplista de “seca = falta de chuva”.

O sistema deverá testar:

- magnitude da anomalia;
- timing dentro da época chuvosa;
- atraso entre chuva → umidade do solo → NDVI;
- diferenças entre Cunene, Huíla e Namibe;
- significância estatística das tendências/anomalias;
- possíveis relações entre variáveis;
- limites do que os dados permitem afirmar.

**Importante:** este é um **candidato**, não o caso final. A próxima etapa é baixar/extrair amostras reais dos datasets para Angola e verificar se a hipótese se sustenta quantitativamente.

### Próximo passo imediato

**Não implementar o produto ainda.**

Primeiro construir um **notebook/protótipo científico de exploração** que:

1. obtenha temperatura do POWER;
2. obtenha precipitação do IMERG;
3. obtenha soil moisture do SMAP;
4. obtenha NDVI do MODIS;
5. normalize/agregue as séries para uma escala temporal comum;
6. calcule anomalias e tendências;
7. teste correlações com defasagens temporais;
8. compare Cunene, Huíla e Namibe;
9. gere gráficos/mapas simples;
10. determine se 2018/19 é realmente o melhor caso.

Só depois dessa validação fecharemos a missão do jogo.

```mermaid
flowchart LR
    A[NASA POWER] --> E[Common Time Scale]
    B[GPM IMERG] --> E
    C[SMAP] --> E
    D[MODIS NDVI] --> E
    E --> F[Anomaly + Trend]
    F --> G[Lagged Relationships]
    G --> H[Cunene / Huila / Namibe]
    H --> I[Case Ranking]
    I --> J[Final Mission]
```

## Decisões consolidadas — validação científica

### Estado atual

O projeto entra agora numa fase de **validação científica antes da implementação**. A visão e o escopo do MVP estão definidos, mas o caso investigativo final ainda não está fechado.

### Decisões importantes

- **Não fabricar a narrativa antes dos dados.** O caso final será escolhido pela evidência encontrada nas séries NASA.
- **Cunene + Huíla + Namibe, 2018/19** é atualmente o principal candidato de investigação, devido à evidência independente de seca e relevância para agricultura, pecuária e água. Continua sendo apenas uma hipótese até ser validado quantitativamente.
- A pergunta científica mais interessante a testar é a interação entre **precipitação → umidade do solo → vegetação**, com **temperatura** como variável ambiental complementar.
- Devemos testar **defasagens temporais (lags)** entre essas variáveis, e não apenas correlações no mesmo mês.
- A análise deve distinguir **anomalia**, **tendência**, **correlação** e **causalidade**.
- Não serão apresentados números ou conclusões que não tenham sido calculados a partir dos dados reais.
- Se a hipótese 2018/19 não for sustentada pelos dados, ela será descartada ou reformulada.

### Investigação científica a executar

```mermaid
flowchart LR
    A[🌧️ Precipitação] --> B[💧 Soil Moisture]
    B --> C[🌱 NDVI]
    T[🌡️ Temperatura] --> B
    T --> C
    A --> C
    B --> D[📊 Anomalias + Tendências]
    C --> D
    T --> D
    D --> E[⏱️ Lag Analysis]
    E --> F[🇦🇴 Cunene / Huíla / Namibe]
    F --> G[🏆 Ranking de casos]
    G --> H[🎮 Missão final]
```

### Ordem imediata

1. Obter dados reais dos quatro datasets.
2. Normalizar para uma escala temporal comum, provavelmente mensal.
3. Construir baseline/climatologia e anomalias.
4. Medir tendências e significância.
5. Testar correlações contemporâneas.
6. Testar lags entre precipitação, soil moisture e NDVI.
7. Comparar Cunene, Huíla e Namibe.
8. Selecionar o caso com melhor combinação de evidência científica, relevância humana, narrativa e viabilidade.
9. Só então desenhar a missão/jogo definitiva.

### Regra de ouro

> **Os dados escolhem a história; a história não escolhe os dados.**
> 

O hackathon continuará enxuto: **uma investigação profunda + uma missão jogável + uma camada Scientist**, em vez de uma plataforma extensa e superficial.

[00 — Project HQ & 4-Week Roadmap](https://app.notion.com/p/00-Project-HQ-4-Week-Roadmap-3f02fe15bccb81f99255c8b0d18319e5?pvs=21)

[01 — Team & Responsibilities](https://app.notion.com/p/01-Team-Responsibilities-3f02fe15bccb814ea073e7742cfbf0a8?pvs=21)

[02 — Technology Stack](https://app.notion.com/p/02-Technology-Stack-3f02fe15bccb81a99f0bcef84a99ddb7?pvs=21)

[03 — Scientific Data Pipeline Plan](https://app.notion.com/p/03-Scientific-Data-Pipeline-Plan-3f02fe15bccb810a9c72d0b5333b6141?pvs=21)

[04 — Product Architecture & Scope](https://app.notion.com/p/04-Product-Architecture-Scope-3f02fe15bccb81d4a7aad82dc5fda2e5?pvs=21)

[05 — Backlog & Sprint Board](https://app.notion.com/p/05-Backlog-Sprint-Board-3f02fe15bccb816e82aef1e579aa526c?pvs=21)

[06 — Research Lab / Data Engineering](https://app.notion.com/p/06-Research-Lab-Data-Engineering-3f02fe15bccb81ce9314feae3cd12c31?pvs=21)

[07 — Backend Engineer — API & Data Service](https://app.notion.com/p/07-Backend-Engineer-API-Data-Service-3f02fe15bccb811b91e5e0a8da55526c?pvs=21)

[08 — Frontend Engineer — Scientist & Explorer Web](https://app.notion.com/p/08-Frontend-Engineer-Scientist-Explorer-Web-3f02fe15bccb81e6be21e8b32ec4485c?pvs=21)

[09 — Unity Developer — Lunar Mission](https://app.notion.com/p/09-Unity-Developer-Lunar-Mission-3f02fe15bccb810b9e62dbe077ea5d5b?pvs=21)

[10 — AI Engineer — Scientific Explanation Layer](https://app.notion.com/p/10-AI-Engineer-Scientific-Explanation-Layer-3f02fe15bccb811099dfc40c92074660?pvs=21)

[11 — UI/UX + Project Manager — Product System](https://app.notion.com/p/11-UI-UX-Project-Manager-Product-System-3f02fe15bccb81b0993deedb6a2772f3?pvs=21)

## Estado operacional — 27/10/2026

**Estado:** documentação científica e contrato inicial da API preparados no GitHub. A aquisição real do NASA POWER e a validação quantitativa do candidato de seca de 2019 continuam pendentes. O caso não deve ser apresentado como validado.

**Decisão de execução:** o desenvolvimento do esqueleto pode começar com fixtures explicitamente identificadas como MOCK, enquanto a equipa resolve a aquisição e validação dos dados. Não mostrar valores fictícios como observações NASA.

**Gate científico:** antes de fechar a narrativa da missão, inspeccionar temperatura e precipitação reais, registar cobertura/unidades/qualidade, agregar por província e decidir se o candidato 2018/19 é suportado, restringido, inconclusivo ou rejeitado.

**GitHub:** [tuyenecomesso/Lunar-Eyes](https://github.com/tuyenecomesso/Lunar-Eyes)

[12 — Kickoff & Operating Manual](https://app.notion.com/p/12-Kickoff-Operating-Manual-4062fe15bccb81b5a212ea4ad342a8ef?pvs=21)

[13 — Lunar Mission Design System & Stitch Design MD](https://app.notion.com/p/13-Lunar-Mission-Design-System-Stitch-Design-MD-4082fe15bccb8153b632da02b33082aa?pvs=21)

[14 — Google Stitch Prompts — Website Screens](https://app.notion.com/p/14-Google-Stitch-Prompts-Website-Screens-4082fe15bccb81598523f48ef63d62ce?pvs=21)

[15 — Google Stitch Prompts — Lunar Game UI](https://app.notion.com/p/15-Google-Stitch-Prompts-Lunar-Game-UI-4082fe15bccb81c58696c0b1950ebcdb?pvs=21)