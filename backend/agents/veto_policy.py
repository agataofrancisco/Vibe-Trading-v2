"""Jev veto policy and Jev/DeepSeek divergence classification.

``absolute`` keeps the historical behaviour: any Jev ``reject`` vetoes.
``confidence_gated`` only lets a *confident* reject veto:

* reject_probability >= 0.70 -> reject        (veto_class ``reject``)
* 0.50 <= reject_p   <  0.70 -> abstain       (veto_class ``abstain``)
* reject_probability <  0.50 -> reduce x0.5   (veto_class ``override_low_confidence``)

Independently of the policy, a non-executable verdict whose DeepSeek analyst
approved with confidence >= 0.70 is classified ``manual_review``: it is still
not executed, but it is not counted as an invalid setup either.

The policy can only *relax* a veto down to a reduced size; it never raises a
verdict above ``reduce`` and never touches prices.  The Risk Gate keeps the
last word.
"""

from __future__ import annotations

from typing import Literal

from backend.domain.agent_models import JevVerdict

VetoPolicy = Literal["absolute", "confidence_gated"]
VETO_POLICIES: tuple[str, ...] = ("absolute", "confidence_gated")
REJECT_THRESHOLD = 0.70
ABSTAIN_THRESHOLD = 0.50
DIVERGENCE_CONFIDENCE = 0.70


def reject_probability(verdict: JevVerdict) -> float:
    """Jev's own reject probability; ``1 - probability`` without LLM signals."""

    value = verdict.signals.get("reject_probability")
    try:
        if value is not None:
            return max(0.0, min(1.0, float(value)))
    except (TypeError, ValueError):
        pass
    return max(0.0, min(1.0, 1.0 - float(verdict.probability)))


def _with(verdict: JevVerdict, veto_class: str, reason: str, **update: object) -> JevVerdict:
    return verdict.model_copy(
        update={
            **update,
            "reasons": [*verdict.reasons, reason],
            "signals": {**verdict.signals, "veto_class": veto_class},
        }
    )


def apply_veto_policy(verdict: JevVerdict, policy: str = "absolute") -> JevVerdict:
    if policy not in VETO_POLICIES:
        raise ValueError(f"Unsupported Jev veto policy {policy!r}.")
    if verdict.recommendation != "reject":
        return verdict

    p_reject = reject_probability(verdict)
    if policy == "absolute" or p_reject >= REJECT_THRESHOLD:
        classified = _with(verdict, "reject", f"veto_policy:{policy}:reject:p={p_reject:.2f}")
    elif p_reject >= ABSTAIN_THRESHOLD:
        classified = _with(verdict, "abstain", f"veto_policy:abstain:p={p_reject:.2f}")
    else:
        return _with(
            verdict,
            "override_low_confidence",
            f"veto_policy:veto_refused:p={p_reject:.2f}",
            recommendation="reduce",
            size_multiplier=0.5,
        )

    analyst = verdict.analyst
    if (
        analyst is not None
        and analyst.recommendation == "approve"
        and analyst.confidence >= DIVERGENCE_CONFIDENCE
    ):
        return _with(
            classified,
            "manual_review",
            f"divergence:jev_{classified.signals['veto_class']}_vs_analyst_approve",
        )
    return classified


__all__ = ["VETO_POLICIES", "VetoPolicy", "apply_veto_policy", "reject_probability"]
