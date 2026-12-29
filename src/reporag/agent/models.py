"""Structured models, configuration, and trace serialization for RepoRAG-Agent."""

from __future__ import annotations

import hashlib
import json
from dataclasses import asdict, dataclass
from typing import Any

from reporag.qa.config import SUPPORTED_EVIDENCE_SCOPES, SUPPORTED_METHODS
from reporag.qa.models import Evidence


AGENT_VERSION = "reporag-agent-v1"
AGENT_PROMPT_VERSION = "reporag-agent-prompt-v1"
DEFAULT_MAX_STEPS = 5
DEFAULT_MAX_TOOL_CALLS = 8
DEFAULT_MAX_FORMAT_RETRIES = 1
DEFAULT_NO_NEW_EVIDENCE_PATIENCE = 2


@dataclass(frozen=True, slots=True)
class AgentConfig:
    """Bounded configuration for single-agent repository exploration."""

    max_steps: int = DEFAULT_MAX_STEPS
    max_tool_calls: int = DEFAULT_MAX_TOOL_CALLS
    max_format_retries: int = DEFAULT_MAX_FORMAT_RETRIES
    no_new_evidence_patience: int = DEFAULT_NO_NEW_EVIDENCE_PATIENCE
    default_retrieval_method: str = "hybrid"
    evidence_scope: str = "all"
    agent_version: str = AGENT_VERSION
    prompt_version: str = AGENT_PROMPT_VERSION

    def __post_init__(self) -> None:
        if self.max_steps <= 0:
            raise ValueError("max_steps must be positive")
        if self.max_tool_calls <= 0:
            raise ValueError("max_tool_calls must be positive")
        if self.max_format_retries < 0:
            raise ValueError("max_format_retries must be non-negative")
        if self.no_new_evidence_patience <= 0:
            raise ValueError("no_new_evidence_patience must be positive")
        if self.default_retrieval_method not in SUPPORTED_METHODS:
            raise ValueError(
                f"Unsupported default_retrieval_method: {self.default_retrieval_method}"
            )
        if self.evidence_scope not in SUPPORTED_EVIDENCE_SCOPES:
            raise ValueError(f"Unsupported evidence_scope: {self.evidence_scope}")

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


DEFAULT_AGENT_CONFIG = AgentConfig()


def default_question_id(question: str) -> str:
    """Deterministic short identifier for a question when none is supplied."""

    digest = hashlib.sha256(question.strip().encode("utf-8")).hexdigest()[:12]
    return f"q-{digest}"


@dataclass(frozen=True, slots=True)
class AgentStepTrace:
    """Reproducible record of a single agent exploration step."""

    step_number: int
    action_type: str
    tool_name: str | None
    arguments: dict[str, Any]
    tool_success: bool | None
    observation_summary: str
    new_evidence_ids: tuple[str, ...]
    latency_seconds: float
    usage: dict[str, Any] | None = None
    error: str | None = None

    def to_dict(self) -> dict[str, Any]:
        value = asdict(self)
        value["new_evidence_ids"] = list(self.new_evidence_ids)
        return value


@dataclass(frozen=True, slots=True)
class AgentTrace:
    """Complete deterministic trace of one RepoRAG-Agent execution."""

    question_id: str
    question: str
    repository: str
    commit_hash: str | None
    config: dict[str, Any]
    steps: tuple[AgentStepTrace, ...]
    stopping_reason: str
    status: str
    llm_calls: int
    tool_calls: int
    total_usage: dict[str, int] | None
    total_latency_seconds: float

    def to_dict(self) -> dict[str, Any]:
        return {
            "question_id": self.question_id,
            "question": self.question,
            "repository": self.repository,
            "commit_hash": self.commit_hash,
            "config": self.config,
            "steps": [step.to_dict() for step in self.steps],
            "stopping_reason": self.stopping_reason,
            "status": self.status,
            "llm_calls": self.llm_calls,
            "tool_calls": self.tool_calls,
            "total_usage": self.total_usage,
            "total_latency_seconds": round(self.total_latency_seconds, 6),
        }

    def to_json(self) -> str:
        return json.dumps(self.to_dict(), sort_keys=True, ensure_ascii=False)


@dataclass(frozen=True, slots=True)
class AgentQAResult:
    """Structured output of RepoRAG-Agent without claim-level verification."""

    question_id: str
    question: str
    answer_text: str
    status: str
    stopping_reason: str
    evidence: tuple[Evidence, ...]
    cited_source_ids: tuple[str, ...]
    unknown_source_ids: tuple[str, ...]
    citations_valid: bool
    context_text: str
    trace: AgentTrace
    provider: str | None = None
    model: str | None = None
    usage: dict[str, int] | None = None
    total_latency_seconds: float = 0.0
