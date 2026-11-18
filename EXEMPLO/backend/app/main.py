"""Lunar Eyes fixture-backed API entry point."""
from __future__ import annotations

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from fastapi.responses import FileResponse
from pathlib import Path
from starlette.exceptions import HTTPException as StarletteHTTPException

from app.api.v1.router import router as v1_router
from app.core.config import get_settings
from app.ai.openrouter import OpenRouterClient
from app.services.mission_data import DomainError, MissionRepository


def error_response(status_code: int, code: str, message: str) -> JSONResponse:
    return JSONResponse(status_code=status_code, content={"error": {"code": code, "message": message}})


def create_app() -> FastAPI:
    settings = get_settings()
    app = FastAPI(title="Lunar Eyes API", version=settings.app_version)
    app.state.settings = settings
    app.state.repository = MissionRepository()
    app.state.openrouter = OpenRouterClient(settings)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origins,
        allow_credentials=False,
        allow_methods=["GET"],
        allow_headers=["Accept", "Content-Type"],
    )

    @app.exception_handler(DomainError)
    async def handle_domain_error(_: Request, exc: DomainError) -> JSONResponse:
        return error_response(exc.status_code, exc.code, exc.message)

    @app.exception_handler(RequestValidationError)
    async def handle_validation_error(_: Request, __: RequestValidationError) -> JSONResponse:
        return error_response(422, "INVALID_QUERY", "Parâmetros de pedido inválidos.")

    @app.exception_handler(StarletteHTTPException)
    async def handle_http_error(_: Request, exc: StarletteHTTPException) -> JSONResponse:
        if exc.status_code == 404:
            return error_response(404, "NOT_FOUND", "Recurso não encontrado.")
        return error_response(exc.status_code, "HTTP_ERROR", "Pedido não pôde ser processado.")

    @app.exception_handler(Exception)
    async def handle_unexpected_error(_: Request, __: Exception) -> JSONResponse:
        return error_response(500, "INTERNAL_ERROR", "Erro interno do servidor.")

    app.include_router(v1_router, prefix="/api/v1")

    @app.get("/openapi.yaml", include_in_schema=False)
    async def openapi_yaml() -> FileResponse:
        """Download the reviewed, human-readable OpenAPI document."""
        return FileResponse(
            Path(__file__).resolve().parents[1] / "openapi.yaml",
            media_type="application/yaml",
            filename="lunar-eyes-openapi.yaml",
        )

    return app


app = create_app()
