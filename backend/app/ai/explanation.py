"""Safe explanation service with a deterministic fallback.

The fallback is deliberately useful during the mock phase. A future LLM
adapter must consume the same EvidencePacket and return this response shape;
it must never calculate values or add citations outside the packet.
"""
from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field


class ExplanationRequest(BaseModel):
    region: str
    question: str | None = Field(default=None, max_length=500)
    audience: Literal["explorer", "scientist"] = "explorer"


class EvidenceReference(BaseModel):
    id: str
    label: str
    value: float | None
    unit: str
    status: Literal["mock", "observed", "derived"]


class ExplanationResponse(BaseModel):
    explanation: str
    evidence: list[EvidenceReference]
    caveats: list[str]
    mode: Literal["fallback", "llm"]
    provider: str
    grounded: bool


def build_fallback(packet: dict, request: ExplanationRequest) -> ExplanationResponse:
    """Create a safe explanation using only values already in the packet."""
    evidence: list[EvidenceReference] = []
    for series in packet["series"]:
        for point in series["observations"]:
            if point["value"] is None:
                continue
            evidence.append(
                EvidenceReference(
                    id=f"{series['variable']}:{packet['region']}:{point['month']}",
                    label=f"{series['variable']} em {point['month']}",
                    value=point["value"],
                    unit=series["unit"],
                    status="mock",
                )
            )
    evidence = evidence[:8]
    question_note = ""
    if request.question:
        question_note = " A pergunta recebida foi considerada como pedido de orientação, não como evidência."
    explanation = (
        f"Esta é uma explicação educativa para {packet['region']} baseada apenas no pacote de evidências disponível. "
        f"O pacote contém dados sintéticos ({len(evidence)} valores não nulos apresentados), portanto não permite concluir "
        f"que ocorreu uma seca real nem estabelecer causalidade.{question_note}"
    )
    if request.audience == "scientist":
        explanation += " Para uma interpretação científica, consulte a série, o método e as limitações antes de formular uma conclusão."
    return ExplanationResponse(
        explanation=explanation,
        evidence=evidence,
        caveats=[
            "MOCK: os valores são sintéticos e não são observações NASA.",
            "Associação não implica causalidade; o modelo não calculou métricas.",
            "A explicação não substitui revisão científica nem altera o estado candidate da missão.",
        ],
        mode="fallback",
        provider="deterministic-safe-fallback",
        grounded=True,
    )
