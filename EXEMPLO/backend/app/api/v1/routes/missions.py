from fastapi import APIRouter, Request

from app.ai.explanation import ExplanationRequest, ExplanationResponse, build_fallback
from app.ai.openrouter import OpenRouterError
from app.schemas.mission import (
    AnalysisResponse,
    ErrorResponse,
    MissionListResponse,
    ObservationSeriesResponse,
    ScenarioResponse,
)

router = APIRouter(tags=["missions"])


@router.get("/missions", response_model=MissionListResponse)
def missions(request: Request) -> MissionListResponse:
    return MissionListResponse(items=request.app.state.repository.missions())


@router.get(
    "/missions/{mission_id}/observations",
    response_model=ObservationSeriesResponse,
    responses={404: {"model": ErrorResponse}, 422: {"model": ErrorResponse}},
)
def observations(
    request: Request,
    mission_id: str,
    region: str,
    variable: str,
    start: str | None = None,
    end: str | None = None,
) -> ObservationSeriesResponse:
    return request.app.state.repository.observations(mission_id, region, variable, start, end)


@router.get(
    "/missions/{mission_id}/analysis",
    response_model=AnalysisResponse,
    responses={404: {"model": ErrorResponse}, 422: {"model": ErrorResponse}},
)
def analysis(request: Request, mission_id: str, region: str) -> AnalysisResponse:
    return request.app.state.repository.analysis(mission_id, region)


@router.get(
    "/missions/{mission_id}/scenario",
    response_model=ScenarioResponse,
    responses={404: {"model": ErrorResponse}, 422: {"model": ErrorResponse}},
)
def scenario(request: Request, mission_id: str, region: str, scenario_id: str) -> ScenarioResponse:
    return request.app.state.repository.scenario(mission_id, region, scenario_id)


@router.post(
    "/missions/{mission_id}/explanation",
    response_model=ExplanationResponse,
    responses={404: {"model": ErrorResponse}, 422: {"model": ErrorResponse}},
)
async def explanation(request: Request, mission_id: str, payload: ExplanationRequest) -> ExplanationResponse:
    packet = request.app.state.repository.evidence_packet(mission_id, payload.region)
    try:
        return await request.app.state.openrouter.explain(packet, payload)
    except OpenRouterError:
        # Provider outage, missing key, unsupported schema or invalid output
        # must never break the mission or leak upstream details.
        return build_fallback(packet, payload)
