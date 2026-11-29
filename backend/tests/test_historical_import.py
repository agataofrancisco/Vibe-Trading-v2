"""Historical backtests become trials, so they count toward N (trial-ledger, "Historical trials imported")."""

from __future__ import annotations

import json
import math

import pytest

from backend.research.family_report import family_report
from backend.research.historical_import import import_history, two_point_sharpe
from backend.research.trial_ledger import TrialLedger

METRICS = {"trades": 7, "wins": 4, "losses": 3, "gross_profit_r": 9.8, "gross_loss_r": 3.0, "expectancy_r": 0.97}


def _write(path, name, results, **extra):
    payload = {"fetched_at": "2026-11-26T06:54:38+00:00", "agents": ["day_trader"], "primary_timeframe": "M15"}
    (path / name).write_text(json.dumps({**payload, **extra, "results": results}), encoding="utf-8")


def test_two_point_sharpe_matches_explicit_returns():
    wins, losses = [9.8 / 4] * 4, [-1.0] * 3
    values = wins + losses
    mean = sum(values) / 7
    std = math.sqrt(sum((v - mean) ** 2 for v in values) / 6)
    assert two_point_sharpe(METRICS) == pytest.approx(mean / std)
    assert two_point_sharpe({"trades": 1, "wins": 1, "losses": 0}) is None


def test_every_variant_counts_and_import_is_idempotent(tmp_path):
    sources = tmp_path / "research"
    sources.mkdir()
    for version in ("", "_v2", "_v3"):
        _write(
            sources,
            f"multi_agent_pipeline_day_trader_m15_patterns{version}.json",
            {s: {"symbol": s, "agents": ["day_trader"], "primary_timeframe": "M15", "metrics": METRICS}
             for s in ("XAUUSD", "EURUSD")},
        )
    _write(sources, "multi_agent_pipeline_day_trader_m15_broken.json", {"XAUUSD": {"error": "fetch failed"}})
    ledger = TrialLedger(tmp_path / "ledger")

    counts = import_history(ledger, sources)
    family = "exploratory:history:pipeline:day_trader:m15"
    assert counts == {family: 7}
    report = family_report(ledger, family)
    assert report["n_trials"] == 6  # the failed run is recorded but does not count
    assert report["dsr"]["basis"] == "estimate"
    assert report["dsr"]["n_trials"] == 6

    assert import_history(ledger, sources) == {}
    assert len(ledger.trials(family)) == 7


def test_repository_history_is_in_the_ledger():
    """The committed ledger already contains the docs/research runs."""
    from backend.research.trial_ledger import DEFAULT_LEDGER_DIR

    ledger = TrialLedger(DEFAULT_LEDGER_DIR)
    families = {t.family_id for t in ledger.trials() if t.origin == "manual"}
    assert "exploratory:history:pipeline:day_trader:m15" in families
    assert family_report(ledger, "exploratory:history:pipeline:day_trader:m15")["n_trials"] >= 29
