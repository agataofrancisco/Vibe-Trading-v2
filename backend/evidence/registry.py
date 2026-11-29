"""Append-only evidence registry for production engineering contract.

Each evidence record is written as a JSONL line under
``docs/production-readiness/evidence/*.jsonl``. Records are immutable once
written; stale records (whose covered code changed) are marked but never
overwritten. This module is the single source of truth for task completion:
a task may only be marked ``[x]`` when it carries a valid ``evidence_id``
bound to the current commit.
"""

from __future__ import annotations

import hashlib
import json
import os
import subprocess
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Iterator, Optional

from backend.core.clock import Clock, resolve_clock

# ---------------------------------------------------------------------------
# Status model
# ---------------------------------------------------------------------------

VALID_STATUSES = {"PASS", "FAIL", "NOT_RUN", "BLOCKED", "INSUFFICIENT_EVIDENCE"}

NON_PASS_STATUSES = {"NOT_RUN", "BLOCKED", "INSUFFICIENT_EVIDENCE"}

# Paths excluded from the dirty-worktree fingerprint: writing evidence, dossiers
# or task checkboxes must not invalidate the evidence that was just recorded.
_SNAPSHOT_EXCLUDED = (
    "docs/production-readiness/",
    "openspec/",
    ".claude-flow/",
    "backend/.claude-flow/",
)


class EvidenceStatus(str):
    """One of PASS, FAIL, NOT_RUN, BLOCKED, INSUFFICIENT_EVIDENCE."""

    def __new__(cls, value: str):
        if value not in VALID_STATUSES:
            raise ValueError(
                f"Invalid evidence status {value!r}; must be one of {sorted(VALID_STATUSES)}"
            )
        return str.__new__(cls, value)


# ---------------------------------------------------------------------------
# Record model
# ---------------------------------------------------------------------------


