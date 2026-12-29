"""Reproducible A/B/C evaluation runner with safe resumption and provenance."""

from __future__ import annotations

import csv
import json
import subprocess
import sys
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from pathlib import Path
from time import perf_counter
from typing import Callable, Sequence

from reporag.agent import (
    AgentConfig,
    EvidenceStore,
    RepositoryExplorer,
    VerificationConfig,
    run_agent_qa,
    run_verified_agent_qa,
)
from reporag.chunking.writer import chunk_filename
from reporag.embeddings.index import load_index as load_vector
from reporag.generation.deepseek_provider import (
    DEFAULT_DEEPSEEK_MAX_RETRIES,
    DEFAULT_DEEPSEEK_TIMEOUT_SECONDS,
)
from reporag.generation.protocol import GenerationError, GenerationResult, GeneratorProvider
from reporag.ingestion.repository import git_metadata
from reporag.lexical.index import load_index as load_bm25
from reporag.qa.cli import create_generator
from reporag.qa.config import DEFAULT_QA_CONFIG, model_for_provider
from reporag.qa.retrieval import QARetriever, RepositoryRetriever
from reporag.qa.service import answer_question

from .dataset import benchmark_sha256, load_benchmark, validate_benchmark_against_repos
from .metrics import compute_aggregate_summary
from .models import (
    BenchmarkQuestion,
    EvaluationMode,
    EvaluationRunRecord,
    EvidenceRecord,
    SUPPORTED_EVALUATION_MODES,
)


RUNNER_VERSION = "reporag-eval-runner-v3"


class BudgetExceededError(GenerationError):
    """Raised before a provider call when pilot/experiment budgets would be exceeded."""


class _BudgetedReasoningView:
    """Shares parent BudgetedGenerator counters while overriding reasoning effort."""

    def __init__(self, parent: "BudgetedGenerator", inner: GeneratorProvider) -> None:
        self._parent = parent
        self._inner = inner

    def generate(self, instructions: str, user_input: str) -> GenerationResult:
        return self._parent._generate_with(self._inner, instructions, user_input)


