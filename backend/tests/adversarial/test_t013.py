"""T013: Account change during inference — candidate invalidated (ACCOUNT_CHANGED).

NOT_RUN: there is no account-binding check between proposal formation and
dispatch in the codebase yet (no ACCOUNT_CHANGED path in backend/services or
backend/agents). This test must stay skipped — never a constant assertion —
until that guard exists (change harden-ctrader-execution, "Account binding at
dispatch"). A skip is recorded by the evidence registry as NOT_RUN.
"""

from __future__ import annotations

import pytest


@pytest.mark.skip(reason="NOT_RUN: account binding at dispatch is not implemented")
def test_t013_account_changed_invalidates_candidate():
    raise AssertionError("implement against the real dispatch guard")
