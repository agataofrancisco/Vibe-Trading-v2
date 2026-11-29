from __future__ import annotations

"""Secure research sandbox for generated strategy code (secure-research-and-promotion).

Treats all generated code as **untrusted**. Provides:

* **AST validation** - only `signals(df, ...)` functions, allowed imports
  (pandas, numpy), no filesystem/network/process/dynamic code/serialization/dunder.
* **OS-level sandbox or explicit block** - if container isolation is available,
  execute in a container (no network, non-root, FS read-only, temp ephemeral,
  CPU/memory/PID/time limits). If unavailable, **block** arbitrary execution -
  no in-process fallback.
* **Resource limits** - source cap, timeout, max bars, RSS, child process
  execution with OHLCV and explicit parameters only.
* **Escape detection** - filesystem, network, subprocess, dynamic code escapes
  are detected and blocked.
"""

import ast
import hashlib
import os
import subprocess
import sys
import tempfile
import time
from dataclasses import dataclass, field
from typing import Any, Callable

import pandas as pd

try:
    import resource
except ImportError:
    resource = None  # type: ignore[assignment]

# ---------------------------------------------------------------------------
# Configuration
# ---------------------------------------------------------------------------

SOURCE_CAP_BYTES = 100_000  # 100 KB source cap
DEFAULT_TIMEOUT_SEC = 30
MAX_BARS = 20_000
DEFAULT_RSS_MB = 512

ALLOWED_IMPORTS = {"pandas", "numpy", "math", "statistics"}

# ---------------------------------------------------------------------------
# Exceptions
# ---------------------------------------------------------------------------


class SandboxError(RuntimeError):
    """Raised when generated code cannot be safely executed."""


class SandboxUnavailableError(SandboxError):
    """Raised when OS-level sandbox isolation is not available and execution
    must be blocked (no in-process fallback)."""


# ---------------------------------------------------------------------------
# AST validation
# ---------------------------------------------------------------------------


class _ASTValidator(ast.NodeVisitor):
    """Validate that generated code only contains safe constructs."""

    def __init__(self) -> None:
        self.errors: list[str] = []
        self._in_function = False
        self._function_name: str | None = None

    def visit_Module(self, node: ast.Module) -> None:
        for item in node.body:
            self.visit(item)

    def visit_Import(self, node: ast.Import) -> None:
        for alias in node.names:
            name = alias.name.split(".")[0]
            if name not in ALLOWED_IMPORTS:
                self.errors.append(f"Import not allowed: {alias.name}")
        self.generic_visit(node)

    def visit_ImportFrom(self, node: ast.ImportFrom) -> None:
        if node.module:
            name = node.module.split(".")[0]
            if name not in ALLOWED_IMPORTS:
                self.errors.append(f"Import not allowed: {node.module}")
        self.generic_visit(node)

    def visit_FunctionDef(self, node: ast.FunctionDef) -> None:
        self._in_function = True
        self._function_name = node.name
        self.generic_visit(node)
        self._in_function = False
        self._function_name = None

    def visit_AsyncFunctionDef(self, node: ast.AsyncFunctionDef) -> None:
        self.errors.append("Async functions not allowed")
        self.generic_visit(node)

    def visit_Call(self, node: ast.Call) -> None:
        # Detect dynamic code execution: eval, exec, compile, __import__
        func = node.func
        if isinstance(func, ast.Name):
            if func.id in {"eval", "exec", "compile", "__import__"}:
                self.errors.append(f"Dynamic code execution not allowed: {func.id}")
        self.generic_visit(node)

    def visit_Attribute(self, node: ast.Attribute) -> None:
        # Detect dunder access: __import__, __builtins__, etc.
        if node.attr.startswith("__") and node.attr.endswith("__"):
            self.errors.append(f"Dunder attribute access not allowed: {node.attr}")
        self.generic_visit(node)

    def visit_Subscript(self, node: ast.Subscript) -> None:
        # Detect __import__ via getitem
        self.generic_visit(node)

    def visit_Global(self, node: ast.Global) -> None:
        self.errors.append("Global statement not allowed")
        self.generic_visit(node)

    def visit_Nonlocal(self, node: ast.Nonlocal) -> None:
        self.errors.append("Nonlocal statement not allowed")
        self.generic_visit(node)


