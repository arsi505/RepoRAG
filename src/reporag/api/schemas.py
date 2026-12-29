"""Validated HTTP request and response models."""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from reporag.qa.config import DEFAULT_QA_CONFIG


ExecutionMode = Literal["standard", "agent", "agent_verified"]
RetrievalMethod = Literal["vector", "bm25", "hybrid", "reranked"]
EvidenceScope = Literal["all", "code", "docs"]
GenerationProvider = Literal["deepseek", "gemini", "openai"]


class QARequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    repository: str = Field(min_length=1)
    question: str = Field(min_length=1)
    mode: ExecutionMode = "standard"
    retrieval_method: RetrievalMethod = DEFAULT_QA_CONFIG.default_retrieval_method
    evidence_scope: EvidenceScope = DEFAULT_QA_CONFIG.evidence_scope
    provider: GenerationProvider = DEFAULT_QA_CONFIG.generation_provider
    context_k: int = Field(default=DEFAULT_QA_CONFIG.default_context_k, gt=0)
    max_output_tokens: int = Field(
        default=DEFAULT_QA_CONFIG.max_output_tokens,
        gt=0,
    )


class SourceResponse(BaseModel):
    id: str
    file_path: str
    symbol: str | None
    parent_symbol: str | None
    start_line: int
    end_line: int
    language: str
    chunk_type: str
    retrieval_rank: int
    content: str


class AgentStepSummary(BaseModel):
    step_number: int
    action_type: str
    tool_name: str | None = None
    arguments: dict[str, Any] = Field(default_factory=dict)
    tool_success: bool | None = None
    observation_summary: str
    new_evidence_ids: list[str] = Field(default_factory=list)
    latency_seconds: float


class AgentTraceSummary(BaseModel):
    stopping_reason: str
    status: str
    llm_calls: int
    tool_calls: int
    total_latency_seconds: float
    steps: list[AgentStepSummary] = Field(default_factory=list)


class ClaimVerificationSummary(BaseModel):
    claim_id: str
    claim_text: str
    cited_source_ids: list[str] = Field(default_factory=list)
    evidence_spans: list[str] = Field(default_factory=list)
    status: Literal["SUPPORTED", "PARTIALLY_SUPPORTED", "UNSUPPORTED"]
    explanation: str
    has_provenance_mismatch: bool
    unmatched_files: list[str] = Field(default_factory=list)
    unmatched_symbols: list[str] = Field(default_factory=list)
    mismatched_line_ranges: list[list[int]] = Field(default_factory=list)


class VerificationSummary(BaseModel):
    verification_status: str
    total_claims: int
    supported_count: int
    partially_supported_count: int
    unsupported_count: int
    revised: bool
    abstained: bool
    unverified_reason: str | None = None
    claims: list[ClaimVerificationSummary] = Field(default_factory=list)


class QAResponse(BaseModel):
    question: str
    repository: str
    mode: ExecutionMode = "standard"
    status: str = "completed"
    retrieval_method: RetrievalMethod
    evidence_scope: EvidenceScope
    provider: GenerationProvider
    model: str
    answer: str
    citations_valid: bool
    cited_source_ids: list[str]
    generation_latency_seconds: float | None
    usage: dict[str, Any] | None
    sources: list[SourceResponse]
    agent_trace: AgentTraceSummary | None = None
    verification: VerificationSummary | None = None


class HealthResponse(BaseModel):
    status: Literal["ok"]
    service: Literal["RepoRAG"]


class ErrorResponse(BaseModel):
    detail: str
    code: str
