"""HTTP schemas intentionally aligned with frontend/src/api/schemas.ts."""
from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field


Variable = Literal["temperature", "precipitation", "soil_moisture", "ndvi"]
Quality = Literal["good", "flagged", "unknown", "missing"]


class ErrorDetail(BaseModel):
    code: str
    message: str


class ErrorResponse(BaseModel):
    error: ErrorDetail


class HealthResponse(BaseModel):
    status: str
    version: str


class Period(BaseModel):
    start: str
    end: str


class Mission(BaseModel):
    id: str
    title: str
    status: Literal["candidate", "validated"]
    regions: list[str] = Field(min_length=1)
    period: Period


class MissionListResponse(BaseModel):
    items: list[Mission]


class Source(BaseModel):
    provider: str
    product: str
    parameter: str
    version: str


class Observation(BaseModel):
    month: str
    value: float | None
    quality: Quality


class ObservationMetadata(BaseModel):
    baseline: str
    limitations: list[str]


class ObservationSeriesResponse(BaseModel):
    mission_id: str
    region: str
    variable: Variable
    unit: str
    frequency: Literal["monthly"]
    source: Source
    observations: list[Observation]
    metadata: ObservationMetadata


class Anomaly(BaseModel):
    month: str
    value: float | None


class Trend(BaseModel):
    method: str
    slope: float | None
    slope_unit: str
    p_value: float | None
    ci95: tuple[float, float] | None


class VariableSummary(BaseModel):
    variable: Variable
    unit: str
    anomalies: list[Anomaly]
    trend: Trend
    sample_count: int = Field(ge=0)
    missing_fraction: float = Field(ge=0, le=1)


class Relationship(BaseModel):
    x: Variable
    y: Variable
    method: str
    lag_months: int
    sample_count: int = Field(ge=0)
    coefficient: float | None
    p_value: float | None
    caveat: str


class AnalysisResponse(BaseModel):
    region: str
    period: Period
    variables: list[VariableSummary]
    relationships: list[Relationship]
    evidence_status: Literal["pending", "partial", "available"]
    limitations: list[str]


class ScenarioPoint(BaseModel):
    month: str
    value: float | None


class ScenarioSeries(BaseModel):
    variable: Variable
    unit: str
    points: list[ScenarioPoint]


class ScenarioResponse(BaseModel):
    scenario_id: str
    region: str
    title: str
    kind: Literal["illustrative"]
    description: str
    assumptions: list[str] = Field(min_length=1)
    limitations: list[str] = Field(min_length=1)
    series: list[ScenarioSeries]