@dataclass
class EvidenceRecord:
    """A single immutable evidence record."""

    evidence_id: str
    requirement_ref: str
    test_ids: list[str]
    command: str
    commit: str
    dirty_snapshot_sha256: Optional[str]
    environment: dict[str, Any]
    started_at: str
    finished_at: str
    status: str
    artifact_paths: list[str]
    artifact_sha256: dict[str, str]
    blocker: Optional[str] = None
    # Execution proof: set only by ``run_and_record``. A PASS without an
    # exit code and an output log is a declaration, not evidence.
    exit_code: Optional[int] = None
    output_log: Optional[str] = None

    @property
    def executed(self) -> bool:
        return self.exit_code is not None and bool(self.output_log)

    def to_dict(self) -> dict[str, Any]:
        return {
            "evidence_id": self.evidence_id,
            "requirement_ref": self.requirement_ref,
            "test_ids": self.test_ids,
            "command": self.command,
            "commit": self.commit,
            "dirty_snapshot_sha256": self.dirty_snapshot_sha256,
            "environment": self.environment,
            "started_at": self.started_at,
            "finished_at": self.finished_at,
            "status": self.status,
            "artifact_paths": self.artifact_paths,
            "artifact_sha256": self.artifact_sha256,
            "blocker": self.blocker,
            "exit_code": self.exit_code,
            "output_log": self.output_log,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "EvidenceRecord":
        return cls(
            evidence_id=data["evidence_id"],
            requirement_ref=data["requirement_ref"],
            test_ids=list(data.get("test_ids", [])),
            command=data["command"],
            commit=data["commit"],
            dirty_snapshot_sha256=data.get("dirty_snapshot_sha256"),
            environment=data.get("environment", {}),
            started_at=data["started_at"],
            finished_at=data["finished_at"],
            status=data["status"],
            artifact_paths=list(data.get("artifact_paths", [])),
            artifact_sha256=data.get("artifact_sha256", {}),
            blocker=data.get("blocker"),
            exit_code=data.get("exit_code"),
            output_log=data.get("output_log"),
        )

    def is_stale(self, current_commit: str) -> bool:
        """True if this record was registered against a different commit."""
        return self.commit != current_commit

    def is_dirty(self) -> bool:
        """True if the record was taken over a dirty (uncommitted) worktree."""
        return self.dirty_snapshot_sha256 is not None

    def requires_blocker(self) -> bool:
        """A BLOCKED record must name its blocker dependency."""
        return self.status == "BLOCKED" and not self.blocker


# ---------------------------------------------------------------------------
# Registry
# ---------------------------------------------------------------------------


class EvidenceRegistry:
    """Append-only evidence registry backed by JSONL files."""

    def __init__(self, evidence_dir: str | Path | None = None) -> None:
        if evidence_dir is None:
            evidence_dir = Path("docs/production-readiness/evidence")
        self.evidence_dir = Path(evidence_dir)
        self.evidence_dir.mkdir(parents=True, exist_ok=True)

    def _record_path(self, evidence_id: str) -> Path:
        # Shard by first two chars to avoid overly large files.
        prefix = evidence_id[:2]
        shard_dir = self.evidence_dir / prefix
        shard_dir.mkdir(parents=True, exist_ok=True)
        return shard_dir / f"{evidence_id}.jsonl"

    def _current_commit(self) -> str:
        try:
            result = subprocess.run(
                ["git", "rev-parse", "HEAD"],
                capture_output=True,
                text=True,
                timeout=10,
            )
            if result.returncode == 0:
                return result.stdout.strip()
        except (FileNotFoundError, subprocess.TimeoutExpired):
            pass
        return "unknown"

    def _dirty_snapshot(self) -> Optional[str]:
        """Return SHA-256 of the worktree snapshot if dirty, else None."""
        try:
            status = subprocess.run(
                ["git", "status", "--porcelain"],
                capture_output=True,
                text=True,
                timeout=10,
            )
            if status.returncode == 0 and status.stdout.strip():
                # Hash the path AND content of every changed/untracked file so
                # two different dirty states never share a fingerprint.
                digest = hashlib.sha256()
                included = 0
                for line in sorted(status.stdout.splitlines()):
                    path = line[3:].strip().strip('"')
                    if " -> " in path:
                        path = path.split(" -> ", 1)[1]
                    if path.replace("\\", "/").startswith(_SNAPSHOT_EXCLUDED):
                        continue  # evidence/task bookkeeping must not stale itself
                    included += 1
                    digest.update(line.encode("utf-8"))
                    if os.path.isfile(path):
                        digest.update(self._hash_file(path).encode("ascii"))
                # Only bookkeeping files changed: the code tree is clean.
                return digest.hexdigest() if included else None
        except (FileNotFoundError, subprocess.TimeoutExpired):
            pass
        return None

    @staticmethod
    def _environment_snapshot() -> dict[str, Any]:
        env: dict[str, Any] = {
            "python": __import__("sys").version,
        }
        try:
            import platform

            env["os"] = platform.system().lower()
            env["platform"] = platform.platform()
        except Exception:  # pragma: no cover - best effort
            env["os"] = "unknown"
        return env

    @staticmethod
    def _hash_file(path: str | Path) -> str:
        digest = hashlib.sha256()
        with open(path, "rb") as fh:
            for chunk in iter(lambda: fh.read(65536), b""):
                digest.update(chunk)
        return digest.hexdigest()

    def _make_evidence_id(self, requirement_ref: str, command: str) -> str:
        payload = f"{requirement_ref}|{command}|{resolve_clock(None).now().replace(tzinfo=timezone.utc).isoformat()}"
        return "EV-" + hashlib.sha256(payload.encode("utf-8")).hexdigest()[:12]

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------

    def append(
        self,
        *,
        requirement_ref: str,
        test_ids: list[str],
        command: str,
        status: str,
        artifact_paths: list[str] | None = None,
        blocker: Optional[str] = None,
        commit: Optional[str] = None,
        dirty_snapshot_sha256: Optional[str] = None,
        environment: dict[str, Any] | None = None,
        started_at: Optional[str] = None,
        finished_at: Optional[str] = None,
        exit_code: Optional[int] = None,
        output_log: Optional[str] = None,
    ) -> EvidenceRecord:
        """Append a new evidence record and return it.

        Raises ``ValueError`` if a BLOCKED record is supplied without a blocker,
        or if a PASS is supplied without execution proof (exit code 0 and an
        existing output log). Use :meth:`run_and_record` to produce PASS.
        """
        EvidenceStatus(status)  # validate

        if status == "BLOCKED" and not blocker:
            raise ValueError(
                f"BLOCKED evidence for {requirement_ref} must name a blocker dependency"
            )
        if status == "PASS" and (
            exit_code != 0 or not output_log or not os.path.isfile(output_log)
        ):
            raise ValueError(
                f"PASS evidence for {requirement_ref} requires an executed command "
                "(exit_code == 0) and an output log; use run_and_record()"
            )

        if commit is None:
            commit = self._current_commit()
        if dirty_snapshot_sha256 is None:
            dirty_snapshot_sha256 = self._dirty_snapshot()
        if environment is None:
            environment = self._environment_snapshot()
        if started_at is None:
            started_at = resolve_clock(None).now().replace(tzinfo=timezone.utc).isoformat()
        if finished_at is None:
            finished_at = resolve_clock(None).now().replace(tzinfo=timezone.utc).isoformat()

        artifact_paths = list(artifact_paths or [])
        if output_log and output_log not in artifact_paths:
            artifact_paths.append(output_log)
        artifact_sha256 = {
            str(p): self._hash_file(p)
            for p in artifact_paths
            if os.path.isfile(p)
        }

        record = EvidenceRecord(
            evidence_id=self._make_evidence_id(requirement_ref, command),
            requirement_ref=requirement_ref,
            test_ids=list(test_ids),
            command=command,
            commit=commit,
            dirty_snapshot_sha256=dirty_snapshot_sha256,
            environment=environment,
            started_at=started_at,
            finished_at=finished_at,
            status=status,
            artifact_paths=[str(p) for p in artifact_paths],
            artifact_sha256=artifact_sha256,
            blocker=blocker,
            exit_code=exit_code,
            output_log=output_log,
        )

        path = self._record_path(record.evidence_id)
        with open(path, "a", encoding="utf-8") as fh:
            fh.write(json.dumps(record.to_dict(), ensure_ascii=False) + "\n")

        return record

    def run_and_record(
        self,
        *,
        requirement_ref: str,
        test_ids: list[str],
        argv: list[str],
        artifact_paths: list[str] | None = None,
        timeout: int = 1800,
    ) -> EvidenceRecord:
        """Execute ``argv``, capture its output and record the outcome.

        Status is derived from the run, never declared: exit 0 → PASS, except
        a pytest run whose summary has no ``passed`` (only skipped / no tests),
        or containing skipped tests, which is NOT_RUN; any other exit code → FAIL.
        """
        started = resolve_clock(None).now()
        try:
            proc = subprocess.run(
                argv, capture_output=True, text=True, timeout=timeout
            )
            exit_code = proc.returncode
            output = (proc.stdout or "") + (proc.stderr or "")
        except subprocess.TimeoutExpired as exc:
            exit_code = -1
            output = f"TIMEOUT after {timeout}s\n{exc}"
        finished = resolve_clock(None).now()

        command = " ".join(argv)
        log_dir = self.evidence_dir / "logs"
        log_dir.mkdir(parents=True, exist_ok=True)
        tag = hashlib.sha256(
            f"{requirement_ref}|{command}|{started.isoformat()}".encode("utf-8")
        ).hexdigest()[:12]
        log_path = log_dir / f"{tag}.log"
        log_path.write_text(output, encoding="utf-8")

        is_pytest = "pytest" in command
        if exit_code == 0:
            status = "PASS"
            # Skipped tests are NOT_RUN, never PASS.
            if is_pytest and (" passed" not in output or " skipped" in output):
                status = "NOT_RUN"
        elif is_pytest and exit_code == 5:  # pytest: no tests collected
            status = "NOT_RUN"
        else:
            status = "FAIL"

        return self.append(
            requirement_ref=requirement_ref,
            test_ids=test_ids,
            command=command,
            status=status,
            artifact_paths=artifact_paths,
            started_at=started.isoformat(),
            finished_at=finished.isoformat(),
            exit_code=exit_code,
            output_log=str(log_path).replace("\\", "/"),
        )

    def iter_records(self) -> Iterator[EvidenceRecord]:
        """Yield all evidence records in insertion order."""
        if not self.evidence_dir.exists():
            return
        for shard_dir in sorted(self.evidence_dir.iterdir()):
            if not shard_dir.is_dir():
                continue
            for path in sorted(shard_dir.glob("*.jsonl")):
                with open(path, "r", encoding="utf-8") as fh:
                    for line in fh:
                        line = line.strip()
                        if not line:
                            continue
                        try:
                            yield EvidenceRecord.from_dict(json.loads(line))
                        except json.JSONDecodeError:
                            continue

    def code_unchanged_since(self, record_commit: str, current_commit: str) -> bool:
        """True if no code changed between the two commits.

        Evidence, dossier and task bookkeeping paths are ignored, so committing
        the evidence itself does not make it stale. Unknown commits → False.
        """
        if record_commit == current_commit:
            return True
        if "unknown" in (record_commit, current_commit):
            return False
        cache = self.__dict__.setdefault("_unchanged_cache", {})
        key = (record_commit, current_commit)
        if key not in cache:
            excludes = [f":(exclude){p}" for p in _SNAPSHOT_EXCLUDED]
            try:
                proc = subprocess.run(
                    ["git", "diff", "--quiet", record_commit, current_commit, "--", ".", *excludes],
                    capture_output=True,
                    timeout=30,
                )
                cache[key] = proc.returncode == 0
            except (FileNotFoundError, subprocess.TimeoutExpired):
                cache[key] = False
        return cache[key]

    def records_for_requirement(self, requirement_ref: str) -> list[EvidenceRecord]:
        """Records for one requirement, oldest first (by start time, not file name)."""
        records = [r for r in self.iter_records() if r.requirement_ref == requirement_ref]
        return sorted(records, key=lambda r: r.started_at)

    def latest_for_requirement(
        self, requirement_ref: str
    ) -> Optional[EvidenceRecord]:
        records = self.records_for_requirement(requirement_ref)
        if not records:
            return None
        return records[-1]

    def all_records(self) -> list[EvidenceRecord]:
        return list(self.iter_records())

    def stale_records(self, current_commit: Optional[str] = None) -> list[EvidenceRecord]:
        if current_commit is None:
            current_commit = self._current_commit()
        return [r for r in self.iter_records() if r.is_stale(current_commit)]

    def dirty_records(self) -> list[EvidenceRecord]:
        return [r for r in self.iter_records() if r.is_dirty()]

    def records_without_artifacts(self) -> list[EvidenceRecord]:
        """PASS records with no artifact paths (and therefore no hash)."""
        return [
            r
            for r in self.iter_records()
            if r.status == "PASS" and not r.artifact_paths
        ]


# ---------------------------------------------------------------------------
# Module-level convenience functions
# ---------------------------------------------------------------------------


_DEFAULT_REGISTRY: Optional[EvidenceRegistry] = None


def _default_registry() -> EvidenceRegistry:
    global _DEFAULT_REGISTRY
    if _DEFAULT_REGISTRY is None:
        _DEFAULT_REGISTRY = EvidenceRegistry()
    return _DEFAULT_REGISTRY


def append_evidence(**kwargs: Any) -> EvidenceRecord:
    """Append evidence using the default registry."""
    return _default_registry().append(**kwargs)


def load_registry(evidence_dir: str | Path | None = None) -> EvidenceRegistry:
    """Load (or create) the default registry."""
    if evidence_dir is None:
        return _default_registry()
    return EvidenceRegistry(evidence_dir)


def record_is_stale(record: EvidenceRecord, current_commit: Optional[str] = None) -> bool:
    if current_commit is None:
        current_commit = _default_registry()._current_commit()
    return record.is_stale(current_commit)
