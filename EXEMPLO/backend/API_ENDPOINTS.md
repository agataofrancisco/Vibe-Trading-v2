# Lunar Eyes — API Endpoints

API base local: `http://localhost:8000/api/v1`

Documentação interativa:

- Swagger UI: `http://localhost:8000/docs`
- OpenAPI JSON: `http://localhost:8000/openapi.json`
- OpenAPI YAML: `http://localhost:8000/openapi.yaml`
- Especificação: [`openapi.yaml`](openapi.yaml)

## Estado dos dados

O backend atual usa uma fixture sintética para a integração. Todo o conteúdo
científico está marcado como `MOCK` e a missão permanece `candidate`. Estes
dados não são observações NASA e não constituem conclusão científica.

Valores ausentes são `null`, nunca zero.

## Endpoints

### `GET /api/v1/health`

Verifica se a API está disponível.

Resposta `200`:

```json
{"status":"ok","version":"0.1.0"}
```

### `GET /api/v1/missions`

Lista as missões disponíveis para o cliente web ou Unity.

Resposta `200`:

```json
{
  "items": [{
    "id": "angola-southern-drought-candidate",
    "title": "Investigação climática no sul de Angola",
    "status": "candidate",
    "regions": ["Cunene", "Huíla", "Namibe"],
    "period": {"start": "2015-01", "end": "2025-12"}
  }]
}
```

`candidate` significa que a história ainda não foi validada cientificamente.

### `GET /api/v1/missions/{mission_id}/observations`

Obtém uma série mensal sintética. O endpoint filtra a fixture e não faz
scraping nem cálculo científico durante o pedido.

Parâmetros obrigatórios:

| Parâmetro | Local | Valores/exemplo |
| --- | --- | --- |
| `mission_id` | path | `angola-southern-drought-candidate` |
| `region` | query | `Cunene`, `Huíla`, `Namibe` |
| `variable` | query | `temperature`, `precipitation`, `soil_moisture`, `ndvi` |

Parâmetros opcionais `start` e `end` são meses inclusivos no formato `YYYY-MM`;
`start` não pode ser posterior a `end`.

Exemplo:

```http
GET /api/v1/missions/angola-southern-drought-candidate/observations?region=Cunene&variable=temperature&start=2019-01&end=2019-03
```

Resposta `200`:

```json
{
  "mission_id": "angola-southern-drought-candidate",
  "region": "Cunene",
  "variable": "temperature",
  "unit": "degC",
  "frequency": "monthly",
  "source": {"provider":"NASA POWER","product":"monthly/regional","parameter":"T2M","version":"MOCK-synthetic-v0"},
  "observations": [
    {"month":"2019-01","value":25.1,"quality":"unknown"},
    {"month":"2019-02","value":null,"quality":"missing"}
  ],
  "metadata": {"baseline":"not-yet-computed","limitations":["MOCK: valores sintéticos; não são observações da NASA."]}
}
```

Qualidade possível: `good`, `flagged`, `unknown`, `missing`.

### `GET /api/v1/missions/{mission_id}/analysis`

Obtém a análise provisória de uma região. No mock atual, campos estatísticos
que não foram calculados são `null` e `evidence_status` é `pending`.

Parâmetro: `region` (query), além de `mission_id` (path).

```http
GET /api/v1/missions/angola-southern-drought-candidate/analysis?region=Cunene
```

Resposta resumida:

```json
{
  "region":"Cunene",
  "period":{"start":"2015-01","end":"2025-12"},
  "variables":[{"variable":"temperature","unit":"degC","anomalies":[],"trend":{"method":"MOCK (sem cálculo real)","slope":null,"slope_unit":"degC/decade","p_value":null,"ci95":null},"sample_count":0,"missing_fraction":1.0}],
  "relationships":[],
  "evidence_status":"pending",
  "limitations":["MOCK: análise sintética para integração; não é um resultado científico."]
}
```

Uma relação, quando existir, inclui variáveis `x`/`y`, método, `lag_months`,
amostra, coeficiente, `p_value` e ressalva de que associação não implica
causalidade.

### `GET /api/v1/missions/{mission_id}/scenario`

Obtém um cenário educativo determinístico. Não é previsão operacional.

Parâmetros query: `region` e `scenario_id` (por exemplo `rain-minus-30`).

```http
GET /api/v1/missions/angola-southern-drought-candidate/scenario?region=Huíla&scenario_id=rain-minus-30
```

Resposta `200`:

```json
{
  "scenario_id":"rain-minus-30",
  "region":"Huíla",
  "title":"Chuva 30% abaixo do normal",
  "kind":"illustrative",
  "description":"Cenário educativo sintético.",
  "assumptions":["Precipitação sintética multiplicada por 0.7."],
  "limitations":["MOCK: cenário ilustrativo; não é previsão operacional."],
  "series":[{"variable":"ndvi","unit":"1","points":[{"month":"2026-01","value":0.35}]}]
}
```

### `POST /api/v1/missions/{mission_id}/explanation`

Gera uma explicação educativa grounded no pacote de evidências do backend.

Fluxo:

1. O backend constrói o pacote de evidências da região.
2. Com `OPENROUTER_API_KEY`, envia-o ao modelo definido por
   `OPENROUTER_MODEL`.
3. Solicita JSON estruturado e valida schema, IDs, valores, unidades e status.
4. Em falta de chave, timeout, erro upstream ou evidência inventada, usa o
   fallback determinístico.

Body:

```json
{"region":"Cunene","question":"O que mudou nesta região?","audience":"explorer"}
```

`audience` pode ser `explorer` ou `scientist`; `question` é opcional e tem
limite de 500 caracteres. A pergunta é contexto, nunca evidência.

Resposta `200` em fallback:

```json
{
  "explanation":"Esta é uma explicação educativa baseada apenas no pacote de evidências disponível...",
  "evidence":[{"id":"temperature:Cunene:2019-01","label":"temperature em 2019-01","value":25.1,"unit":"degC","status":"mock"}],
  "caveats":["MOCK: os valores são sintéticos e não são observações NASA.","Associação não implica causalidade; o modelo não calculou métricas."],
  "mode":"fallback",
  "provider":"deterministic-safe-fallback",
  "grounded":true
}
```

Com OpenRouter ativo, `mode` será `llm` e `provider` será o slug configurado.
As validações continuam a aplicar-se.

Configuração em `backend/.env`:

```env
OPENROUTER_API_KEY=sk-or-v1-...
OPENROUTER_MODEL=openai/gpt-4o-mini
OPENROUTER_BASE_URL=https://openrouter.ai/api/v1
OPENROUTER_TIMEOUT_SECONDS=30
```

A chave é server-side e nunca deve ser enviada pelo frontend.

## Erros

Todos os erros usam o envelope:

```json
{"error":{"code":"INVALID_QUERY","message":"Mensagem segura para o utilizador."}}
```

| HTTP | Código | Significado |
| --- | --- | --- |
| `404` | `MISSION_NOT_FOUND` | Missão desconhecida |
| `404` | `SCENARIO_NOT_FOUND` | Cenário desconhecido |
| `404` | `DATA_NOT_AVAILABLE` | Região/variável sem dados |
| `404` | `NOT_FOUND` | Rota desconhecida |
| `422` | `INVALID_QUERY` | Região, variável ou mês inválido |
| `500` | `INTERNAL_ERROR` | Erro interno sem detalhes técnicos |

## Arranque

```powershell
cd backend
pip install -r requirements.txt
Copy-Item .env.example .env
uvicorn app.main:app --reload
```

Testes:

```powershell
pytest
```