class BudgetedGenerator:
    """Per-request budget-enforcing wrapper around any GeneratorProvider."""

    def __init__(
        self,
        inner: GeneratorProvider,
        *,
        max_total_llm_calls: int | None = None,
        max_total_tokens: int | None = None,
        max_output_tokens: int = 2000,
    ) -> None:
        self._inner = inner
        self.max_total_llm_calls = max_total_llm_calls
        self.max_total_tokens = max_total_tokens
        self.max_output_tokens = max_output_tokens
        self.calls_used = 0
        self.tokens_used = 0

    def with_reasoning_effort(self, reasoning_effort: str | None) -> GeneratorProvider:
        factory = getattr(self._inner, "with_reasoning_effort", None)
        if callable(factory):
            return _BudgetedReasoningView(self, factory(reasoning_effort))
        return self

    @staticmethod
    def estimate_input_tokens(instructions: str, user_input: str) -> int:
        # Conservative ~3 chars/token upper bound for code/prose.
        return max(1, (len(instructions) + len(user_input) + 2) // 3)

    def _generate_with(
        self, target: GeneratorProvider, instructions: str, user_input: str
    ) -> GenerationResult:
        if (
            self.max_total_llm_calls is not None
            and self.calls_used + 1 > self.max_total_llm_calls
        ):
            raise BudgetExceededError(
                f"LLM call budget exceeded ({self.calls_used}/{self.max_total_llm_calls})"
            )

        est_in = self.estimate_input_tokens(instructions, user_input)
        worst_case_next = est_in + self.max_output_tokens
        if (
            self.max_total_tokens is not None
            and self.tokens_used + worst_case_next > self.max_total_tokens
        ):
            raise BudgetExceededError(
                f"Token budget would be exceeded: used={self.tokens_used}, "
                f"estimated_next={worst_case_next}, limit={self.max_total_tokens}"
            )

        result = target.generate(instructions, user_input)
        self.calls_used += 1
        if isinstance(result.usage, dict) and isinstance(result.usage.get("total_tokens"), int):
            self.tokens_used += int(result.usage["total_tokens"])
        else:
            self.tokens_used += est_in + max(1, (len(result.text) + 2) // 3)
        return result

    def generate(self, instructions: str, user_input: str) -> GenerationResult:
        return self._generate_with(self._inner, instructions, user_input)


@dataclass(frozen=True, slots=True)
class EvaluationConfig:
    benchmark_path: Path
    output_dir: Path
    repo_roots: dict[str, Path]
    modes: tuple[EvaluationMode, ...] = SUPPORTED_EVALUATION_MODES
    provider: str = DEFAULT_QA_CONFIG.generation_provider
    retrieval_method: str = DEFAULT_QA_CONFIG.default_retrieval_method
    evidence_scope: str = DEFAULT_QA_CONFIG.evidence_scope
    context_k: int = DEFAULT_QA_CONFIG.default_context_k
    max_output_tokens: int = DEFAULT_QA_CONFIG.max_output_tokens
    vector_root: Path = Path("data/embeddings")
    bm25_root: Path = Path("data/bm25")
    model_cache: Path = Path("data/model_cache")
    resume: bool = True
    dry_run: bool = False
    max_total_llm_calls: int | None = None
    max_total_tokens: int | None = None
    target_pairs: frozenset[tuple[str, str]] | None = None


def _reporag_git_state(project_root: Path) -> tuple[str | None, bool]:
    commit, _branch = git_metadata(project_root)
    dirty = False
    try:
        proc = subprocess.run(
            ["git", "status", "--porcelain"],
            cwd=project_root,
            capture_output=True,
            text=True,
            timeout=15,
            check=False,
        )
        dirty = bool(proc.stdout.strip())
    except OSError:
        dirty = False
    return commit, dirty


def load_existing_runs(runs_path: Path) -> list[EvaluationRunRecord]:
    if not runs_path.is_file():
        return []
    records: list[EvaluationRunRecord] = []
    for line in runs_path.read_text(encoding="utf-8").splitlines():
        stripped = line.strip()
        if not stripped:
            continue
        records.append(EvaluationRunRecord.from_dict(json.loads(stripped)))
    return records


def write_summary_artifacts(
    output_dir: Path,
    runs: Sequence[EvaluationRunRecord],
    questions: Sequence[BenchmarkQuestion],
) -> dict[str, Path]:
    output_dir.mkdir(parents=True, exist_ok=True)
    summary = compute_aggregate_summary(runs, questions)

    summary_json_path = output_dir / "summary.json"
    summary_json_path.write_text(
        json.dumps(summary, indent=2, sort_keys=True, ensure_ascii=False),
        encoding="utf-8",
    )

    summary_csv_path = output_dir / "summary.csv"
    with summary_csv_path.open("w", encoding="utf-8", newline="") as fh:
        writer = csv.writer(fh)
        writer.writerow(
            [
                "mode",
                "total_runs",
                "completed_runs",
                "abstained_runs",
                "failed_runs",
                "completion_rate",
                "abstention_rate",
                "error_rate",
                "citation_validity_rate",
                "mean_gold_file_recall",
                "mean_gold_span_recall",
                "mean_latency_seconds",
                "median_latency_seconds",
                "mean_llm_calls",
                "mean_tool_calls",
                "measured_token_runs",
                "mean_total_tokens",
                "median_total_tokens",
                "revised_rate",
            ]
        )
        for mode in SUPPORTED_EVALUATION_MODES:
            row = summary["per_mode"][mode]
            writer.writerow(
                [
                    mode,
                    row["total_runs"],
                    row["completed_runs"],
                    row["abstained_runs"],
                    row["failed_runs"],
                    row["completion_rate"],
                    row["abstention_rate"],
                    row["error_rate"],
                    row["citation_validity_rate"],
                    row["mean_gold_file_recall"],
                    row["mean_gold_span_recall"],
                    row["mean_latency_seconds"],
                    row["median_latency_seconds"],
                    row["mean_llm_calls"],
                    row["mean_tool_calls"],
                    row["measured_token_runs"],
                    row["mean_total_tokens"],
                    row["median_total_tokens"],
                    row["revised_rate"],
                ]
            )

    worksheet_path = output_dir / "human_review_worksheet.csv"
    q_map = {q.question_id: q for q in questions}
    with worksheet_path.open("w", encoding="utf-8", newline="") as fh:
        writer = csv.writer(fh)
        writer.writerow(
            [
                "question_id",
                "repository",
                "question_type",
                "mode",
                "status",
                "question",
                "gold_facts_count",
                "gold_facts",
                "final_answer",
                "cited_source_ids",
                "gold_fact_hits_csv",
                "claim_labels_csv",
                "failure_category",
                "reviewer_notes",
            ]
        )
        for run in runs:
            q = q_map.get(run.question_id)
            writer.writerow(
                [
                    run.question_id,
                    run.repository,
                    run.question_type,
                    run.mode,
                    run.status,
                    q.question if q else "",
                    len(q.gold_facts) if q else 0,
                    " | ".join(q.gold_facts) if q else "",
                    run.final_answer,
                    ",".join(run.cited_source_ids),
                    "",
                    "",
                    "",
                    "",
                ]
            )

    return {
        "summary_json": summary_json_path,
        "summary_csv": summary_csv_path,
        "worksheet_csv": worksheet_path,
    }


def _default_retriever_factory(
    repo_name: str, config: EvaluationConfig
) -> QARetriever:
    key = Path(chunk_filename(repo_name)).stem
    vector = load_vector(config.vector_root / key)
    bm25 = load_bm25(config.bm25_root / key)
    return RepositoryRetriever(vector, bm25, model_cache=config.model_cache)


def run_evaluation(
    config: EvaluationConfig,
    *,
    question_ids: Sequence[str] | None = None,
    limit: int | None = None,
    retriever_factory: Callable[[str, EvaluationConfig], QARetriever] | None = None,
    generator_factory: Callable[[], GeneratorProvider] | None = None,
    project_root: Path = Path("."),
) -> tuple[list[EvaluationRunRecord], dict[str, Path]]:
    """Execute A/B/C evaluation with validation, provenance, and safe resumption."""

    all_questions = load_benchmark(config.benchmark_path)
    selected = list(all_questions)
    if question_ids:
        wanted = set(question_ids)
        selected = [q for q in selected if q.question_id in wanted]
    if limit is not None:
        if limit <= 0:
            raise ValueError("limit must be positive")
        selected = selected[:limit]

    validate_benchmark_against_repos(selected, config.repo_roots)
    b_hash = benchmark_sha256(config.benchmark_path)
    reporag_commit, reporag_dirty = _reporag_git_state(project_root)

    config.output_dir.mkdir(parents=True, exist_ok=True)
    runs_path = config.output_dir / "runs.jsonl"
    existing_runs = load_existing_runs(runs_path) if config.resume else []
    completed_keys = {
        (r.question_id, r.mode, r.provenance.get("benchmark_hash"))
        for r in existing_runs
    }
    if not config.resume and runs_path.exists():
        runs_path.write_text("", encoding="utf-8")

    make_retriever = retriever_factory or _default_retriever_factory
    retrievers: dict[str, QARetriever] = {}
    base_generator: GeneratorProvider = (
        generator_factory()
        if generator_factory is not None
        else create_generator(
            config.provider,
            dry_run=config.dry_run,
            max_output_tokens=config.max_output_tokens,
        )
    )
    generator: GeneratorProvider = (
        BudgetedGenerator(
            base_generator,
            max_total_llm_calls=config.max_total_llm_calls,
            max_total_tokens=config.max_total_tokens,
            max_output_tokens=config.max_output_tokens,
        )
        if (config.max_total_llm_calls is not None or config.max_total_tokens is not None)
        and not config.dry_run
        else base_generator
    )
    model_name = "deterministic-fake-v1" if config.dry_run else model_for_provider(config.provider)

    all_runs = list(existing_runs)
    session_llm_calls = 0
    session_tokens = 0
    budget_stopped = False

    for q in selected:
        if budget_stopped:
            break
        if q.repository not in retrievers:
            retrievers[q.repository] = make_retriever(q.repository, config)
        retriever = retrievers[q.repository]
        repo_root = config.repo_roots[q.repository]

        for mode in config.modes:
            if config.target_pairs is not None and (q.question_id, mode) not in config.target_pairs:
                continue
            if (
                config.max_total_llm_calls is not None
                and session_llm_calls >= config.max_total_llm_calls
            ) or (
                config.max_total_tokens is not None
                and session_tokens >= config.max_total_tokens
            ):
                budget_stopped = True
                break
            if config.resume and (q.question_id, mode, b_hash) in completed_keys:
                continue

            provenance = {
                "runner_version": RUNNER_VERSION,
                "benchmark_hash": b_hash,
                "reporag_commit": reporag_commit,
                "reporag_dirty": reporag_dirty,
                "index_fingerprint": retriever.fingerprint(config.retrieval_method),
                "provider": "fake" if config.dry_run else config.provider,
                "model": model_name,
                "retrieval_method": config.retrieval_method,
                "evidence_scope": config.evidence_scope,
                "context_k": config.context_k,
                "max_output_tokens": config.max_output_tokens,
                "timeout_seconds": (
                    DEFAULT_DEEPSEEK_TIMEOUT_SECONDS
                    if config.provider == "deepseek" and not config.dry_run
                    else None
                ),
                "max_retries": (
                    DEFAULT_DEEPSEEK_MAX_RETRIES
                    if config.provider == "deepseek" and not config.dry_run
                    else None
                ),
                "verification_version": VerificationConfig().verification_version,
                "max_claims": VerificationConfig().max_claims,
                "verification_batch_size": VerificationConfig().verification_batch_size,
                "claim_extraction_reasoning_effort": (
                    VerificationConfig().claim_extraction_reasoning_effort
                    if config.provider == "deepseek" and not config.dry_run
                    else None
                ),
                "python_version": sys.version.split()[0],
                "timestamp_utc": datetime.now(UTC).isoformat().replace("+00:00", "Z"),
            }

            started = perf_counter()
            try:
                if mode == "standard":
                    qa_cfg = replace(
                        DEFAULT_QA_CONFIG,
                        default_retrieval_method=config.retrieval_method,
                        default_context_k=config.context_k,
                        evidence_scope=config.evidence_scope,
                        generation_provider=config.provider,
                        generation_model=model_name,
                        max_output_tokens=config.max_output_tokens,
                    )
                    res = answer_question(
                        q.question,
                        retriever,
                        generator,
                        retrieval_method=config.retrieval_method,
                        context_k=config.context_k,
                        dry_run=config.dry_run,
                        config=qa_cfg,
                        generation_provider=config.provider,
                        generation_model=model_name,
                    )
                    record = EvaluationRunRecord(
                        question_id=q.question_id,
                        repository=q.repository,
                        commit_hash=q.commit_hash,
                        question_type=q.question_type,
                        mode="standard",
                        status="completed" if res.evidence else "insufficient_evidence",
                        error=None,
                        original_answer=res.answer_text,
                        final_answer=res.answer_text,
                        abstained=not bool(res.evidence),
                        revised=False,
                        cited_source_ids=res.cited_source_ids,
                        unknown_source_ids=res.unknown_source_ids,
                        citations_valid=res.citations_valid,
                        retrieved_evidence=tuple(
                            EvidenceRecord(
                                source_id=e.source_id,
                                file_path=e.file_path,
                                start_line=e.start_line,
                                end_line=e.end_line,
                                symbol_name=e.symbol_name,
                            )
                            for e in res.evidence
                        ),
                        llm_calls=0 if (config.dry_run or not res.evidence) else 1,
                        tool_calls=0,
                        usage=res.usage,
                        latency_seconds=perf_counter() - started,
                        provenance=provenance,
                    )
                elif mode == "agent":
                    explorer = RepositoryExplorer(
                        repo_root,
                        retriever,
                        expected_repository=q.repository,
                        expected_commit_hash=q.commit_hash,
                        evidence_store=EvidenceStore(),
                    )
                    agent_cfg = AgentConfig(
                        default_retrieval_method=config.retrieval_method,
                        evidence_scope=config.evidence_scope,
                    )
                    res = run_agent_qa(
                        q.question,
                        explorer,
                        generator,
                        question_id=q.question_id,
                        config=agent_cfg,
                    )
                    record = EvaluationRunRecord(
                        question_id=q.question_id,
                        repository=q.repository,
                        commit_hash=q.commit_hash,
                        question_type=q.question_type,
                        mode="agent",
                        status=res.status,
                        error=None,
                        original_answer=res.answer_text,
                        final_answer=res.answer_text,
                        abstained=res.status == "insufficient_evidence",
                        revised=False,
                        cited_source_ids=res.cited_source_ids,
                        unknown_source_ids=res.unknown_source_ids,
                        citations_valid=res.citations_valid,
                        retrieved_evidence=tuple(
                            EvidenceRecord(
                                source_id=e.source_id,
                                file_path=e.file_path,
                                start_line=e.start_line,
                                end_line=e.end_line,
                                symbol_name=e.symbol_name,
                            )
                            for e in res.evidence
                        ),
                        llm_calls=res.trace.llm_calls,
                        tool_calls=res.trace.tool_calls,
                        usage=res.usage,
                        latency_seconds=perf_counter() - started,
                        provenance=provenance,
                        agent_trace=res.trace.to_dict(),
                    )
                else:
                    explorer = RepositoryExplorer(
                        repo_root,
                        retriever,
                        expected_repository=q.repository,
                        expected_commit_hash=q.commit_hash,
                        evidence_store=EvidenceStore(),
                    )
                    agent_cfg = AgentConfig(
                        default_retrieval_method=config.retrieval_method,
                        evidence_scope=config.evidence_scope,
                    )
                    res = run_verified_agent_qa(
                        q.question,
                        explorer,
                        generator,
                        question_id=q.question_id,
                        agent_config=agent_cfg,
                        verification_config=VerificationConfig(),
                    )
                    record = EvaluationRunRecord(
                        question_id=q.question_id,
                        repository=q.repository,
                        commit_hash=q.commit_hash,
                        question_type=q.question_type,
                        mode="agent_verified",
                        status=res.status,
                        error=res.verification_report.unverified_reason
                        if res.status == "verification_failed"
                        else None,
                        original_answer=res.original_answer_text,
                        final_answer=res.final_answer_text,
                        abstained=res.abstained,
                        revised=res.revised,
                        cited_source_ids=res.cited_source_ids,
                        unknown_source_ids=res.unknown_source_ids,
                        citations_valid=res.citations_valid,
                        retrieved_evidence=tuple(
                            EvidenceRecord(
                                source_id=e.source_id,
                                file_path=e.file_path,
                                start_line=e.start_line,
                                end_line=e.end_line,
                                symbol_name=e.symbol_name,
                            )
                            for e in res.evidence
                        ),
                        llm_calls=res.agent_result.trace.llm_calls
                        + res.verification_report.llm_calls,
                        tool_calls=res.agent_result.trace.tool_calls,
                        usage=res.total_usage,
                        latency_seconds=perf_counter() - started,
                        provenance=provenance,
                        agent_trace=res.agent_result.trace.to_dict(),
                        verification_report=res.verification_report.to_dict(),
                    )
            except Exception as exc:
                record = EvaluationRunRecord(
                    question_id=q.question_id,
                    repository=q.repository,
                    commit_hash=q.commit_hash,
                    question_type=q.question_type,
                    mode=mode,
                    status="failed",
                    error=f"{exc.__class__.__name__}: {exc}",
                    original_answer="",
                    final_answer="",
                    abstained=False,
                    revised=False,
                    cited_source_ids=(),
                    unknown_source_ids=(),
                    citations_valid=False,
                    retrieved_evidence=(),
                    llm_calls=0,
                    tool_calls=0,
                    usage=None,
                    latency_seconds=perf_counter() - started,
                    provenance=provenance,
                )

            with runs_path.open("a", encoding="utf-8") as fh:
                fh.write(record.to_json() + "\n")
            all_runs.append(record)
            completed_keys.add((q.question_id, mode, b_hash))
            session_llm_calls += record.llm_calls
            if isinstance(record.usage, dict):
                tot = record.usage.get("total_tokens")
                if isinstance(tot, int) and not isinstance(tot, bool):
                    session_tokens += tot

    artifacts = write_summary_artifacts(config.output_dir, all_runs, all_questions)
    artifacts["runs_jsonl"] = runs_path
    return all_runs, artifacts