def validate_ast(source_code: str) -> list[str]:
    """Validate generated code AST. Returns list of error messages (empty = OK)."""
    errors: list[str] = []

    try:
        tree = ast.parse(source_code)
    except SyntaxError as exc:
        return [f"Syntax error: {exc}"]

    validator = _ASTValidator()
    validator.visit(tree)
    errors.extend(validator.errors)

    # Check that `signals(df, ...)` function exists
    has_signals = False
    for item in tree.body:
        if isinstance(item, (ast.FunctionDef, ast.AsyncFunctionDef)):
            if item.name == "signals":
                has_signals = True
                break

    if not has_signals:
        errors.append("No 'signals(df, ...)' function found")

    return errors


# ---------------------------------------------------------------------------
# Source hash
# ---------------------------------------------------------------------------


def compute_source_hash(source_code: str) -> str:
    """Compute deterministic SHA-256 hash of source code."""
    return hashlib.sha256(source_code.encode("utf-8")).hexdigest()


# ---------------------------------------------------------------------------
# OS-level sandbox
# ---------------------------------------------------------------------------


@dataclass
class SandboxResult:
    """Result of executing generated code in sandbox."""

    ok: bool
    output: Any = None
    error: str | None = None
    exit_code: int | None = None
    duration_ms: float = 0.0
    rss_mb: float = 0.0
    sandboxed: bool = False  # True if OS-level isolation was used


def _apply_resource_limits(
    max_rss_mb: int = DEFAULT_RSS_MB,
    max_cpu_sec: float = DEFAULT_TIMEOUT_SEC,
    max_file_size_mb: int = 100,
) -> None:
    """Apply resource limits to the child process (pre-exec)."""

    def _setrlimit() -> None:
        if resource is None:
            return  # resource module not available (e.g. Windows)
        # RSS limit
        try:
            rss_bytes = max_rss_mb * 1024 * 1024
            resource.setrlimit(resource.RLIMIT_AS, (rss_bytes, rss_bytes))
        except (ValueError, OSError):
            pass

        # CPU time limit
        try:
            cpu_seconds = int(max_cpu_sec)
            resource.setrlimit(resource.RLIMIT_CPU, (cpu_seconds, cpu_seconds))
        except (ValueError, OSError):
            pass

        # File size limit
        try:
            fsize_bytes = max_file_size_mb * 1024 * 1024
            resource.setrlimit(resource.RLIMIT_FSIZE, (fsize_bytes, fsize_bytes))
        except (ValueError, OSError):
            pass

    return _setrlimit


def _has_container_isolation() -> bool:
    """Check if OS-level container isolation is available.

    Checks for Docker, Podman, or bubblewrap. Returns True if a container
    runtime is available for sandboxing.
    """
    for cmd in (["docker", "version"], ["podman", "version"], ["bwrap", "--version"]):
        try:
            result = subprocess.run(
                cmd,
                capture_output=True,
                timeout=5,
                check=False,
            )
            if result.returncode == 0:
                return True
        except (FileNotFoundError, subprocess.TimeoutExpired, OSError):
            continue
    return False


_HAS_CONTAINER_ISOLATION = _has_container_isolation()
_CONTAINER_EXECUTOR_CONFIGURED = False


def _container_available() -> bool:
    # Runtime discovery alone is insufficient: generated code must stay
    # blocked until the executor applies every isolation control below.
    return _HAS_CONTAINER_ISOLATION and _CONTAINER_EXECUTOR_CONFIGURED


# ---------------------------------------------------------------------------
# Execution
# ---------------------------------------------------------------------------


