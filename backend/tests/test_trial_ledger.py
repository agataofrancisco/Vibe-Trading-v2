"""Trial ledger: completeness by construction, families, single-use holdout (trial-ledger)."""

from __future__ import annotations

from datetime import datetime, timedelta

import numpy as np
import pandas as pd
import pytest

from backend.core.clock import FrozenClock
from backend.core.market_data_gateway import FutureDataAccessError, MarketDataGateway
from backend.research.family_report import family_report
from backend.research.trial_ledger import (
    Candidate,
    FamilyStateError,
    HoldoutViolationError,
    LedgerUnavailableError,
    TrialLedger,
    TrialOutcome,
    TrialWindow,
    evaluate_candidate,
)

T0 = datetime(2026, 10, 1)
DATA = {
    "XAUUSD": {
        "M15": pd.DataFrame(
            {"open": [1.0, 2.0], "high": [1.5, 2.5], "low": [0.5, 1.5], "close": [1.2, 2.2]},
            index=pd.DatetimeIndex([T0, T0 + timedelta(minutes=15)]),
        )
    }
}


def _outcome(seed: int, mean: float = 0.0, n: int = 120) -> TrialOutcome:  # 40 days of trades
    rng = np.random.default_rng(seed)
    returns = list(rng.normal(mean, 1.0, n))
    closed = [T0 + timedelta(hours=8 * i) for i in range(n)]
    metrics = {"trades": n, "expectancy_r": float(np.mean(returns))}
    return TrialOutcome(metrics=metrics, trade_returns=returns, trade_closed_at=closed)


def _run(seed: int, mean: float = 0.0):
    return lambda data: _outcome(seed, mean)


@pytest.fixture
def ledger(tmp_path) -> TrialLedger:
    return TrialLedger(tmp_path / "ledger")


def _eval(ledger, family, name, seed=0, role="design", mean=0.0, scenario="base", run=None):
    return evaluate_candidate(
        candidate=Candidate(name, {"param": name}),
        family_id=family,
        window=TrialWindow(role),
        data=DATA,
        run=run or _run(seed, mean),
        ledger=ledger,
        scenario=scenario,
        clock=FrozenClock(T0),
    )


def test_every_evaluation_is_recorded_before_returning(ledger):
    for i in range(5):
        record = _eval(ledger, "exploratory:breakout", f"v{i}", seed=i)
        assert record.status == "ok"
        assert len(ledger.trials("exploratory:breakout")) == i + 1
    report = family_report(ledger, "exploratory:breakout")
    assert report["n_trials"] == 5
    assert report["dsr"]["n_trials"] == 5  # N comes from the ledger, never from the caller


def test_record_carries_reproducibility_fields(ledger):
    record = _eval(ledger, "exploratory:x", "a")
    assert record.trial_id.startswith("TR-")
    assert record.data_hash and record.commit and record.candidate_hash
    assert record.window == {"role": "design", "start": None, "end": None}
    assert record.created_at == T0.isoformat()
    assert sum(record.daily_returns.values()) == pytest.approx(sum(record.trade_returns))


def test_unwritable_ledger_fails_closed(tmp_path):
    blocker = tmp_path / "not_a_dir"
    blocker.write_text("x", encoding="utf-8")
    with pytest.raises(LedgerUnavailableError):
        _eval(TrialLedger(blocker), "exploratory:x", "a")


def test_unregistered_family_is_refused(ledger):
    with pytest.raises(FamilyStateError, match="not registered"):
        _eval(ledger, "breakout_h1_thesis", "a")


def test_preregistration_must_precede_trials(ledger):
    ledger.register_family("thesis", "London breakout continuation on XAUUSD M15")
    _eval(ledger, "thesis", "a")
    with pytest.raises(FamilyStateError):
        ledger.register_family("thesis", "again")


def test_exploratory_family_is_never_promotion_eligible(ledger):
    _eval(ledger, "exploratory:x", "a")
    assert family_report(ledger, "exploratory:x")["promotion_eligible"] is False
    with pytest.raises(FamilyStateError):
        ledger.register_family("exploratory:x", "no")


def test_holdout_requires_frozen_family_and_declared_arm(ledger):
    ledger.register_family("thesis", "h")
    a = _eval(ledger, "thesis", "a", seed=1)
    _eval(ledger, "thesis", "b", seed=2)
    with pytest.raises(HoldoutViolationError, match="frozen"):
        _eval(ledger, "thesis", "a", role="holdout")

    ledger.freeze_family("thesis", [a.candidate_hash])
    with pytest.raises(HoldoutViolationError, match="not a frozen arm"):
        _eval(ledger, "thesis", "b", role="holdout")

    assert _eval(ledger, "thesis", "a", role="holdout").status == "ok"
    with pytest.raises(HoldoutViolationError, match="single-use"):
        _eval(ledger, "thesis", "a", role="holdout")
    # a cost-stress scenario of the same arm is a sensitivity check, not a new selection
    assert _eval(ledger, "thesis", "a", role="holdout", scenario="cost_x1.5").status == "ok"
    with pytest.raises(FamilyStateError, match="already frozen"):
        ledger.freeze_family("thesis", ["anything"])


def test_holdout_trials_do_not_count_toward_the_search(ledger):
    ledger.register_family("thesis", "h")
    a = _eval(ledger, "thesis", "a", seed=1)
    ledger.freeze_family("thesis", [a.candidate_hash])
    _eval(ledger, "thesis", "a", role="holdout", seed=9)
    report = family_report(ledger, "thesis")
    assert report["n_trials"] == 1 and len(report["holdout"]) == 1


def test_invalidated_family_cannot_touch_holdout(ledger):
    ledger.register_family("thesis", "h")
    a = _eval(ledger, "thesis", "a")
    ledger.freeze_family("thesis", [a.candidate_hash])
    ledger.invalidate_family("thesis", "holdout observed before freeze")
    with pytest.raises(HoldoutViolationError, match="invalidated"):
        _eval(ledger, "thesis", "a", role="holdout")
    assert family_report(ledger, "thesis")["promotion_eligible"] is False


def test_leaky_run_is_recorded_as_invalid_and_never_counted(ledger):
    clock = FrozenClock(T0 + timedelta(minutes=20))
    gateway = MarketDataGateway(clock, DATA)

    def leaky(data):
        gateway.bars_between("XAUUSD", "M15", T0, T0 + timedelta(days=1))  # tomorrow
        return _outcome(0, mean=5.0)

    with pytest.raises(FutureDataAccessError):
        _eval(ledger, "exploratory:x", "oracle", run=leaky)
    trials = ledger.trials("exploratory:x")
    assert [t.status for t in trials] == ["invalid_leakage"]
    report = family_report(ledger, "exploratory:x")
    assert report["n_trials"] == 0 and report["n_invalid_leakage"] == 1


def test_failed_run_is_recorded_as_error(ledger):
    def broken(data):
        raise ValueError("boom")

    with pytest.raises(ValueError):
        _eval(ledger, "exploratory:x", "a", run=broken)
    assert ledger.trials()[0].status == "error"
    assert family_report(ledger, "exploratory:x")["n_trials"] == 0


def test_search_of_noise_is_flagged_and_not_certified(ledger):
    for i in range(40):
        _eval(ledger, "exploratory:noise", f"v{i}", seed=100 + i)
    report = family_report(ledger, "exploratory:noise")
    assert report["n_trials"] == 40
    assert report["dsr_passed"] is False
    assert report["pbo"]["pbo"] is not None  # 40 candidates x 40 aligned days
    assert report["search_exhausted"] is True
