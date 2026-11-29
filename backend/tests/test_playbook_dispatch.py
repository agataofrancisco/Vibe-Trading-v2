from __future__ import annotations

from datetime import datetime

import pytest

from backend.agents.base import AgentContext, BaseAgent, ProposalValidationError, build_proposal
from backend.agents.snapshot import MarketSnapshot
from backend.domain.agent_models import AgentFeatures
from backend.domain.models import EngineConfig
from backend.strategies.playbooks import require_registered_playbook


class ContractAgent(BaseAgent):
    key = "scalper"
    timeframes = ("M15",)

    def __init__(self, strategy_id="scalper_price_action", version="1.0.0"):
        super().__init__()
        self.strategy_id = strategy_id
        self.version = version

    def analyze(self, context):
        return build_proposal(
            agent=self.key, symbol=context.symbol, timeframe="M15", direction="long",
            entry=100.0, stop_loss=99.0, take_profit=102.0,
            confidence=1.0, quality_score=100.0, features=AgentFeatures(),
            bar_timestamp=datetime(2026, 1, 1), strategy_id=self.strategy_id,
            strategy_version=self.version,
        )


def _context():
    return AgentContext(
        symbol="EURUSD", snapshot=MarketSnapshot(symbol="EURUSD"),
        config=EngineConfig(
            agent_enabled={"scalper": True}, agent_min_quality={"scalper": 0.0},
            agent_min_confidence={"scalper": 0.0},
        ),
        now=datetime(2026, 1, 1),
    )


@pytest.mark.parametrize(
    "strategy_id",
    [
        "scalper_price_action", "day_trader", "swing", "ict_po3",
        "trend_pullback", "breakout", "mean_reversion",
    ],
)
def test_runtime_catalogue_contains_versioned_playbook(strategy_id):
    assert require_registered_playbook(strategy_id, "1.0.0").strategy_id == strategy_id


def test_real_agent_boundary_dispatches_only_registered_version():
    proposal = ContractAgent().propose(_context())

    assert proposal is not None
    assert proposal.strategy_id == "scalper_price_action"


def test_missing_or_wrong_playbook_fails_closed():
    with pytest.raises(ProposalValidationError, match="PLAYBOOK_CONTRACT_MISSING"):
        ContractAgent("unknown").propose(_context())
    with pytest.raises(ProposalValidationError, match="PLAYBOOK_VERSION_MISMATCH"):
        ContractAgent(version="2.0.0").propose(_context())
