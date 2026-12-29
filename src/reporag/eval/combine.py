"""Consolidate original non-402 experiment runs with recovered runs."""

from __future__ import annotations

import json
from dataclasses import replace
from pathlib import Path
from typing import Any

from .dataset import load_benchmark
from .metrics import compute_aggregate_summary
from .models import EvaluationRunRecord
from .report import export_report_artifacts
from .runner import write_summary_artifacts


def consolidate_runs(
    *,
    benchmark_path: Path = Path("evaluation/benchmark_v1.jsonl"),
    original_runs_path: Path = Path("results/experiment_v1/runs.jsonl"),
    recovery_runs_path: Path = Path("results/experiment_v1_recovery/runs.jsonl"),
    output_dir: Path = Path("results/experiment_v1_combined"),
) -> dict[str, Any]:
    questions = load_benchmark(benchmark_path)
    original = [
        EvaluationRunRecord.from_dict(json.loads(line))
        for line in original_runs_path.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    recovered = [
        EvaluationRunRecord.from_dict(json.loads(line))
        for line in recovery_runs_path.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]

    recovered_by_key = {(r.question_id, r.mode): r for r in recovered}
    selected: list[EvaluationRunRecord] = []
    source_counts = {"experiment_v1": 0, "experiment_v1_recovery": 0}
    seen: set[tuple[str, str]] = set()

    for orig in original:
        key = (orig.question_id, orig.mode)
        if key in seen:
            continue
        seen.add(key)
        is_402 = "insufficient balance" in (orig.error or "").casefold()
        if is_402 and key in recovered_by_key:
            rec = recovered_by_key[key]
            prov = dict(rec.provenance)
            prov["source_dataset"] = "experiment_v1_recovery"
            prov["replaced_original_error"] = orig.error
            selected.append(replace(rec, provenance=prov))
            source_counts["experiment_v1_recovery"] += 1
        else:
            prov = dict(orig.provenance)
            prov["source_dataset"] = "experiment_v1"
            selected.append(replace(orig, provenance=prov))
            source_counts["experiment_v1"] += 1

    output_dir.mkdir(parents=True, exist_ok=True)
    runs_out = output_dir / "runs.jsonl"
    runs_out.write_text(
        "\n".join(r.to_json() for r in selected) + "\n",
        encoding="utf-8",
    )
    summary_files = write_summary_artifacts(output_dir, selected, questions)
    summary = compute_aggregate_summary(selected, questions)
    report_files = export_report_artifacts(output_dir, summary, selected)

    remaining_402 = sum(
        1 for r in selected if "insufficient balance" in (r.error or "").casefold()
    )
    audit_lines = [
        "# Consolidated Experiment V1 Recovery Audit",
        "",
        f"- Total selected runs: **{len(selected)}** (expected `54`)",
        f"- Unique `(question_id, mode)` pairs: **{len(seen)}**",
        f"- From `experiment_v1`: **{source_counts['experiment_v1']}**",
        f"- From `experiment_v1_recovery`: **{source_counts['experiment_v1_recovery']}**",
        f"- Remaining HTTP 402 billing failures: **{remaining_402}**",
        "",
        "Original `results/experiment_v1/` and `results/experiment_v1_recovery/` were preserved unmodified.",
    ]
    audit_path = output_dir / "recovery_audit.md"
    audit_path.write_text("\n".join(audit_lines) + "\n", encoding="utf-8")

    return {
        "selected_runs": len(selected),
        "unique_pairs": len(seen),
        "source_counts": source_counts,
        "remaining_402": remaining_402,
        "artifacts": {
            "runs_jsonl": str(runs_out),
            "audit_md": str(audit_path),
            **{k: str(v) for k, v in {**summary_files, **report_files}.items()},
        },
    }
