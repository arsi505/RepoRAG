"""Benchmark JSONL loading, hashing, and repository/span validation."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Sequence

from reporag.ingestion.repository import git_metadata

from .models import BenchmarkQuestion, GoldSpan, SUPPORTED_QUESTION_TYPES


class DatasetValidationError(ValueError):
    """Raised when a benchmark dataset fails schema or repository validation."""


def benchmark_sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def load_benchmark(path: Path) -> tuple[BenchmarkQuestion, ...]:
    if not path.is_file():
        raise DatasetValidationError(f"Benchmark file does not exist: {path}")

    questions: list[BenchmarkQuestion] = []
    seen_ids: set[str] = set()
    for line_no, raw_line in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1):
        stripped = raw_line.strip()
        if not stripped:
            continue
        try:
            item = json.loads(stripped)
        except json.JSONDecodeError as exc:
            raise DatasetValidationError(
                f"Invalid JSON at line {line_no}: {exc.msg}"
            ) from exc
        if not isinstance(item, dict):
            raise DatasetValidationError(f"Line {line_no} must be a JSON object")

        qid = str(item.get("question_id", "")).strip()
        if not qid:
            raise DatasetValidationError(f"Line {line_no} missing question_id")
        if qid in seen_ids:
            raise DatasetValidationError(f"Duplicate question_id: {qid}")
        seen_ids.add(qid)

        qtype = item.get("question_type")
        if qtype not in SUPPORTED_QUESTION_TYPES:
            raise DatasetValidationError(
                f"Invalid question_type for {qid}: {qtype!r}"
            )

        gold_facts = tuple(str(f).strip() for f in item.get("gold_facts", []) if str(f).strip())
        if not gold_facts:
            raise DatasetValidationError(f"Question {qid} must have at least one gold_fact")

        raw_spans = item.get("gold_spans", [])
        if not isinstance(raw_spans, list) or not raw_spans:
            raise DatasetValidationError(f"Question {qid} must have at least one gold_span")
        gold_spans = tuple(
            GoldSpan(
                file_path=str(span["file_path"]).replace("\\", "/"),
                start_line=int(span["start_line"]),
                end_line=int(span["end_line"]),
            )
            for span in raw_spans
        )

        questions.append(
            BenchmarkQuestion(
                question_id=qid,
                repository=str(item["repository"]).strip(),
                commit_hash=str(item["commit_hash"]).strip(),
                question_type=qtype,
                question=str(item["question"]).strip(),
                reference_answer=str(item["reference_answer"]).strip(),
                gold_facts=gold_facts,
                gold_spans=gold_spans,
                symbols=tuple(str(s) for s in item.get("symbols", [])),
                explanation=str(item.get("explanation", "")).strip(),
                validation_evidence=str(item.get("validation_evidence", "")).strip(),
                review_status=str(item.get("review_status", "")).strip(),
            )
        )

    if not questions:
        raise DatasetValidationError("Benchmark dataset is empty")
    return tuple(questions)


def validate_benchmark_against_repos(
    questions: Sequence[BenchmarkQuestion],
    repo_roots: dict[str, Path],
) -> None:
    """Verify commit hashes and gold file/line spans against actual repository checkouts."""

    for q in questions:
        root = repo_roots.get(q.repository)
        if root is None or not root.is_dir():
            raise DatasetValidationError(
                f"Missing repository directory for {q.question_id}: {q.repository}"
            )
        commit_hash, _branch = git_metadata(root)
        if commit_hash != q.commit_hash:
            raise DatasetValidationError(
                f"Commit mismatch for {q.question_id} ({q.repository}): "
                f"expected {q.commit_hash}, got {commit_hash}"
            )
        for span in q.gold_spans:
            target = (root / span.file_path).resolve()
            try:
                target.relative_to(root.resolve())
            except ValueError as exc:
                raise DatasetValidationError(
                    f"Gold span escapes repo root in {q.question_id}: {span.file_path}"
                ) from exc
            if not target.is_file():
                raise DatasetValidationError(
                    f"Gold span file not found for {q.question_id}: {span.file_path}"
                )
            lines = target.read_text(encoding="utf-8").splitlines()
            if span.end_line > len(lines):
                raise DatasetValidationError(
                    f"Gold span end_line {span.end_line} exceeds {len(lines)} lines "
                    f"in {span.file_path} ({q.question_id})"
                )
