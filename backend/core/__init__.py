"""Pure building blocks shared by runtime and replay: time and causal data access.

Nothing in this package performs I/O. ``clock`` is the only module allowed to
read the wall clock (see ``backend/tests/test_wall_clock_guard.py``).
"""
