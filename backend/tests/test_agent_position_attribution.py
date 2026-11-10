from __future__ import annotations

from backend.services.engine import engine
from backend.storage.repositories import open_paper_position


def test_multi_agent_position_retains_opening_agent_for_risk_limits() -> None:
    position = open_paper_position(
        symbol="EURUSD",
        timeframe="MULTI",
        strategy="multi_agent",
        agent="scalper",
        direction="long",
        quantity=0.01,
        entry_price=1.1,
        stop_loss=1.09,
        take_profit=1.12,
    )

    risks = engine._multi_agent_positions()
    assert position.agent == "scalper"
    assert len(risks) == 1
    assert risks[0].agent == "scalper"
