"""CLI for running RepoRAG-Agent A/B/C experiments and generating reports."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from reporag.generation.environment import load_local_environment
from reporag.qa.config import (
    DEFAULT_QA_CONFIG,
    SUPPORTED_EVIDENCE_SCOPES,
    SUPPORTED_METHODS,
    SUPPORTED_PROVIDERS,
)

from .dataset import load_benchmark
from .metrics import compute_aggregate_summary
from .models import SUPPORTED_EVALUATION_MODES
from .report import export_report_artifacts
from .runner import EvaluationConfig, load_existing_runs, run_evaluation


def _parse_repo_mappings(entries: list[str]) -> dict[str, Path]:
    mapping: dict[str, Path] = {}
    for entry in entries:
        if "=" not in entry:
            raise ValueError(f"Expected NAME=PATH for --repo, got {entry!r}")
        name, raw_path = entry.split("=", 1)
        mapping[name.strip()] = Path(raw_path.strip()).expanduser().resolve()
    return mapping


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Run reproducible A/B/C evaluation for RepoRAG-Agent."
    )
    parser.add_argument(
        "--benchmark",
        type=Path,
        default=Path("evaluation/benchmark_v1.jsonl"),
    )
    parser.add_argument(
        "--output-dir",
        type=Path,
        default=Path("results/run_1"),
    )
    parser.add_argument(
        "--repo",
        action="append",
        default=[],
        help="Repository mapping NAME=PATH (repeatable)",
    )
    parser.add_argument(
        "--mode",
        nargs="+",
        choices=list(SUPPORTED_EVALUATION_MODES),
        default=list(SUPPORTED_EVALUATION_MODES),
    )
    parser.add_argument("--question-id", action="append", default=[])
    parser.add_argument("--limit", type=int, default=None)
    parser.add_argument(
        "--provider",
        choices=sorted(SUPPORTED_PROVIDERS),
        default=DEFAULT_QA_CONFIG.generation_provider,
    )
    parser.add_argument(
        "--method",
        choices=sorted(SUPPORTED_METHODS),
        default=DEFAULT_QA_CONFIG.default_retrieval_method,
    )
    parser.add_argument(
        "--evidence-scope",
        choices=sorted(SUPPORTED_EVIDENCE_SCOPES),
        default=DEFAULT_QA_CONFIG.evidence_scope,
    )
    parser.add_argument("--context-k", type=int, default=DEFAULT_QA_CONFIG.default_context_k)
    parser.add_argument(
        "--max-output-tokens",
        type=int,
        default=DEFAULT_QA_CONFIG.max_output_tokens,
    )
    parser.add_argument("--no-resume", action="store_true")
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--max-total-llm-calls", type=int, default=None)
    parser.add_argument("--max-total-tokens", type=int, default=None)
    parser.add_argument(
        "--report-only",
        action="store_true",
        help="Generate Markdown/SVG/PNG reports from existing output-dir runs.jsonl.",
    )
    return parser


def main(arguments: list[str] | None = None) -> int:
    options = build_parser().parse_args(arguments)
    load_local_environment()

    if options.report_only:
        questions = load_benchmark(options.benchmark)
        runs = load_existing_runs(options.output_dir / "runs.jsonl")
        summary = compute_aggregate_summary(runs, questions)
        exported = export_report_artifacts(options.output_dir, summary, runs)
        print(json.dumps({k: str(v) for k, v in exported.items()}, indent=2))
        return 0

    repo_roots = _parse_repo_mappings(options.repo)
    config = EvaluationConfig(
        benchmark_path=options.benchmark,
        output_dir=options.output_dir,
        repo_roots=repo_roots,
        modes=tuple(options.mode),
        provider=options.provider,
        retrieval_method=options.method,
        evidence_scope=options.evidence_scope,
        context_k=options.context_k,
        max_output_tokens=options.max_output_tokens,
        resume=not options.no_resume,
        dry_run=options.dry_run,
        max_total_llm_calls=options.max_total_llm_calls,
        max_total_tokens=options.max_total_tokens,
    )
    runs, artifacts = run_evaluation(
        config,
        question_ids=options.question_id or None,
        limit=options.limit,
    )
    questions = load_benchmark(options.benchmark)
    summary = compute_aggregate_summary(runs, questions)
    report_files = export_report_artifacts(options.output_dir, summary, runs)
    artifacts.update(report_files)
    print(f"Recorded {len(runs)} runs to {artifacts['runs_jsonl']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
