# Backend

FastAPI service for Lunar Eyes. The current vertical slice serves a **clearly
labelled synthetic fixture** for frontend/Unity integration; it does not serve
NASA observations or validate the Southern Angola drought candidate.

## Run locally

From this directory:

```powershell
python -m venv .venv
.venv\Scripts\Activate.ps1
pip install -r requirements.txt
uvicorn app.main:app --reload
```

To enable OpenRouter, copy `.env.example` to `.env` and set
`OPENROUTER_API_KEY` and `OPENROUTER_MODEL`. The `.env` file is ignored by Git.

The API is available at `http://localhost:8000/api/v1`; interactive OpenAPI
documentation is at `http://localhost:8000/docs`. The versioned OpenAPI YAML
document is [openapi.yaml](openapi.yaml), and is downloadable from
`http://localhost:8000/openapi.yaml`.

For the complete endpoint guide, see [API_ENDPOINTS.md](API_ENDPOINTS.md).

```powershell
pytest
```

## Configuration

- `LUNAR_EYES_VERSION` — build version, default `0.1.0`.
- `LUNAR_EYES_CORS_ORIGINS` — comma-separated permitted origins, default
  `http://localhost:5173`.
- `OPENROUTER_API_KEY` — optional server-only key. Never put this in the
  frontend, Git or an HTTP response.
- `OPENROUTER_MODEL` — configurable OpenRouter author/model slug, default
  `openai/gpt-4o-mini`.
- `OPENROUTER_BASE_URL`, `OPENROUTER_TIMEOUT_SECONDS`, `LUNAR_EYES_APP_URL` and
  `LUNAR_EYES_APP_NAME` configure the upstream request.

## Current endpoints

- `GET /api/v1/health`
- `GET /api/v1/missions`
- `GET /api/v1/missions/{mission_id}/observations`
- `GET /api/v1/missions/{mission_id}/analysis`
- `GET /api/v1/missions/{mission_id}/scenario`
- `POST /api/v1/missions/{mission_id}/explanation`

The fixture is stored in `app/fixtures/mission.v0.json`. Its `MOCK` labels,
candidate status and explicit missing values are deliberate contract safeguards.
Do not replace it with unreviewed or unproven data. Raw NASA processing remains
outside request handling and requires a separate scientific-data proposal.

The explanation endpoint is deliberately safe: it uses the structured fixture
as evidence and calls OpenRouter only when `OPENROUTER_API_KEY` is configured.
If the key is absent, the provider fails, structured output is invalid, or the
model references an unknown evidence ID, it returns the deterministic fallback.
It never calculates science or turns mock values into observations.
