"""Small, dependency-free settings surface for the vertical slice."""
from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

try:
    from dotenv import load_dotenv
except ImportError:  # pragma: no cover - requirements install provides it
    load_dotenv = None


if load_dotenv is not None:
    load_dotenv(Path(__file__).resolve().parents[2] / ".env")


@dataclass(frozen=True)
class Settings:
    app_version: str
    cors_origins: list[str]
    openrouter_api_key: str | None
    openrouter_model: str
    openrouter_base_url: str
    openrouter_timeout_seconds: float
    app_url: str
    app_name: str

    @property
    def openrouter_enabled(self) -> bool:
        return bool(self.openrouter_api_key and self.openrouter_model)


def get_settings() -> Settings:
    raw_origins = os.getenv("LUNAR_EYES_CORS_ORIGINS", "http://localhost:5173")
    origins = [origin.strip() for origin in raw_origins.split(",") if origin.strip()]
    return Settings(
        app_version=os.getenv("LUNAR_EYES_VERSION", "0.1.0"),
        cors_origins=origins,
        openrouter_api_key=os.getenv("OPENROUTER_API_KEY"),
        openrouter_model=os.getenv("OPENROUTER_MODEL", "openai/gpt-4o-mini"),
        openrouter_base_url=os.getenv("OPENROUTER_BASE_URL", "https://openrouter.ai/api/v1"),
        openrouter_timeout_seconds=float(os.getenv("OPENROUTER_TIMEOUT_SECONDS", "30")),
        app_url=os.getenv("LUNAR_EYES_APP_URL", "http://localhost:5173"),
        app_name=os.getenv("LUNAR_EYES_APP_NAME", "Lunar Eyes"),
    )