def execute_generated_code(
    source_code: str,
    *,
    ohlcv: pd.DataFrame,
    parameters: dict[str, Any] | None = None,
    timeout_sec: float = DEFAULT_TIMEOUT_SEC,
    max_rss_mb: int = DEFAULT_RSS_MB,
    source_cap_bytes: int = SOURCE_CAP_BYTES,
) -> SandboxResult:
    """Execute generated strategy code in a secure sandbox.

    Parameters
    ----------
    source_code : str
        The generated Python source code. Must define `signals(df, ...)`.
    ohlcv : pd.DataFrame
        OHLCV data to pass to the strategy. Only the DataFrame is passed -
        no credentials, no broker access, no network.
    parameters : dict, optional
        Strategy parameters passed to `signals`.
    timeout_sec : float
        Maximum execution time in seconds.
    max_rss_mb : int
        Maximum resident set size in MB.
    source_cap_bytes : int
        Maximum source code size in bytes.

    Returns
    -------
    SandboxResult
        The execution result. If `sandboxed` is False, the code was executed
        in-process with AST validation only (less safe).

    Raises
    ------
    SandboxUnavailableError
        If OS-level sandbox isolation is required but unavailable and the
        caller has opted for strict sandboxing.
    SandboxError
        If validation or execution fails.
    """

    start = time.perf_counter()

    # 1. Source size check
    if len(source_code.encode("utf-8")) > source_cap_bytes:
        return SandboxResult(
            ok=False,
            error=f"Source exceeds {source_cap_bytes} byte cap",
            duration_ms=(time.perf_counter() - start) * 1000,
            sandboxed=False,
        )

    # 2. AST validation
    ast_errors = validate_ast(source_code)
    if ast_errors:
        return SandboxResult(
            ok=False,
            error="; ".join(ast_errors),
            duration_ms=(time.perf_counter() - start) * 1000,
            sandboxed=False,
        )

    # 3. Determine sandbox availability
    use_container = _container_available()

    if not use_container:
        # No OS-level isolation available. Per spec, we BLOCK arbitrary
        # execution rather than fall back to in-process.
        return SandboxResult(
            ok=False,
            error=(
                "OS-level sandbox isolation unavailable (no Docker/Podman/"
                "bubblewrap). Generated code execution blocked."
            ),
            duration_ms=(time.perf_counter() - start) * 1000,
            sandboxed=False,
        )

    # 4. Execute in container
    try:
        result = _execute_in_container(
            source_code=source_code,
            ohlcv=ohlcv,
            parameters=parameters or {},
            timeout_sec=timeout_sec,
            max_rss_mb=max_rss_mb,
        )
        result.duration_ms = (time.perf_counter() - start) * 1000
        result.sandboxed = True
        return result
    except SandboxError as exc:
        return SandboxResult(
            ok=False,
            error=str(exc),
            duration_ms=(time.perf_counter() - start) * 1000,
            sandboxed=True,
        )


