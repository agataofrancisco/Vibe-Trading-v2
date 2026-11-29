from __future__ import annotations

from datetime import datetime, timedelta

import pytest

from backend.agents.base import build_proposal
from backend.domain.agent_models import AgentFeatures
from backend.services.setup_lifecycle import (
    SetupLifecycleStore,
    SetupState,
    setup_identity_for_proposal,
)


def _proposal(bar: int):
    return build_proposal(
        agent="scalper", symbol="EURUSD", timeframe="M15", direction="long",
        entry=1.1, stop_loss=1.09, take_profit=1.12, confidence=0.9,
        quality_score=90.0, features=AgentFeatures(),
        strategy_id="trend_pullback", strategy_version="v1",
        bar_timestamp=datetime(2026, 1, 1) + timedelta(minutes=15 * bar),
    )


def test_same_setup_on_six_bars_has_one_identity_and_one_claim(tmp_path):
    store = SetupLifecycleStore(tmp_path / "setups.db")
    identities = [setup_identity_for_proposal(_proposal(bar)) for bar in range(6)]
    claims = [store.claim_signal(identity) for identity in identities]

    assert len(set(identities)) == 1
    assert [claim.accepted for claim in claims] == [True, False, False, False, False, False]
    assert all(claim.reason == "duplicate_active_setup" for claim in claims[1:])


def test_restart_uses_durable_setup_identity(tmp_path):
    path = tmp_path / "setups.db"
    identity = setup_identity_for_proposal(_proposal(0))
    assert SetupLifecycleStore(path).claim_signal(identity).accepted is True

    after_restart = SetupLifecycleStore(path).claim_signal(identity)

    assert after_restart.accepted is False
    assert after_restart.reason == "duplicate_active_setup"


def test_expiry_and_invalidation_are_terminal_and_idempotent(tmp_path):
    store = SetupLifecycleStore(tmp_path / "setups.db")
    identity = setup_identity_for_proposal(_proposal(0))
    now = datetime(2026, 1, 1)
    claim = store.claim_signal(identity, expires_at=now + timedelta(minutes=15), now=now)
    expired_observation = store.claim_signal(identity, now=now + timedelta(minutes=30))

    assert claim.accepted is True
    assert expired_observation.accepted is False
    assert store.get(identity)["state"] == SetupState.EXPIRED.value


def test_reentry_requires_terminal_prior_setup_and_versioned_rule(tmp_path):
    store = SetupLifecycleStore(tmp_path / "setups.db")
    identity = setup_identity_for_proposal(_proposal(0))
    claim = store.claim_signal(identity)

    assert store.authorize_reentry(identity, rule_version="reentry-v1").accepted is False
    store.transition(claim.setup_id, SetupState.INVALIDATED)
    with pytest.raises(ValueError, match="versioned rule"):
        store.authorize_reentry(identity, rule_version="")

    reentry = store.authorize_reentry(identity, rule_version="reentry-v1")

    assert reentry.accepted is True
    assert reentry.setup_id.endswith(":r1")
    assert reentry.reentry_sequence == 1


def test_illegal_lifecycle_transition_fails_closed(tmp_path):
    store = SetupLifecycleStore(tmp_path / "setups.db")
    claim = store.claim_signal(setup_identity_for_proposal(_proposal(0)))

    with pytest.raises(ValueError, match="Invalid setup transition"):
        store.transition(claim.setup_id, SetupState.CLOSED)


def test_full_pattern_setup_signal_intent_position_lifecycle(tmp_path):
    store = SetupLifecycleStore(tmp_path / "setups.db")
    identity = setup_identity_for_proposal(_proposal(0))
    pattern = store.observe_pattern(identity)
    store.promote_setup(pattern.setup_id, expires_at=datetime(2026, 1, 2))
    signal = store.claim_signal(identity, now=datetime(2026, 1, 1))
    store.transition(signal.setup_id, SetupState.INTENT)
    store.transition(signal.setup_id, SetupState.POSITION)
    store.transition(signal.setup_id, SetupState.CLOSED)

    assert pattern.state is SetupState.PATTERN
    assert signal.accepted is True
    assert store.get(signal.setup_id)["state"] == SetupState.CLOSED.value
