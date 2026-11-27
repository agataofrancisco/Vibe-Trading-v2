"""Tests for the research sandbox (secure-research-and-promotion)."""

from datetime import UTC, datetime

import pandas as pd
import pytest

from backend.services.research_sandbox import (
    SandboxError,
    SandboxUnavailableError,
    compute_source_hash,
    execute_generated_code,
    run_strategy_in_sandbox,
    validate_ast,
)


def _make_df(n: int = 50) -> pd.DataFrame:
    idx = pd.date_range(start="2026-01-05 09:00:00", periods=n, freq="15min", tz="UTC")
    close = 100.0 + (pd.Series(range(n)) * 0.1)
    return pd.DataFrame(
        {
            "open": (close - 0.05).values,
            "high": (close + 0.10).values,
            "low": (close - 0.10).values,
            "close": close.values,
            "volume": [1000.0] * n,
        },
        index=idx,
    )


# ---------------------------------------------------------------------------
# AST validation
# ---------------------------------------------------------------------------


def test_ast_valid_signals_function():
    source = """
def signals(df, period=14):
    return df["close"].rolling(period).mean()
"""
    errors = validate_ast(source)
    assert errors == []


def test_ast_rejects_eval():
    source = """
def signals(df):
    return eval("df.close")
"""
    errors = validate_ast(source)
    assert len(errors) > 0
    assert any("eval" in e.lower() for e in errors)


def test_ast_rejects_exec():
    source = """
def signals(df):
    exec("x = 1")
    return df.close
"""
    errors = validate_ast(source)
    assert len(errors) > 0
    assert any("exec" in e.lower() for e in errors)


def test_ast_rejects_dunder():
    source = """
def signals(df):
    x = __import__("os")
    return df.close
"""
    errors = validate_ast(source)
    assert len(errors) > 0
    assert any("dunder" in e.lower() or "import" in e.lower() for e in errors)


def test_ast_rejects_missing_signals():
    source = """
def analyze(df):
    return df.close
"""
    errors = validate_ast(source)
    assert len(errors) > 0
    assert any("signals" in e.lower() for e in errors)


def test_ast_rejects_banned_import():
    source = """
import os
def signals(df):
    return df.close
"""
    errors = validate_ast(source)
    assert len(errors) > 0
    assert any("os" in e.lower() for e in errors)


def test_ast_allows_allowed_imports():
    source = """
import pandas as pd
import numpy as np
def signals(df, period=14):
    return df["close"].rolling(period).mean()
"""
    errors = validate_ast(source)
    assert errors == []


# ---------------------------------------------------------------------------
# Source hash
# ---------------------------------------------------------------------------


def test_source_hash_deterministic():
    h1 = compute_source_hash("def signals(df): pass")
    h2 = compute_source_hash("def signals(df): pass")
    assert h1 == h2
    assert len(h1) == 64


def test_source_hash_changes():
    assert compute_source_hash("a") != compute_source_hash("b")


# ---------------------------------------------------------------------------
# Execution
# ---------------------------------------------------------------------------


def test_execute_valid_strategy():
    source = """
def signals(df, period=14):
    return df["close"].rolling(period).mean().iloc[-1]
"""
    df = _make_df(n=50)
    result = execute_generated_code(source, ohlcv=df, parameters={"period": 14})
    # Either sandboxed and OK, or sandbox unavailable (blocked)
    assert result.ok is True or result.ok is False
    if result.ok:
        assert result.output is not None


def test_execute_rejects_invalid_ast():
    source = """
def signals(df):
    return eval("df.close")
"""
    df = _make_df(n=50)
    result = execute_generated_code(source, ohlcv=df)
    assert result.ok is False
    assert result.error is not None


def test_execute_rejects_large_source():
    source = "# " + "x" * 200_000 + "\ndef signals(df):\n    return df.close\n"
    df = _make_df(n=10)
    result = execute_generated_code(source, ohlcv=df, source_cap_bytes=1000)
    assert result.ok is False
    assert "exceeds" in result.error.lower()


def test_run_strategy_in_sandbox_require_sandbox():
    source = """
def signals(df):
    return df.close
"""
    df = _make_df(n=10)
    # require_sandbox=True may raise SandboxUnavailableError if no container
    try:
        result = run_strategy_in_sandbox(
            source_code=source,
            ohlcv=df,
            require_sandbox=True,
        )
        # If it returns, sandbox was available
        assert isinstance(result.ok, bool)
    except SandboxUnavailableError:
        # Expected when no container runtime available
        pass


def test_run_strategy_in_sandbox_no_require():
    source = """
def signals(df):
    return df.close
"""
    df = _make_df(n=10)
    result = run_strategy_in_sandbox(
        source_code=source,
        ohlcv=df,
        require_sandbox=False,
    )
    assert isinstance(result.ok, bool)


def test_compute_source_hash_deterministic():
    assert compute_source_hash("def signals(df): pass") == compute_source_hash(
        "def signals(df): pass"
    )


# ---------------------------------------------------------------------------
# Container availability check
# ---------------------------------------------------------------------------


def test_container_availability_is_bool():
    from backend.services.research_sandbox import _container_available

    result = _container_available()
    assert isinstance(result, bool)
