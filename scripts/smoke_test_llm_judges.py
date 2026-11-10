from __future__ import annotations

"""Non-trading smoke test for the two-model multi-agent judge stack.

Runs the deterministic scorer + OpenRouter Jev Decisions API + the optional
DeepSeek qualitative analyst on a synthetic proposal and prints the composed
hybrid verdict. It never places orders, never writes to the database, and
never sends prices to either model.

Usage:
    python scripts/smoke_test_llm_judges.py [--analyst]

Requires OPENROUTER_API_KEY (loaded from backend/.env if present).
"""

import argparse
import json
import os
import sys
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

# Keep module import side effects harmless (this harness never touches cTrader).
os.environ.setdefault("CTRADER_ACCOUNT_ID", "1")
os.environ.setdefault("CTRADER_HOST_TYPE", "demo")

_ENV_FILE = ROOT / "backend" / ".env"


def _load_env_file() -> None:
    if not _ENV_FILE.exists():
        return
    for line in _ENV_FILE.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        key = key.strip()
        value = value.strip()
        if key and os.environ.get(key) is None:
            os.environ[key] = value


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--analyst",
        action="store_true",
        help="Enable the DeepSeek qualitative analyst for this run.",
    )
    args = parser.parse_args()

    _load_env_file()

    if not os.getenv("OPENROUTER_API_KEY"):
        print("OPENROUTER_API_KEY is not configured. Aborting.")
        return 2

    from backend.agents.base import build_proposal
    from backend.agents.jev import JevContext, evaluate_proposal
    from backend.agents.jev_llm import JevClient
    from backend.agents.llm_analyst import AnalystClient, AnalystSettings
    from backend.domain.agent_models import AgentFeatures

    proposal = build_proposal(
        agent="scalper",
        symbol="XAUUSD",
        timeframe="M5",
        direction="long",
        entry=2400.0,
        stop_loss=2395.0,
        take_profit=2410.0,
        confidence=0.7,
        quality_score=70.0,
        features=AgentFeatures(atr=1.2, ema_trend=1.0),
        bar_timestamp=datetime(2026, 1, 5, 8, 0),
    )
    context = JevContext(
        regime="trending",
        regime_alignment=0.5,
        session_alignment=0.8,
        volatility_fit=0.8,
        spread_quality=0.8,
    )

    jev_client = JevClient()
    analyst_client = None
    if args.analyst:
        settings = AnalystSettings.from_env()
        if not settings.enabled:
            os.environ["AGENT_ANALYST_ENABLED"] = "1"
            settings = AnalystSettings.from_env()
        analyst_client = AnalystClient(settings)

    verdict = evaluate_proposal(
        proposal,
        context,
        mode="hybrid",
        llm_client=jev_client,
        analyst_client=analyst_client,
    )

    print(json.dumps(
        {
            "proposal_id": proposal.proposal_id,
            "proposal": {
                "symbol": proposal.symbol,
                "agent": proposal.agent,
                "timeframe": proposal.timeframe,
                "direction": proposal.direction,
                "quality_score": proposal.quality_score,
                "confidence": proposal.confidence,
            },
            "verdict": {
                "source": verdict.source,
                "probability": verdict.probability,
                "confidence": verdict.confidence,
                "recommendation": verdict.recommendation,
                "size_multiplier": verdict.size_multiplier,
                "conflict": verdict.conflict,
                "model": verdict.model,
                "jev_signals": {
                    key: verdict.signals[key]
                    for key in (
                        "accept_probability",
                        "choice_confidence",
                        "quality_probability",
                    )
                    if key in verdict.signals
                },
                "analyst": (
                    verdict.analyst.model_dump(mode="json", exclude={"usage"})
                    if verdict.analyst is not None
                    else None
                ),
            },
            "reasons": verdict.reasons,
        },
        indent=2,
        ensure_ascii=False,
        default=str,
    ))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())