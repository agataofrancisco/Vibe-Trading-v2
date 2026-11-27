"""Generate ``docs/production-readiness/tests-evidence.md`` from the evidence registry.

The report is generated **from the registry**, never edited by hand. Each row
corresponds to a checked task (``- [x]`` with an ``evidence_id``) and shows the
latest evidence state for that requirement.

Usage:

    python scripts/build_evidence_report.py [output_path]

Exit codes:
    0 - report generated
    1 - error
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

try:  # pragma: no cover - path bootstrap for direct execution
    from backend.evidence.registry import (
        EvidenceRegistry,
        NON_PASS_STATUSES,
        load_registry,
    )
except ImportError:  # pragma: no cover
    import sys as _sys

    _sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    from backend.evidence.registry import (  # noqa: E402
        EvidenceRegistry,
        NON_PASS_STATUSES,
        load_registry,
    )

DEFAULT_OUTPUT = Path("docs/production-readiness/tests-evidence.md")
STATUS_ORDER = {"PASS": 0, "FAIL": 1, "NOT_RUN": 2, "BLOCKED": 3, "INSUFFICIENT_EVIDENCE": 4}


def _status_badge(status: str) -> str:
    return f"`{status}`"


def _effective(record) -> str:
    """A PASS without execution proof (exit code + log) is a declaration."""
    if record.status == "PASS" and not getattr(record, "executed", False):
        return "NOT_RUN (declarado, não executado)"
    return record.status


def build_report(registry: EvidenceRegistry) -> str:
    """Build the markdown report from all registry records."""
    records = registry.all_records()

    # Group by requirement_ref, keeping the latest record per requirement.
    latest_by_req: dict[str, list] = {}
    for r in records:
        latest_by_req.setdefault(r.requirement_ref, []).append(r)

    lines: list[str] = []
    lines.append("# Tests & Validation Evidence")
    lines.append("")
    lines.append(
        "**Gerado a partir do registo de evidência (`backend/evidence/registry.py`).** "
        "Este relatório **não é editado à mão**."
    )
    lines.append("")
    lines.append(f"- **Total de registos:** {len(records)}")
    lines.append(
        f"- **Requisitos distintos:** {len(latest_by_req)}"
    )
    pass_count = sum(1 for r in records if _effective(r) == "PASS")
    declared = sum(1 for r in records if _effective(r).startswith("NOT_RUN (declarado"))
    lines.append(f"- **Registos PASS executados:** {pass_count}")
    lines.append(f"- **Registos PASS declarados sem execução (contam como NOT_RUN):** {declared}")
    non_pass = [r for r in records if _effective(r) != "PASS"]
    lines.append(f"- **Registos não-PASS (incl. declarados):** {len(non_pass)}")
    lines.append("")
    lines.append(
        "> Regra: `PASS` exige comando, commit e artefacto com SHA-256. "
        "`NOT_RUN`, `BLOCKED` e `INSUFFICIENT_EVIDENCE` nunca contam como `PASS`."
    )
    lines.append("")
    lines.append("--")
    lines.append("")

    # Summary table
    lines.append("## 1. Sumário por requisito")
    lines.append("")
    lines.append(
        "| Requisito | Último estado | Teste(s) | Comando | Artefatos | Blocker |"
    )
    lines.append("|---|---|---|---|---|---|")

    for req in sorted(latest_by_req):
        recs = sorted(
            latest_by_req[req],
            key=lambda r: (r.started_at, r.evidence_id),
        )
        latest = recs[-1]
        stale = latest.commit != registry._current_commit()
        state = latest.status
        if stale:
            state = f"stale ({latest.status})"
        tests = ", ".join(latest.test_ids) if latest.test_ids else "—"
        artifacts = ", ".join(Path(p).name for p in latest.artifact_paths) if latest.artifact_paths else "—"
        blocker = latest.blocker if latest.blocker else "—"
        lines.append(
            f"| {req} | {_status_badge(_effective(latest))} | {tests} | "
            f"`{latest.command[:60]}{'...' if len(latest.command) > 60 else ''}` | "
            f"{artifacts} | {blocker} |"
        )

    lines.append("")
    lines.append("--")
    lines.append("")

    # Detail section
    lines.append("## 2. Detalhe por registo")
    lines.append("")

    for req in sorted(latest_by_req):
        recs = sorted(
            latest_by_req[req],
            key=lambda r: (r.started_at, r.evidence_id),
        )
        lines.append(f"### {req}")
        lines.append("")
        for r in recs:
            stale = r.commit != registry._current_commit()
            dirty = r.dirty_snapshot_sha256 is not None
            flags = []
            if stale:
                flags.append("stale (commit mudado)")
            if dirty:
                flags.append("worktree sujo")
            flag_str = f" ({'; '.join(flags)})" if flags else ""
            lines.append(
                f"- **evidence_id:** `{r.evidence_id}` — estado: {_status_badge(_effective(r))}{flag_str}"
            )
            lines.append(f"  - **comando:** `{r.command}`")
            lines.append(f"  - **commit:** `{r.commit}`")
            if r.test_ids:
                lines.append(f"  - **testes:** {', '.join(r.test_ids)}")
            if r.artifact_paths:
                lines.append("  - **artefatos:**")
                for p in r.artifact_paths:
                    sha = r.artifact_sha256.get(p, "?")
                    lines.append(f"    - `{p}` (SHA-256: `{sha}`)")
            if r.blocker:
                lines.append(f"  - **blocker:** {r.blocker}")
            lines.append(f"  - **iniciado:** {r.started_at}")
            lines.append(f"  - **finalizado:** {r.finished_at}")
            lines.append("")

    # Records without artifacts (violations)
    no_artifacts = registry.records_without_artifacts()
    if no_artifacts:
        lines.append("## 3. Registos PASS sem artefacto (violação de contrato)")
        lines.append("")
        lines.append(
            "Os registos abaixo estão marcados `PASS` mas não têm artefacto com "
            "hash SHA-256 associado. Isso viola o contrato de engenharia e deve "
            "ser corrigido antes de qualquer avaliação de gate."
        )
        lines.append("")
        for r in no_artifacts:
            lines.append(f"- `{r.evidence_id}` — {r.requirement_ref} — `{r.command}`")
        lines.append("")

    lines.append("--")
    lines.append("")
    lines.append("*Relatório gerado automaticamente pelo `scripts/build_evidence_report.py`.*")
    lines.append("")

    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Generate tests-evidence.md from the evidence registry."
    )
    parser.add_argument(
        "output",
        nargs="?",
        default=str(DEFAULT_OUTPUT),
        help=f"Output path (default: {DEFAULT_OUTPUT})",
    )
    args = parser.parse_args(argv)

    registry = load_registry()
    report = build_report(registry)

    out_path = Path(args.output)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(report, encoding="utf-8")

    print(
        f"build_evidence_report: wrote {out_path} "
        f"({len(registry.all_records())} record(s))"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
