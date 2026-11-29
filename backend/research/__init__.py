"""Search-aware strategy research: trial ledger and selection-bias statistics.

Every strategy evaluation that produces performance metrics goes through
:func:`backend.research.trial_ledger.evaluate_candidate`, which records it in an
append-only ledger before returning. The number of recorded trials is what
deflates reported performance (Deflated Sharpe Ratio, PBO); it is never
declared by hand.
"""
