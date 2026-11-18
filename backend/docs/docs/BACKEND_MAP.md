# Lunar Eyes — Mapa do Backend do MVP

> Estado: proposta de implementação. Este documento não valida cientificamente o caso de seca de 2018/19; apenas define como o backend o irá investigar, preservar e expor sem fabricar conclusões.

## 1. Missão do backend

O backend é o **motor científico auditável** de Lunar Eyes. A sua responsabilidade não é gerar uma narrativa a partir de um LLM: é recolher dados de observação, normalizá-los, calcular métricas determinísticas, guardar a proveniência e disponibilizar uma missão educativa somente quando houver evidência suficiente.

O cliente web (Explorer/Scientist) e o cliente Unity consomem o mesmo `case` publicado. A camada de IA, se existir, recebe apenas um pacote factual já aprovado pelo motor científico e não calcula métricas nem altera conclusões.

```mermaid
flowchart LR
    S[NASA / fontes locais] --> I[Ingestion workers]
    I --> R[Raw object storage]
    R --> N[Normalização geoespacial e mensal]
    N --> D[(PostgreSQL + PostGIS)]
    D --> A[Análise determinística]
    A --> Q[Scientific review gate]
    Q --> P[Case / missão publicada]
    P --> API[REST API]
    API --> W[Web: Scientist + Explorer]
    API --> U[Unity: Lunar Mission]
    P --> E[Pacote factual opcional para IA]
```

## 2. Limite do MVP

| Incluído | Explicitamente fora do MVP |
| --- | --- |
| Angola; Cunene, Huíla e Namibe como regiões iniciais | Processamento global contínuo |
| Uma missão/caso publicado e uma investigação em revisão | Várias missões, multiplayer, economia/crafting |
| Temperatura, precipitação, humidade do solo e NDVI | Previsões operacionais/determinísticas |
| Séries mensais agregadas por província/região de estudo | Servir raster bruto ou pixel a pixel ao cliente |
| Progresso do jogador e decisões de simulação | Perfis infantis com dados pessoais desnecessários |
| Fonte, versão, qualidade, método e limitações em cada resultado | LLM como fonte de cálculos ou evidência |

**Unidade analítica do MVP:** `região × mês × variável × versão de processamento`. Todos os gráficos e cálculos multi-variável partem desta unidade. Isto evita comparar resoluções espaciais e períodos incompatíveis.

## 3. Decisões técnicas recomendadas

| Camada | Escolha MVP | Motivo |
| --- | --- | --- |
| API | Python 3.12 + FastAPI + Pydantic | Forte ecossistema científico, contratos OpenAPI automáticos |
| Processamento | workers Python (xarray, rasterio/rioxarray, geopandas, pandas, scipy/statsmodels) | Leitura de NetCDF/HDF/GeoTIFF e estatística reprodutível |
| Base transacional/analítica | PostgreSQL 16 + PostGIS + TimescaleDB opcional | Geometrias, relações e séries agregadas no mesmo sistema |
| Ficheiros brutos e derivados | bucket S3 compatível (MinIO local; S3/R2 em cloud) | Dados pesados fora da BD, com checksum e URI preservados |
| Filas/jobs | Celery ou Dramatiq + Redis | Aquisição e análise não bloqueiam a API |
| Deploy | Docker Compose para hackathon; API, worker, PostgreSQL/PostGIS, Redis e MinIO | Arranque demonstrável com uma só configuração |
| Observabilidade | logs JSON, Sentry opcional, `/health` e tabela de execuções | Diagnóstico e rastreabilidade |

Não adoptar microserviços no hackathon. Um **monólito modular com worker separado** é suficiente e muito mais fácil de demonstrar e manter.

## 4. Fontes e estratégia de aquisição

| Variável | Produto de partida | Aquisição backend | Normalização MVP | Risco/decisão |
| --- | --- | --- | --- | --- |
| Temperatura | NASA POWER, mensal | chamada por região/ponto representativo ou endpoint regional | °C, média mensal | validar qual parâmetro representa temperatura para a pergunta científica |
| Precipitação | GPM IMERG Final V07, mensal | download/OPeNDAP autenticado e recorte para geometria | mm/mês, média ponderada por área ou acumulado espacial documentado | usar Final para a investigação histórica; não misturar com Early/Late |
| Humidade do solo | SMAP L3 Enhanced | Earthdata autenticado, QA antes da agregação | unidade oficial do produto, média mensal de pixels válidos | começa em 2015; análise conjunta fica limitada a 2015+ |
| Vegetação | MODIS MOD13Q1 V6.1 | Earthdata autenticado, mosaic/recorte e máscara QA | NDVI mensal, média de observações válidas | não tratar pixels contaminados por nuvem/QA como observações |
| Contexto administrativo | limites provinciais com licença e versão registadas | importação manual versionada | EPSG:4326 + geometria validada | fonte e licença também aparecem na proveniência |

