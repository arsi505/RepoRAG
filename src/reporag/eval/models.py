"""Typed models for benchmark datasets, evaluation runs, and human labels."""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass
from typing import Any, Literal


QuestionType = Literal["local", "cross_file", "multi_hop"]
EvaluationMode = Literal["standard", "agent", "agent_verified"]

SUPPORTED_QUESTION_TYPES: frozenset[str] = frozenset(
    {"local", "cross_file", "multi_hop"}
)
SUPPORTED_EVALUATION_MODES: tuple[EvaluationMode, ...] = (
    "standard",
    "agent",
    "agent_verified",
)
FAILURE_CATEGORIES: tuple[str, ...] = (
    "retrieval_failure",
    "navigation_failure",
    "reasoning_failure",
    "missing_or_incorrect_citation",
    "unsupported_claim",
    "premature_stopping",
    "unnecessary_exploration",
    "verification_false_acceptance",
    "verification_false_rejection",
    "provider_or_runtime_failure",
)


@dataclass(frozen=True, slots=True)
class GoldSpan:
    file_path: str
    start_line: int
    end_line: int

    def __post_init__(self) -> None:
        if not self.file_path.strip():
            raise ValueError("GoldSpan.file_path must not be empty")
        if self.start_line <= 0 or self.end_line < self.start_line:
            raise ValueError("GoldSpan line range must satisfy 1 <= start_line <= end_line")

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True, slots=True)
class BenchmarkQuestion:
    question_id: str
    repository: str
    commit_hash: str
    question_type: QuestionType
    question: str
    reference_answer: str
    gold_facts: tuple[str, ...]
    gold_spans: tuple[GoldSpan, ...]
    symbols: tuple[str, ...]
    explanation: str
    validation_evidence: str
    review_status: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "question_id": self.question_id,
            "repository": self.repository,
            "commit_hash": self.commit_hash,
            "question_type": self.question_type,
            "question": self.question,
            "reference_answer": self.reference_answer,
            "gold_facts": list(self.gold_facts),
            "gold_spans": [span.to_dict() for span in self.gold_spans],
            "symbols": list(self.symbols),
            "explanation": self.explanation,
            "validation_evidence": self.validation_evidence,
            "review_status": self.review_status,
        }


@dataclass(frozen=True, slots=True)
class EvidenceRecord:
    source_id: str
    file_path: str
    start_line: int
    end_line: int
    symbol_name: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True, slots=True)
class EvaluationRunRecord:
    question_id: str
    repository: str
    commit_hash: str
    question_type: QuestionType
    mode: EvaluationMode
    status: str
    error: str | None
    original_answer: str
    final_answer: str
    abstained: bool
    revised: bool
    cited_source_ids: tuple[str, ...]
    unknown_source_ids: tuple[str, ...]
    citations_valid: bool
    retrieved_evidence: tuple[EvidenceRecord, ...]
    llm_calls: int
    tool_calls: int
    usage: dict[str, int] | None
    latency_seconds: float
    provenance: dict[str, Any]
    agent_trace: dict[str, Any] | None = None
    verification_report: dict[str, Any] | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "question_id": self.question_id,
            "repository": self.repository,
            "commit_hash": self.commit_hash,
            "question_type": self.question_type,
            "mode": self.mode,
            "status": self.status,
            "error": self.error,
            "original_answer": self.original_answer,
            "final_answer": self.final_answer,
            "abstained": self.abstained,
            "revised": self.revised,
            "cited_source_ids": list(self.cited_source_ids),
            "unknown_source_ids": list(self.unknown_source_ids),
            "citations_valid": self.citations_valid,
            "retrieved_evidence": [item.to_dict() for item in self.retrieved_evidence],
            "llm_calls": self.llm_calls,
            "tool_calls": self.tool_calls,
            "usage": self.usage,
            "latency_seconds": round(self.latency_seconds, 6),
            "provenance": self.provenance,
            "agent_trace": self.agent_trace,
            "verification_report": self.verification_report,
        }

    def to_json(self) -> str:
        return json.dumps(self.to_dict(), sort_keys=True, ensure_ascii=False)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "EvaluationRunRecord":
        return cls(
            question_id=str(data["question_id"]),
            repository=str(data["repository"]),
            commit_hash=str(data["commit_hash"]),
            question_type=data["question_type"],
            mode=data["mode"],
            status=str(data["status"]),
            error=data.get("error"),
            original_answer=str(data.get("original_answer", "")),
            final_answer=str(data.get("final_answer", "")),
            abstained=bool(data.get("abstained", False)),
            revised=bool(data.get("revised", False)),
            cited_source_ids=tuple(str(x) for x in data.get("cited_source_ids", ())),
            unknown_source_ids=tuple(str(x) for x in data.get("unknown_source_ids", ())),
            citations_valid=bool(data.get("citations_valid", False)),
            retrieved_evidence=tuple(
                EvidenceRecord(
                    source_id=str(ev["source_id"]),
                    file_path=str(ev["file_path"]),
                    start_line=int(ev["start_line"]),
                    end_line=int(ev["end_line"]),
                    symbol_name=ev.get("symbol_name"),
                )
                for ev in data.get("retrieved_evidence", ())
            ),
            llm_calls=int(data.get("llm_calls", 0)),
            tool_calls=int(data.get("tool_calls", 0)),
            usage=data.get("usage"),
            latency_seconds=float(data.get("latency_seconds", 0.0)),
            provenance=dict(data.get("provenance", {})),
            agent_trace=data.get("agent_trace"),
            verification_report=data.get("verification_report"),
        )


@dataclass(frozen=True, slots=True)
class HumanLabelRecord:
    """Independent human evaluation record (kept separate from verifier verdicts)."""

    question_id: str
    mode: EvaluationMode
    gold_fact_hits: tuple[bool, ...]
    claim_labels: tuple[str, ...]
    failure_category: str | None = None
    notes: str = ""
