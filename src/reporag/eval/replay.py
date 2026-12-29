"""Reusable isolated replay of claim-level verification from a saved runs.jsonl record."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

from reporag.agent import (
    AgentConfig,
    AgentQAResult,
    AgentTrace,
    VerificationConfig,
    VerifiedAgentQAResult,
    verify_agent_result,
)
from reporag.chunking.writer import chunk_filename
from reporag.generation.deepseek_provider import (
    DEFAULT_DEEPSEEK_MAX_RETRIES,
    DEFAULT_DEEPSEEK_TIMEOUT_SECONDS,
    DeepSeekProvider,
)
from reporag.generation.environment import load_local_environment
from reporag.generation.protocol import GeneratorProvider
from reporag.ingestion.repository import git_metadata
from reporag.qa.citations import parse_source_ids
from reporag.qa.models import Evidence

from .dataset import load_benchmark
from .runner import BudgetedGenerator


class ReplayError(RuntimeError):
    """Raised when a saved run cannot be reconstructed faithfully for replay."""


def _load_indexed_chunks(
    repository: str, chunks_root: Path = Path("data/chunks")
) -> dict[tuple[str, int, int], dict[str, Any]]:
    chunks_path = chunks_root / chunk_filename(repository)
    if not chunks_path.is_file():
        return {}
    indexed: dict[tuple[str, int, int], dict[str, Any]] = {}
    for line in chunks_path.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        item = json.loads(line)
        key = (
            str(item["file_path"]).replace("\\", "/"),
            int(item["start_line"]),
            int(item["end_line"]),
        )
        indexed[key] = item
    return indexed


def load_run_record(runs_jsonl: Path, question_id: str, mode: str = "agent_verified") -> dict[str, Any]:
    if not runs_jsonl.is_file():
        raise ReplayError(f"Runs file does not exist: {runs_jsonl}")
    matches = [
        json.loads(line)
        for line in runs_jsonl.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    found = [
        row for row in matches if row.get("question_id") == question_id and row.get("mode") == mode
    ]
    if not found:
        raise ReplayError(f"No record found for question_id={question_id!r}, mode={mode!r}")
    return found[-1]


def reconstruct_evidence(
    record: dict[str, Any],
    repo_root: Path,
    *,
    chunks_root: Path = Path("data/chunks"),
) -> tuple[Evidence, ...]:
    """Reconstruct every saved evidence item from indexed chunks or verified repo checkout."""

    resolved_root = repo_root.expanduser().resolve()
    if not resolved_root.is_dir():
        raise ReplayError(f"Repository directory does not exist: {resolved_root}")

    actual_commit, _branch = git_metadata(resolved_root)
    expected_commit = record.get("commit_hash")
    if expected_commit is not None and actual_commit != expected_commit:
        raise ReplayError(
            f"Repository commit mismatch: expected {expected_commit}, got {actual_commit}"
        )

    repository = str(record["repository"])
    indexed_chunks = _load_indexed_chunks(repository, chunks_root)
    reconstructed: list[Evidence] = []

    for item in record.get("retrieved_evidence", ()):
        source_id = str(item["source_id"])
        file_path = str(item["file_path"]).replace("\\", "/")
        start_line = int(item["start_line"])
        end_line = int(item["end_line"])
        symbol_name = item.get("symbol_name")

        chunk_hit = indexed_chunks.get((file_path, start_line, end_line))
        if chunk_hit is not None:
            content = str(chunk_hit["content"])
            language = str(chunk_hit.get("language", "text"))
            chunk_type = str(chunk_hit.get("chunk_type", "chunk"))
            chunk_id = str(chunk_hit.get("chunk_id", f"replay:{source_id}"))
            parent_symbol = chunk_hit.get("parent_symbol")
            if symbol_name is None:
                symbol_name = chunk_hit.get("symbol_name")
        else:
            target = (resolved_root / file_path).resolve()
            try:
                target.relative_to(resolved_root)
            except ValueError as exc:
                raise ReplayError(f"Evidence path escapes repository root: {file_path}") from exc
            if not target.is_file():
                raise ReplayError(f"Evidence file not found on disk: {file_path}")
            lines = target.read_text(encoding="utf-8").splitlines()
            if start_line <= 0 or end_line < start_line or end_line > len(lines):
                raise ReplayError(
                    f"Evidence line range {start_line}-{end_line} out of bounds for {file_path} ({len(lines)} lines)"
                )
            content = "\n".join(lines[start_line - 1 : end_line])
            language = target.suffix.lstrip(".") or "text"
            chunk_type = "file_span"
            chunk_id = f"replay:{file_path}:{start_line}-{end_line}"
            parent_symbol = None

        reconstructed.append(
            Evidence(
                source_id=source_id,
                chunk_id=chunk_id,
                retrieval_rank=len(reconstructed) + 1,
                repository=repository,
                file_path=file_path,
                language=language,
                chunk_type=chunk_type,
                symbol_name=symbol_name,
                parent_symbol=parent_symbol,
                start_line=start_line,
                end_line=end_line,
                content=content,
            )
        )

    draft_answer = str(record.get("original_answer", ""))
    cited_in_draft = set(parse_source_ids(draft_answer)) | set(record.get("cited_source_ids", ()))
    recovered_ids = {ev.source_id for ev in reconstructed}
    missing = sorted(cited_in_draft - recovered_ids)
    if missing:
        raise ReplayError(f"Reconstructed evidence is missing cited source IDs: {missing}")

    return tuple(reconstructed)


def replay_verification(
    *,
    runs_jsonl: Path,
    benchmark_path: Path,
    question_id: str,
    repo_root: Path,
    generator: GeneratorProvider,
    mode: str = "agent_verified",
    max_output_tokens: int = 4096,
    max_total_llm_calls: int = 6,
    max_total_tokens: int = 40_000,
    chunks_root: Path = Path("data/chunks"),
) -> VerifiedAgentQAResult:
    """Replay claim-level verification for one saved run without repeating exploration."""

    record = load_run_record(runs_jsonl, question_id, mode=mode)
    questions = {q.question_id: q for q in load_benchmark(benchmark_path)}
    question_text = (
        questions[question_id].question
        if question_id in questions
        else str((record.get("agent_trace") or {}).get("question", question_id))
    )
    evidence = reconstruct_evidence(record, repo_root, chunks_root=chunks_root)
    draft_answer = str(record.get("original_answer", ""))

    trace = AgentTrace(
        question_id=question_id,
        question=question_text,
        repository=str(record["repository"]),
        commit_hash=record.get("commit_hash"),
        config=AgentConfig().to_dict(),
        steps=(),
        stopping_reason="replay",
        status="completed",
        llm_calls=0,
        tool_calls=0,
        total_usage=None,
        total_latency_seconds=0.0,
    )
    agent_result = AgentQAResult(
        question_id=question_id,
        question=question_text,
        answer_text=draft_answer,
        status="completed",
        stopping_reason="replay",
        evidence=evidence,
        cited_source_ids=tuple(record.get("cited_source_ids", ())),
        unknown_source_ids=tuple(record.get("unknown_source_ids", ())),
        citations_valid=bool(record.get("citations_valid", False)),
        context_text="\n\n".join(ev.content for ev in evidence),
        trace=trace,
    )

    budgeted = BudgetedGenerator(
        generator,
        max_total_llm_calls=max_total_llm_calls,
        max_total_tokens=max_total_tokens,
        max_output_tokens=max_output_tokens,
    )
    return verify_agent_result(agent_result, budgeted, config=VerificationConfig())


def main(arguments: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Replay isolated claim-level verification for a saved run."
    )
    parser.add_argument("--runs", type=Path, default=Path("results/pilot_v2/runs.jsonl"))
    parser.add_argument("--benchmark", type=Path, default=Path("evaluation/benchmark_v1.jsonl"))
    parser.add_argument("--question-id", required=True)
    parser.add_argument("--repo-root", type=Path, required=True)
    parser.add_argument("--output", type=Path, default=None)
    parser.add_argument("--max-output-tokens", type=int, default=4096)
    parser.add_argument("--max-total-llm-calls", type=int, default=6)
    parser.add_argument("--max-total-tokens", type=int, default=40_000)
    options = parser.parse_args(arguments)

    load_local_environment()
    provider = DeepSeekProvider(
        max_output_tokens=options.max_output_tokens,
        timeout_seconds=DEFAULT_DEEPSEEK_TIMEOUT_SECONDS,
        max_retries=DEFAULT_DEEPSEEK_MAX_RETRIES,
    )
    result = replay_verification(
        runs_jsonl=options.runs,
        benchmark_path=options.benchmark,
        question_id=options.question_id,
        repo_root=options.repo_root,
        generator=provider,
        max_output_tokens=options.max_output_tokens,
        max_total_llm_calls=options.max_total_llm_calls,
        max_total_tokens=options.max_total_tokens,
    )
    payload = {
        "question_id": result.question_id,
        "status": result.status,
        "revised": result.revised,
        "abstained": result.abstained,
        "citations_valid": result.citations_valid,
        "cited_source_ids": list(result.cited_source_ids),
        "verification_report": result.verification_report.to_dict(),
        "original_answer": result.original_answer_text,
        "final_answer": result.final_answer_text,
    }
    text = json.dumps(payload, indent=2, ensure_ascii=False)
    if options.output is not None:
        options.output.parent.mkdir(parents=True, exist_ok=True)
        options.output.write_text(text, encoding="utf-8")
    print(text)
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