NASA POWER oferece séries temporais em escalas mensal, diária, horária e climatológica; os seus endpoints suportam Point e, para escalas não horárias, Regional. IMERG Final V07 é adequado à análise histórica, com cobertura desde janeiro de 1998, resolução de 0,1° e produto mensal; tem maior latência, o que não afecta o caso histórico. [POWER Temporal APIs](https://power.larc.nasa.gov/docs/services/api/temporal/) e [diretório NASA GPM/IMERG](https://gpm.nasa.gov/data/directory).

### Credenciais e segredos

- Credenciais Earthdata ficam só no worker, injectadas por variáveis de ambiente/secret store (`EARTHDATA_USERNAME`, `EARTHDATA_PASSWORD` ou token aprovado); nunca no frontend, repositório, logs ou respostas da API.
- URLs assinadas para ficheiros internos expiram; o frontend recebe somente assets derivados necessários (por exemplo, uma imagem/tiles aprovados), não os ficheiros de origem autenticados.
- O job falha de forma explícita se a autenticação, cobertura, checksum ou validação de esquema falhar; não cria valores `0` como substituição silenciosa.

## 5. Fluxo de dados e gates científicos

```mermaid
sequenceDiagram
    participant O as Orquestrador
    participant W as Worker
    participant S as Fonte NASA
    participant B as Object storage
    participant DB as PostGIS
    participant R as Revisor científico

    O->>W: criar run(dataset, região, período)
    W->>S: adquirir dados + metadados
    W->>B: guardar raw imutável + checksum
    W->>W: validar schema, unidades, QA, cobertura
    W->>DB: gravar observações mensais e proveniência
    W->>W: baseline, anomalia, tendência, lags
    W->>DB: gravar resultados/versionamento
    R->>DB: aprovar, restringir ou rejeitar caso
    DB-->>O: só caso aprovado fica publicável
```

1. **Discover** — guardar a configuração exacta do pedido (dataset, URL, versão, parâmetros, período e região).
2. **Acquire** — descarregar uma cópia imutável, calcular `sha256`, e guardar resposta HTTP/erro e timestamp.
3. **Validate** — confirmar CRS, unidades, intervalos físicos plausíveis, percentagem de pixels/observações válidos, cobertura temporal e flags QA.
4. **Harmonize** — recortar pela geometria versionada, aplicar máscara QA, agregar para mês e região e registrar a regra de agregação.
5. **Analyse** — criar baseline/climatologia, anomalias, tendência e relações com lags. Resultados são funções puras de `analysis_version + input_run_ids`.
6. **Review** — estado humano obrigatório antes de `published`: `draft → under_review → approved | restricted | rejected → published`.
7. **Serve** — endpoints públicos apenas leem versões publicadas. Os resultados em revisão ficam isolados por RBAC.

### Métodos mínimos versionados

- `monthly_aggregation_v1`: calendar month; média ponderada por área para variáveis contínuas, soma temporal quando a unidade for acumulação.
- `climatology_v1`: média e desvio-padrão por mês-calendário num baseline declarado. O baseline da análise multivariável deve respeitar a intersecção temporal; sugerido: 2015–presente para o conjunto das quatro variáveis, se a cobertura/qualidade confirmar.
- `anomaly_v1`: `valor - média_climatológica_do_mês`; disponibilizar anomalia padronizada apenas quando o desvio-padrão for válido.
- `trend_v1`: Theil–Sen slope e Mann–Kendall (slope, p-value, n, período), com limiar de significância configurável e sempre exposto ao cliente.
- `lag_correlation_v1`: Pearson e Spearman para lags pré-definidos (por exemplo, -6…+6 meses); guardar `n`, intervalo, p-value e nota de que associação não prova causalidade.

## 6. Modelo de dados

```mermaid
erDiagram
    REGION ||--o{ REGION_VERSION : has
    DATASET ||--o{ INGESTION_RUN : uses
    INGESTION_RUN ||--o{ SOURCE_ASSET : produces
    REGION_VERSION ||--o{ OBSERVATION : scopes
    DATASET ||--o{ OBSERVATION : measures
    ANALYSIS_RUN ||--o{ ANALYSIS_RESULT : produces
    OBSERVATION }o--|| INGESTION_RUN : derived_from
    CASE_STUDY ||--o{ CASE_EVIDENCE : cites
    ANALYSIS_RESULT ||--o{ CASE_EVIDENCE : supports
    CASE_STUDY ||--o{ MISSION : powers
    MISSION ||--o{ SCENARIO : contains
    USER ||--o{ MISSION_PROGRESS : plays
    MISSION ||--o{ MISSION_PROGRESS : tracks
```

### Tabelas essenciais

| Tabela | Campos-chave | Função |
| --- | --- | --- |
| `regions` / `region_versions` | `id`, `code`, `name_pt`, `geometry`, `source`, `version`, `valid_from` | Angola e províncias; geometria nunca é alterada em silêncio |
| `datasets` | `id`, `provider`, `product`, `product_version`, `variable`, `unit`, `license_url`, `citation` | catálogo de fontes, não strings soltas no código |
| `ingestion_runs` | `id`, `dataset_id`, `region_version_id`, `period_start/end`, `status`, `config_json`, `code_sha`, `started/finished_at` | reprodutibilidade operacional |
| `source_assets` | `id`, `run_id`, `uri`, `sha256`, `content_type`, `source_url`, `source_timestamp`, `metadata_json` | raw imutável e prova da origem |
| `observations_monthly` | `dataset_id`, `region_version_id`, `month`, `value`, `unit`, `valid_fraction`, `quality_status`, `run_id` | série canónica; índice único `(dataset, region_version, month, run_id)` |
| `analysis_runs` / `analysis_results` | `analysis_version`, `input_fingerprint`, `method`, `parameters_json`, `result_json`, `status` | métricas e testes, sem sobrescrever resultados anteriores |
| `case_studies` | `slug`, `status`, `region_version_ids`, `period`, `scientific_summary`, `limitations`, `published_at` | candidato ou investigação aprovada |
| `case_evidence` | `case_id`, `analysis_result_id`, `claim_type`, `claim_text`, `strength`, `review_note` | cada afirmação tem evidência e limite explícitos |
| `missions` / `scenarios` | `case_id`, `version`, `content_json`, `rules_json`, `locale`, `status` | conteúdo educativo e lógica explicável, versionados |
| `users` / `mission_progress` | `id`, `role`, `mission_id`, `state_json`, `decision`, `completed_at` | autenticação mínima e estado de jogo |
| `audit_events` | `actor`, `action`, `entity_type/id`, `before/after`, `at` | publicação, revisão e administração auditáveis |

`result_json` inclui sempre: valor, unidade, método/versão, período, tamanho amostral, qualidade/cobertura, limitações e IDs dos inputs. Nunca guardar apenas um número sem contexto.

## 7. Contrato da API REST (`/api/v1`)

Todos os payloads usam ISO-8601/UTC, datas mensais como `YYYY-MM-01`, unidades explícitas e `case_version`. A API devolve `404` para recursos não publicados e `422` para filtros inválidos.

| Método e rota | Consumidor | Resposta/responsabilidade |
| --- | --- | --- |
| `GET /health` | deploy | saúde de API, BD e versão de build; sem segredos |
| `GET /regions?country=AO` | todos | regiões publicadas e geometria simplificada |
| `GET /datasets` | Scientist | catálogo, unidades, cobertura, citação e limitações |
| `GET /cases` | Explorer/Unity | lista de casos publicados; no MVP retorna um |
| `GET /cases/{slug}` | todos | resumo, status científico, evidências, limitações e versões |
| `GET /cases/{slug}/timeseries?variable=precipitation&region=CUN&from=2015-01&to=2020-12` | Scientist | observações agregadas + qualidade + proveniência |
| `GET /cases/{slug}/analysis` | Scientist | anomalias, tendências, lags e metodologia; filtros por região/variável |
| `GET /cases/{slug}/map-layers` | Scientist | metadados e URL de imagem/tiles derivados; não raw NASA |
| `GET /missions/{missionId}` | Explorer/Unity | passos, pistas, escolhas, regras de desbloqueio e referências factuais |
| `POST /missions/{missionId}/sessions` | Explorer/Unity | inicia sessão anónima autenticada ou associada a utilizador |
| `PATCH /mission-sessions/{id}` | Explorer/Unity | checkpoint, decisão e progresso validados pelo estado da missão |
| `POST /mission-sessions/{id}/simulate` | Explorer/Unity | aplica regras declarativas de cenário; devolve resultado e explicação factual |
| `GET /me/progress` | utilizador | retoma de missões do próprio utilizador |
| `POST /admin/ingestions` | admin | agenda run, nunca executa síncrono |
| `GET /admin/ingestions/{id}` | admin | estado, métricas, erros sanitizados e assets |
| `POST /admin/analyses` | scientist/admin | cria análise a partir de inputs explícitos |
| `POST /admin/cases/{id}/review` | reviewer | aprova/restringe/rejeita; cria evento de auditoria |
| `POST /admin/cases/{id}/publish` | admin | publica apenas caso aprovado com evidência obrigatória |

### Exemplo: série temporal

```json
{
  "case_slug": "southern-angola-drought-2018-2019",
  "case_version": "1.0.0",
  "region": {"code": "AO-CNN", "name": "Cunene", "geometry_version": "gadm-4.1"},
  "variable": {"key": "precipitation", "unit": "mm/month", "dataset": "GPM_3IMERGM_07"},
  "points": [{"month": "2019-02-01", "value": 18.4, "valid_fraction": 1.0, "quality": "passed"}],
  "provenance": {"ingestion_run_id": "...", "aggregation": "monthly_aggregation_v1", "source_asset_sha256": "..."},
  "limitations": ["Satellite estimate; not a ground-station measurement."]
}
```

Valores no exemplo são meramente ilustrativos; fixtures têm obrigatoriamente `data_status: "mock"`. Uma resposta NASA real usa `data_status: "observed"`; resultados calculados usam `data_status: "derived"`.

## 8. Missão e simulação segura

A simulação é um conjunto de regras versionadas, não um modelo que afirma prever o futuro. Cada output liga-se a um `scenario_id`, uma escolha e às evidências do caso.

```json
{
  "scenario_id": "water-planning-v1",
  "preconditions": ["mission_step=diagnosis_complete"],
  "choices": ["monitor", "prioritize-water", "ignore-alert"],
  "outcomes": {
    "prioritize-water": {"learning_effect": "...", "certainty": "educational conditional"}
  },
  "disclaimer": "Resultado educativo condicional; não é uma previsão."
}
```

O backend valida que a escolha existe e que o passo anterior foi concluído. Não aceita do cliente `score`, `unlocked_step` ou resultado de simulação como fonte de verdade.

## 9. Segurança, privacidade e qualidade

- Autenticação: JWT curto + refresh token seguro para contas; sessões anónimas com UUID aleatório para a demo. `viewer`, `student`, `scientist`, `reviewer` e `admin` são papéis mínimos.
- Princípio de dados mínimos: não pedir nome, data de nascimento, localização precisa ou dados sensíveis a estudantes para jogar. Explicar retenção e permitir apagar a conta/progresso.
- CORS limitado aos domínios do web app/Unity configurados; rate limit nas rotas públicas; validação Pydantic de input; queries parametrizadas; logs sem tokens/segredos.
- Backups diários de Postgres e versionamento do bucket. Raw assets não são apagados por reprocessamento; uma nova execução cria nova versão.
- Métricas mínimas: taxa de runs bem-sucedidos, tempo de aquisição/processamento, percentagem de cobertura válida, erros por fonte, latência de API e contagem de casos publicados.
- Mensagens de erro ao público são seguras; detalhes técnicos ficam em logs e admin RBAC.

## 10. Estrutura de código sugerida

```text
backend/
  app/
    api/v1/                 # routers e schemas HTTP
    core/                   # settings, auth, logging, errors
    db/                     # models, migrations, repositories
    domains/
      catalog/ regions/ observations/ analysis/ cases/ missions/ progress/
    services/               # regras de negócio e publicação
    workers/
      connectors/           # power.py, imerg.py, smap.py, modis.py
      pipelines/            # ingest, validate, aggregate, analyse
      tasks.py
    scientific/             # funções puras, versionadas e testáveis
  tests/
    unit/ integration/ contract/ scientific/
  docker-compose.yml
  alembic.ini
```

Separar `scientific/` de HTTP e da BD permite executar as mesmas funções num notebook de validação, num worker e em testes com fixtures conhecidas.

## 11. Ordem real de implementação

### Fase A — prova científica antes do produto

1. Criar o ambiente Python e um notebook reprodutível com `data/raw`, `data/interim`, `data/processed` ignorados pelo Git.
2. Importar limites de Cunene, Huíla e Namibe e fixar a versão da geometria.
3. Implementar primeiro POWER e IMERG, executar uma pequena janela (2015–2020), guardar metadados/QA e conferir unidades manualmente.
4. Adicionar SMAP e MODIS; normalizar cada série para mês e região, com testes de cobertura.
5. Produzir gráficos e uma tabela de anomalias, tendências e lags. Classificar o candidato 2018/19 como suportado, restringido, inconclusivo ou rejeitado.
6. Só após revisão humana, criar o primeiro `case_study` aprovado e seus claims/evidências.

**Critério de saída:** um comando reproduz os resultados e cada ponto do gráfico chega a um ficheiro/raw asset, dataset, região, regra de agregação e versão de código.

### Fase B — backend demonstrável

1. Inicializar FastAPI, PostGIS, Alembic, Redis/worker e health check.
2. Criar o catálogo, regiões, ingestion runs, observações e endpoints read-only de Scientist.
3. Implementar `case_studies`, revisão/publicação e endpoints públicos do caso.
4. Entregar o contrato de missão/sessão/simulação ao frontend e Unity, começando com fixtures marcadas `mock` se o gate científico ainda estiver pendente.
5. Implementar autenticação/progresso apenas se houver tempo; não bloquear a demo científica por login.

### Fase C — endurecimento da demo

1. Testes unitários para unidades, QA, baseline, tendências, lags e regras de cenário.
2. Testes de integração para ingestão com resposta gravada e API + PostGIS.
3. Testes de contrato OpenAPI para web e Unity; dados reais e mock não podem partilhar o mesmo `data_status`.
4. Executar uma re-ingestão limpa e testar a demo offline com snapshot local aprovado.
5. Preparar página de metodologia/limitações servida pelo próprio backend.

## 12. Riscos que o backend deve impedir

| Risco | Defesa no desenho |
| --- | --- |
| Falar de seca como facto antes da validação | estado de caso e `data_status`; publicação depende de review |
| Misturar períodos incompatíveis | análise declara período comum e falha se inputs não cumprem cobertura |
| Confundir correlação com causa | endpoint devolve método, lag, `n`, p-value e limitação obrigatória |
| Dados NASA inacessíveis durante demo | snapshot pré-processado com proveniência e modo offline explícito |
| Reprocessamento muda gráficos sem explicação | runs/assets/analysis versionados e imutáveis |
| API lenta por GIS/raster | pré-agregação mensal; API lê Postgres/asset derivado, nunca processa raster on-demand |
| Mock aparecer como NASA observado | campo obrigatório e testes de contrato para `mock/observed/derived` |

## 13. Definition of Done do backend para o hackathon

- [ ] Uma região/caso científico aprovado, ou explicitamente marcado como inconclusivo — nunca uma conclusão inventada.
- [ ] Quatro séries mensais por região, com unidades, cobertura, QA e proveniência consultáveis.
- [ ] Anomalia, tendência e lag calculados de forma reprodutível e testada.
- [ ] Um endpoint Scientist serve método, fontes e limitações além dos dados.
- [ ] Um endpoint Mission serve uma missão completa e uma simulação educativa explicável.
- [ ] Unity e Web consomem a mesma versão publicada do caso.
- [ ] Credenciais Earthdata nunca chegam ao cliente ou Git.
- [ ] Docker Compose sobe a demo e o modo snapshot permite demonstrá-la sem depender de NASA ao vivo.

## 14. Decisões a fechar pela equipa antes de codificar integrações finais

1. Produto/parâmetro exacto de temperatura no POWER e se a representação regional será endpoint Regional ou composição de pontos.
2. Fonte licenciada e versão dos limites administrativos de Angola.
3. Baseline climático oficial para o primeiro caso, depois de confirmar cobertura e QA comum.
4. Mecanismo de autenticação Earthdata aprovado e local seguro para os secrets.
5. Critérios de revisão: quem pode marcar uma evidência como `approved` e quais limiares/metodologia tornam o caso publicável.
6. Se a demo terá login ou apenas sessão anónima; a recomendação é sessão anónima primeiro.

