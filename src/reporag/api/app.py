"""FastAPI application exposing RepoRAG standard, agent, and verified Q&A modes."""

from __future__ import annotations

from fastapi import Depends, FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from reporag.agent import AgentQAResult, VerifiedAgentQAResult
from reporag.qa.service import QAServiceError

from .dependencies import APIRequestError, RepositoryQAExecutor, get_qa_executor
from .schemas import (
    AgentStepSummary,
    AgentTraceSummary,
    ClaimVerificationSummary,
    ErrorResponse,
    HealthResponse,
    QARequest,
    QAResponse,
    SourceResponse,
    VerificationSummary,
)


LOCAL_FRONTEND_ORIGINS = (
    "http://localhost:3000",
    "http://127.0.0.1:3000",
)
_MAX_OBSERVATION_SUMMARY_CHARS = 400
_MAX_CLAIM_TEXT_CHARS = 500

app = FastAPI(title="RepoRAG API", version="0.1.0")
app.add_middleware(
    CORSMiddleware,
    allow_origins=list(LOCAL_FRONTEND_ORIGINS),
    allow_credentials=False,
    allow_methods=["GET", "POST", "OPTIONS"],
    allow_headers=["Content-Type"],
)


@app.exception_handler(APIRequestError)
async def api_request_error_handler(
    _request: Request, error: APIRequestError
) -> JSONResponse:
    return JSONResponse(
        status_code=error.status_code,
        content={"detail": error.detail, "code": error.code},
    )


@app.exception_handler(RequestValidationError)
async def request_validation_error_handler(
    _request: Request, _error: RequestValidationError
) -> JSONResponse:
    return JSONResponse(
        status_code=422,
        content={"detail": "Request validation failed.", "code": "invalid_request"},
    )


def _safe_generation_error(error: QAServiceError) -> APIRequestError:
    message = str(error).casefold()
    if "api_key is not set" in message:
        return APIRequestError(
            503,
            "provider_key_missing",
            "The selected generation provider is not configured.",
        )
    if "configured output-token limit" in message:
        return APIRequestError(
            422,
            "generation_output_limit",
            "Generation reached the configured output-token limit; retry with a larger max_output_tokens value.",
        )
    return APIRequestError(
        502,
        "generation_failed",
        "The generation provider could not complete the request.",
    )


def _build_sources(evidence: tuple) -> list[SourceResponse]:
    return [
        SourceResponse(
            id=item.source_id,
            file_path=item.file_path,
            symbol=item.symbol_name,
            parent_symbol=item.parent_symbol,
            start_line=item.start_line,
            end_line=item.end_line,
            language=item.language,
            chunk_type=item.chunk_type,
            retrieval_rank=item.retrieval_rank,
            content=item.content,
        )
        for item in evidence
    ]


def _build_trace_summary(agent_result: AgentQAResult) -> AgentTraceSummary:
    trace = agent_result.trace
    steps = [
        AgentStepSummary(
            step_number=step.step_number,
            action_type=step.action_type,
            tool_name=step.tool_name,
            arguments=dict(step.arguments),
            tool_success=step.tool_success,
            observation_summary=step.observation_summary[:_MAX_OBSERVATION_SUMMARY_CHARS],
            new_evidence_ids=list(step.new_evidence_ids),
            latency_seconds=round(step.latency_seconds, 6),
        )
        for step in trace.steps
    ]
    return AgentTraceSummary(
        stopping_reason=trace.stopping_reason,
        status=trace.status,
        llm_calls=trace.llm_calls,
        tool_calls=trace.tool_calls,
        total_latency_seconds=round(trace.total_latency_seconds, 6),
        steps=steps,
    )


