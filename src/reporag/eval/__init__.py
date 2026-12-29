"""Reproducible evaluation package for RepoRAG-Agent."""

from .dataset import (
    DatasetValidationError,
    benchmark_sha256,
    load_benchmark,
    validate_benchmark_against_repos,
)
from .metrics import (
    compute_aggregate_summary,
    compute_human_label_metrics,
    gold_file_recall,
    gold_span_recall,
    summarize_mode_runs,
)
from .models import (
    BenchmarkQuestion,
    EvaluationMode,
    EvaluationRunRecord,
    EvidenceRecord,
    FAILURE_CATEGORIES,
    GoldSpan,
    HumanLabelRecord,
    QuestionType,
    SUPPORTED_EVALUATION_MODES,
    SUPPORTED_QUESTION_TYPES,
)
from .report import export_report_artifacts, format_markdown_report
from .runner import EvaluationConfig, RUNNER_VERSION, load_existing_runs, run_evaluation

__all__ = [
    "BenchmarkQuestion",
    "DatasetValidationError",
    "EvaluationConfig",
    "EvaluationMode",
    "EvaluationRunRecord",
    "EvidenceRecord",
    "FAILURE_CATEGORIES",
    "GoldSpan",
    "HumanLabelRecord",
    "QuestionType",
    "RUNNER_VERSION",
    "SUPPORTED_EVALUATION_MODES",
    "SUPPORTED_QUESTION_TYPES",
    "benchmark_sha256",
    "compute_aggregate_summary",
    "compute_human_label_metrics",
    "export_report_artifacts",
    "format_markdown_report",
    "gold_file_recall",
    "gold_span_recall",
    "load_benchmark",
    "load_existing_runs",
    "run_evaluation",
    "summarize_mode_runs",
    "validate_benchmark_against_repos",
]
