"""Validated, read-only access to the deliberately synthetic mission fixture."""
from __future__ import annotations

import json
import re
from copy import deepcopy
from pathlib import Path
from typing import Any

from app.schemas.mission import (
    AnalysisResponse,
    Mission,
    ObservationSeriesResponse,
    ScenarioResponse,
)

MONTH_RE = re.compile(r"^\d{4}-(0[1-9]|1[0-2])$")
VARIABLES = {"temperature", "precipitation", "soil_moisture", "ndvi"}


class DomainError(Exception):
    def __init__(self, status_code: int, code: str, message: str) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.code = code
        self.message = message


def validate_month(value: str, field_name: str) -> str:
    if not MONTH_RE.fullmatch(value):
        raise DomainError(422, "INVALID_QUERY", f"{field_name} deve usar o formato YYYY-MM.")
    return value


def _model_validate(model: type[Any], value: Any) -> Any:
    # Supports Pydantic v1 and v2, keeping the starter requirements unpinned.
    validator = getattr(model, "model_validate", None)
    return validator(value) if validator else model.parse_obj(value)


class MissionRepository:
    """Loads once and validates fixture content before any request is served."""

    def __init__(self, fixture_path: Path | None = None) -> None:
        path = fixture_path or Path(__file__).resolve().parents[1] / "fixtures" / "mission.v0.json"
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise RuntimeError(f"Cannot load mission fixture: {path}") from exc

        self._mission = _model_validate(Mission, raw["mission"])
        if self._mission.status != "candidate":
            raise RuntimeError("Mock fixture mission must remain a candidate.")
        self._series: dict[tuple[str, str], ObservationSeriesResponse] = {}
        for item in raw["series"]:
            series = _model_validate(ObservationSeriesResponse, item)
            if "MOCK" not in series.source.version or not any("MOCK" in item.upper() for item in series.metadata.limitations):
                raise RuntimeError("Every fixture series must be visibly labelled MOCK.")
            self._series[(series.region, series.variable)] = series

        self._analyses: dict[str, AnalysisResponse] = {}
        for item in raw["analyses"]:
            analysis = _model_validate(AnalysisResponse, item)
            if not any("MOCK" in item.upper() for item in analysis.limitations):
                raise RuntimeError("Every fixture analysis must be visibly labelled MOCK.")
            self._analyses[analysis.region] = analysis

        self._scenarios: dict[tuple[str, str], ScenarioResponse] = {}
        for item in raw["scenarios"]:
            scenario = _model_validate(ScenarioResponse, item)
            if not any("MOCK" in item.upper() for item in scenario.limitations):
                raise RuntimeError("Every fixture scenario must be visibly labelled MOCK.")
            self._scenarios[(scenario.region, scenario.scenario_id)] = scenario

    def missions(self) -> list[Mission]:
        return [self._mission]

    def _assert_mission(self, mission_id: str) -> None:
        if mission_id != self._mission.id:
            raise DomainError(404, "MISSION_NOT_FOUND", "Missão desconhecida.")

    def _assert_region(self, region: str) -> None:
        if region not in self._mission.regions:
            raise DomainError(422, "INVALID_QUERY", "Região inválida.")

    def observations(
        self, mission_id: str, region: str, variable: str, start: str | None, end: str | None
    ) -> ObservationSeriesResponse:
        self._assert_mission(mission_id)
        self._assert_region(region)
        if variable not in VARIABLES:
            raise DomainError(422, "INVALID_QUERY", "Variável inválida.")
        if start is not None:
            validate_month(start, "start")
        if end is not None:
            validate_month(end, "end")
        if start is not None and end is not None and start > end:
            raise DomainError(422, "INVALID_QUERY", "start não pode ser posterior a end.")
        series = self._series.get((region, variable))
        if series is None:
            raise DomainError(404, "DATA_NOT_AVAILABLE", "Não há dados disponíveis para esta região e variável.")
        data = deepcopy(series.model_dump() if hasattr(series, "model_dump") else series.dict())
        data["observations"] = [
            point for point in data["observations"]
            if (start is None or point["month"] >= start) and (end is None or point["month"] <= end)
        ]
        return _model_validate(ObservationSeriesResponse, data)

    def analysis(self, mission_id: str, region: str) -> AnalysisResponse:
        self._assert_mission(mission_id)
        self._assert_region(region)
        return self._analyses[region]

    def evidence_packet(self, mission_id: str, region: str) -> dict[str, Any]:
        self._assert_mission(mission_id)
        self._assert_region(region)
        series = [
            (s.model_dump() if hasattr(s, "model_dump") else s.dict())
            for (candidate_region, _), s in self._series.items()
            if candidate_region == region
        ]
        return {"mission_id": mission_id, "region": region, "series": series}

    def scenario(self, mission_id: str, region: str, scenario_id: str) -> ScenarioResponse:
        self._assert_mission(mission_id)
        self._assert_region(region)
        scenario = self._scenarios.get((region, scenario_id))
        if scenario is None:
            raise DomainError(404, "SCENARIO_NOT_FOUND", "Cenário desconhecido.")
        return scenario