def _build_verification_summary(verified: VerifiedAgentQAResult) -> VerificationSummary:
    report = verified.verification_report
    claims = [
        ClaimVerificationSummary(
            claim_id=c.claim_id,
            claim_text=c.claim_text[:_MAX_CLAIM_TEXT_CHARS],
            cited_source_ids=list(c.cited_source_ids),
            evidence_spans=list(c.evidence_spans),
            status=c.status,
            explanation=c.explanation[:_MAX_OBSERVATION_SUMMARY_CHARS],
            has_provenance_mismatch=c.deterministic_findings.has_provenance_mismatch,
            unmatched_files=list(c.deterministic_findings.unmatched_files),
            unmatched_symbols=list(c.deterministic_findings.unmatched_symbols),
            mismatched_line_ranges=[
                [start, end] for start, end in c.deterministic_findings.mismatched_line_ranges
            ],
        )
        for c in report.claims
    ]
    return VerificationSummary(
        verification_status=report.verification_status,
        total_claims=report.total_claims,
        supported_count=report.supported_count,
        partially_supported_count=report.partially_supported_count,
        unsupported_count=report.unsupported_count,
        revised=verified.revised,
        abstained=verified.abstained,
        unverified_reason=report.unverified_reason,
        claims=claims,
    )


@app.get("/health", response_model=HealthResponse)
def health() -> HealthResponse:
    return HealthResponse(status="ok", service="RepoRAG")


@app.post(
    "/api/qa",
    response_model=QAResponse,
    responses={
        404: {"model": ErrorResponse},
        409: {"model": ErrorResponse},
        422: {"model": ErrorResponse},
        502: {"model": ErrorResponse},
        503: {"model": ErrorResponse},
    },
)
def repository_qa(
    request: QARequest,
    executor: RepositoryQAExecutor = Depends(get_qa_executor),
) -> QAResponse:
    try:
        result = executor.execute(request)
    except QAServiceError as exc:
        raise _safe_generation_error(exc) from exc

    if isinstance(result, VerifiedAgentQAResult):
        agent_res = result.agent_result
        return QAResponse(
            question=result.question,
            repository=agent_res.trace.repository,
            mode="agent_verified",
            status=result.status,
            retrieval_method=request.retrieval_method,
            evidence_scope=request.evidence_scope,
            provider=agent_res.provider or request.provider,
            model=agent_res.model or model_for_request(request.provider),
            answer=result.final_answer_text,
            citations_valid=result.citations_valid,
            cited_source_ids=list(result.cited_source_ids),
            generation_latency_seconds=round(result.total_latency_seconds, 6),
            usage=result.total_usage,
            sources=_build_sources(result.evidence),
            agent_trace=_build_trace_summary(agent_res),
            verification=_build_verification_summary(result),
        )

    if isinstance(result, AgentQAResult):
        return QAResponse(
            question=result.question,
            repository=result.trace.repository,
            mode="agent",
            status=result.status,
            retrieval_method=request.retrieval_method,
            evidence_scope=request.evidence_scope,
            provider=result.provider or request.provider,
            model=result.model or model_for_request(request.provider),
            answer=result.answer_text,
            citations_valid=result.citations_valid,
            cited_source_ids=list(result.cited_source_ids),
            generation_latency_seconds=round(result.total_latency_seconds, 6),
            usage=result.usage,
            sources=_build_sources(result.evidence),
            agent_trace=_build_trace_summary(result),
            verification=None,
        )

    return QAResponse(
        question=result.question,
        repository=result.evidence[0].repository,
        mode="standard",
        status="completed",
        retrieval_method=result.retrieval_method,
        evidence_scope=result.evidence_scope,
        provider=result.provider or request.provider,
        model=result.model or model_for_request(request.provider),
        answer=result.answer_text,
        citations_valid=result.citations_valid,
        cited_source_ids=list(result.cited_source_ids),
        generation_latency_seconds=result.generation_latency_seconds,
        usage=result.usage,
        sources=_build_sources(result.evidence),
        agent_trace=None,
        verification=None,
    )


def model_for_request(provider: str) -> str:
    """Resolve a validated provider without reflecting request data in errors."""

    from reporag.qa.config import model_for_provider

    return model_for_provider(provider)
