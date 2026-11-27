"""T017: Unknown execution costs — G3 verdict INSUFFICIENT_EVIDENCE.

NOT_RUN: the statistical protocol (Q11 "real broker costs confirmed") is not
implemented yet, so there is no component that can return
INSUFFICIENT_EVIDENCE for unconfirmed broker costs. Keep skipped — never a
constant assertion — until statistical-edge-protocol Q11 exists.
"""

from __future__ import annotations

import pytest


@pytest.mark.skip(reason="NOT_RUN: statistical-edge-protocol Q11 (real broker costs) not implemented")
def test_t017_unknown_costs_insufficient_evidence():
    raise AssertionError("implement against the real protocol evaluator")