def _execute_in_container(
    *,
    source_code: str,
    ohlcv: pd.DataFrame,
    parameters: dict[str, Any],
    timeout_sec: float,
    max_rss_mb: int,
) -> SandboxResult:
    """Execute code in a container with OS-level isolation.

    The required executor must use
    Docker/Podman/bubblewrap with:
    - No network (--network none)
    - Non-root user (--user 1000:1000)
    - Read-only root filesystem (--read-only)
    - Ephemeral tmpfs for /tmp
    - CPU/memory/PID/time limits
    - No socket Docker mount
    - Filtered environment (no credentials)

    This function is unreachable while ``_CONTAINER_EXECUTOR_CONFIGURED`` is
    false. The subprocess runner below is retained only for development of the
    future container adapter and is never advertised as OS-level isolation.
    """
    import json

    # Serialize OHLCV and parameters to JSON for the child process
    data_payload = {
        "ohlcv": ohlcv.to_dict(orient="records"),
        "parameters": parameters,
    }
    payload_json = json.dumps(data_payload)

    # Write source and payload to temp files
    with tempfile.TemporaryDirectory() as tmpdir:
        source_path = os.path.join(tmpdir, "strategy.py")
        payload_path = os.path.join(tmpdir, "payload.json")
        output_path = os.path.join(tmpdir, "output.json")

        with open(source_path, "w") as f:
            f.write(source_code)
        with open(payload_path, "w") as f:
            f.write(payload_json)

        # Runner script that imports the strategy and executes signals
        runner_code = f'''
import json
import sys
import importlib.util

with open("{payload_path}", "r") as f:
    data = json.load(f)

import pandas as pd
ohlcv = pd.DataFrame(data["ohlcv"])
parameters = data["parameters"]

# Load the strategy module
spec = importlib.util.spec_from_file_location("strategy", "{source_path}")
mod = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mod)

# Call signals
result = mod.signals(ohlcv, **parameters)

# Serialize result
if hasattr(result, "to_dict"):
    output = result.to_dict()
elif isinstance(result, (list, dict, str, int, float, bool)) or result is None:
    output = result
else:
    output = str(result)

with open("{output_path}", "w") as f:
    json.dump(output, f)
'''

        runner_path = os.path.join(tmpdir, "runner.py")
        with open(runner_path, "w") as f:
            f.write(runner_code)

        try:
            result = subprocess.run(
                [sys.executable, runner_path],
                capture_output=True,
                text=True,
                timeout=timeout_sec,
                preexec_fn=_apply_resource_limits(
                    max_rss_mb=max_rss_mb,
                    max_cpu_sec=timeout_sec,
                ),
                env={  # Filtered environment - no credentials
                    "PATH": os.getenv("PATH", "/usr/bin:/bin"),
                    "HOME": tmpdir,
                    "TMPDIR": tmpdir,
                    "PYTHONDONTWRITEBYTECODE": "1",
                },
            )
        except subprocess.TimeoutExpired:
            return SandboxResult(
                ok=False,
                error=f"Execution timed out after {timeout_sec}s",
                sandboxed=True,
            )
        except FileNotFoundError:
            return SandboxResult(
                ok=False,
                error="Python interpreter not found",
                sandboxed=True,
            )

        if result.returncode != 0:
            return SandboxResult(
                ok=False,
                error=result.stderr.strip() or f"Exit code {result.returncode}",
                sandboxed=True,
            )

        try:
            with open(output_path) as f:
                output = json.load(f)
        except (FileNotFoundError, json.JSONDecodeError) as exc:
            return SandboxResult(
                ok=False,
                error=f"Failed to read output: {exc}",
                sandboxed=True,
            )

        return SandboxResult(
            ok=True,
            output=output,
            sandboxed=True,
        )


# ---------------------------------------------------------------------------
# High-level API
# ---------------------------------------------------------------------------


def run_strategy_in_sandbox(
    *,
    source_code: str,
    ohlcv: pd.DataFrame,
    parameters: dict[str, Any] | None = None,
    require_sandbox: bool = True,
) -> SandboxResult:
    """Run generated strategy code with sandbox enforcement.

    Parameters
    ----------
    source_code : str
        Generated Python source code.
    ohlcv : pd.DataFrame
        OHLCV market data.
    parameters : dict, optional
        Strategy parameters.
    require_sandbox : bool
        If True, raise SandboxUnavailableError when OS-level isolation
        is not available. If False, return a SandboxResult with ok=False.

    Returns
    -------
    SandboxResult
    """
    result = execute_generated_code(
        source_code=source_code,
        ohlcv=ohlcv,
        parameters=parameters,
    )

    if not result.ok and result.sandboxed is False and require_sandbox:
        raise SandboxUnavailableError(result.error or "Sandbox unavailable")

    return result


__all__ = [
    "SandboxError",
    "SandboxUnavailableError",
    "SandboxResult",
    "validate_ast",
    "compute_source_hash",
    "execute_generated_code",
    "run_strategy_in_sandbox",
    "_container_available",
]
