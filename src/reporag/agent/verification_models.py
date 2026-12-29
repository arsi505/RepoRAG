"""Typed models for claim-level evidence verification in RepoRAG-Agent."""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass
from typing import Any, Literal

from reporag.qa.models import Evidence

from .models import AgentQAResult


VerificationStatus = Literal["SUPPORTED", "PARTIALLY_SUPPORTED", "UNSUPPORTED"]

VERIFICATION_STATUSES: frozenset[str] = frozenset(
    {"SUPPORTED", "PARTIALLY_SUPPORTED", "UNSUPPORTED"}
)


@dataclass(frozen=True, slots=True)
class VerificationConfig:
    """Bounded configuration for claim-level evidence verification."""

    max_claims: int = 40
    verification_batch_size: int = 12
    max_evidence_chars_per_claim: int = 8_000
    max_verification_llm_calls: int = 8
    max_format_retries: int = 1
    verification_version: str = "reporag-verify-v3"
    prompt_version: str = "reporag-verify-prompt-v1"
    claim_extraction_reasoning_effort: str | None = "none"

    def __post_init__(self) -> None:
        if self.max_claims <= 0:
            raise ValueError("max_claims must be positive")
        if self.verification_batch_size <= 0:
            raise ValueError("verification_batch_size must be positive")
        if self.max_evidence_chars_per_claim <= 0:
            raise ValueError("max_evidence_chars_per_claim must be positive")
        if self.max_verification_llm_calls <= 0:
            raise ValueError("max_verification_llm_calls must be positive")
        if self.max_format_retries < 0:
            raise ValueError("max_format_retries must be non-negative")

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


DEFAULT_VERIFICATION_CONFIG = VerificationConfig()


@dataclass(frozen=True, slots=True)
class AtomicClaim:
    """One atomic factual claim extracted from a generated answer."""

    claim_id: str
    text: str
    cited_source_ids: tuple[str, ...]

    def to_dict(self) -> dict[str, Any]:
        return {
            "claim_id": self.claim_id,
            "text": self.text,
            "cited_source_ids": list(self.cited_source_ids),
        }


@dataclass(frozen=True, slots=True)
class DeterministicFindings:
    """Objective provenance checks separated from model-based judgments."""

    cited_source_ids: tuple[str, ...]
    valid_source_ids: tuple[str, ...]
    unknown_source_ids: tuple[str, ...]
    missing_citation: bool
    mentioned_files: tuple[str, ...]
    unmatched_files: tuple[str, ...]
    mentioned_symbols: tuple[str, ...]
    unmatched_symbols: tuple[str, ...]
    mentioned_line_ranges: tuple[tuple[int, int], ...]
    mismatched_line_ranges: tuple[tuple[int, int], ...]
    has_provenance_mismatch: bool

    def to_dict(self) -> dict[str, Any]:
        return {
            "cited_source_ids": list(self.cited_source_ids),
            "valid_source_ids": list(self.valid_source_ids),
            "unknown_source_ids": list(self.unknown_source_ids),
            "missing_citation": self.missing_citation,
            "mentioned_files": list(self.mentioned_files),
            "unmatched_files": list(self.unmatched_files),
            "mentioned_symbols": list(self.mentioned_symbols),
            "unmatched_symbols": list(self.unmatched_symbols),
            "mentioned_line_ranges": [list(r) for r in self.mentioned_line_ranges],
            "mismatched_line_ranges": [list(r) for r in self.mismatched_line_ranges],
            "has_provenance_mismatch": self.has_provenance_mismatch,
        }


@dataclass(frozen=True, slots=True)
class ClaimVerification:
    """Verification outcome for one atomic claim."""

    claim_id: str
    claim_text: str
    cited_source_ids: tuple[str, ...]
    evidence_spans: tuple[str, ...]
    status: VerificationStatus
    explanation: str
    deterministic_findings: DeterministicFindings

    def to_dict(self) -> dict[str, Any]:
        return {
            "claim_id": self.claim_id,
            "claim_text": self.claim_text,
            "cited_source_ids": list(self.cited_source_ids),
            "evidence_spans": list(self.evidence_spans),
            "status": self.status,
            "explanation": self.explanation,
            "deterministic_findings": self.deterministic_findings.to_dict(),
        }


@dataclass(frozen=True, slots=True)
class VerificationReport:
    """Auditable claim-level verification report for one answer."""

    verification_status: str
    total_claims: int
    supported_count: int
    partially_supported_count: int
    unsupported_count: int
    claims: tuple[ClaimVerification, ...]
    unverified_reason: str | None = None
    claims_truncated: bool = False
    unverified_claim_count: int = 0
    llm_calls: int = 0
    usage: dict[str, int] | None = None
    latency_seconds: float = 0.0

    def to_dict(self) -> dict[str, Any]:
        return {
            "verification_status": self.verification_status,
            "total_claims": self.total_claims,
            "supported_count": self.supported_count,
            "partially_supported_count": self.partially_supported_count,
            "unsupported_count": self.unsupported_count,
            "claims": [claim.to_dict() for claim in self.claims],
            "unverified_reason": self.unverified_reason,
            "claims_truncated": self.claims_truncated,
            "unverified_claim_count": self.unverified_claim_count,
            "llm_calls": self.llm_calls,
            "usage": self.usage,
            "latency_seconds": round(self.latency_seconds, 6),
        }

    def to_json(self) -> str:
        return json.dumps(self.to_dict(), sort_keys=True, ensure_ascii=False)


@dataclass(frozen=True, slots=True)
class VerifiedAgentQAResult:
    """Complete result of RepoRAG-Agent with claim-level evidence verification."""

    question_id: str
    question: str
    original_answer_text: str
    final_answer_text: str
    revised: bool
    abstained: bool
    status: str
    evidence: tuple[Evidence, ...]
    cited_source_ids: tuple[str, ...]
    unknown_source_ids: tuple[str, ...]
    citations_valid: bool
    verification_report: VerificationReport
    agent_result: AgentQAResult
    total_usage: dict[str, int] | None = None
    total_latency_seconds: float = 0.0
