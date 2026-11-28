"""Strategy Studio backtests and optimizer grids are recorded in the trial ledger (trial-ledger)."""

from __future__ import annotations

from backend.research.trial_ledger import TrialLedger
from backend.services import studio_backtests
from backend.tests.test_validation_methodology import PARAMETERIZED_SOURCE, _frame

FAMILY = "exploratory:studio:direction_test:test:m5"


def _patch_data(monkeypatch, n: int = 200):
    prices = [100.0 + 0.1 * i for i in range(n)]

    def fake_fetch_data(symbol: str, timeframe: str, num_bars: int):
        return _frame(prices).copy(), 100.0

    monkeypatch.setattr(studio_backtests.data_fetcher, "fetch_data", fake_fetch_data)


def test_optimizer_records_every_grid_combination(monkeypatch):
    _patch_data(monkeypatch)
    result = studio_backtests.optimize_strategy_source(
        source=PARAMETERIZED_SOURCE,
        strategy="direction_test",
        symbol="TEST",
        timeframe="M5",
        num_bars=200,
        param_grid={"direction": [1, -1, 0]},
    )
    trials = TrialLedger().trials(FAMILY)
    optimizer = [t for t in trials if t.origin == "optimizer"]
    assert len(optimizer) == 3  # one trial per combination, chosen or not
    # the final development and out-of-sample runs of the winner are trials too
    assert len(trials) == 5
    assert {t.window["role"] for t in trials} == {"design", "validation"}  # never "holdout" in the Studio

    bias = result["development_result"]["Selection Bias"]
    assert bias["Family"] == FAMILY
    assert bias["Trials In Family"] == 4  # design-window search: 3 combos + the winner's re-run
    assert bias["Promotion Eligible"] is False


def test_each_studio_run_counts_and_grows_the_search(monkeypatch):
    _patch_data(monkeypatch)
    sizes = []
    for direction in (1, -1):
        source = PARAMETERIZED_SOURCE.replace("direction: int = 1", f"direction: int = {direction}")
        result = studio_backtests.run_strategy_code_backtest(
            code=source, symbol="TEST", timeframe="M5", num_bars=200, strategy_name="direction_test"
        )
        sizes.append(result["Selection Bias"]["Trials In Family"])
    assert sizes == [1, 2]
    hashes = {t.candidate_hash for t in TrialLedger().trials(FAMILY)}
    assert len(hashes) == 2  # different source code => different candidate
