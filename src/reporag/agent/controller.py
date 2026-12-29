"""Bounded single-agent controller for iterative repository QA."""

from __future__ import annotations

import json
from dataclasses import dataclass
from time import perf_counter
from typing import Any

from reporag.generation.protocol import GenerationError, GeneratorProvider
from reporag.ingestion.repository import git_metadata
from reporag.qa.citations import validate_citations
from reporag.qa.config import SUPPORTED_EVIDENCE_SCOPES, SUPPORTED_METHODS

from .evidence_store import EvidenceStore
from .models import (
    AgentConfig,
    AgentQAResult,
    AgentStepTrace,
    AgentTrace,
    DEFAULT_AGENT_CONFIG,
    default_question_id,
)
from .prompts import (
    AGENT_PLANNER_INSTRUCTIONS,
    AGENT_SYNTHESIS_INSTRUCTIONS,
    build_planner_input,
    build_synthesis_input,
)
from .tools import RepositoryExplorer, RepositoryToolError


INSUFFICIENT_EVIDENCE_ANSWER = (
    "I don't have enough repository evidence to answer that confidently."
)
FAILED_PLANNING_ANSWER = (
    "Repository exploration could not continue due to repeated invalid agent actions."
)

APPROVED_TOOLS: frozenset[str] = frozenset(
    {
        "search_chunks",
        "grep_repo",
        "read_file_lines",
        "find_symbol",
        "list_files",
    }
)

_TOOL_ALLOWED_ARGS: dict[str, frozenset[str]] = {
    "search_chunks": frozenset({"query", "method", "evidence_scope", "top_k"}),
    "grep_repo": frozenset(
        {"pattern", "path_prefix", "case_sensitive", "regex", "max_results"}
    ),
    "read_file_lines": frozenset({"file_path", "start_line", "end_line"}),
    "find_symbol": frozenset({"symbol_name", "file_path", "max_results"}),
    "list_files": frozenset({"path_prefix", "max_entries"}),
}


class ActionValidationError(ValueError):
    """Raised when a model action fails schema or argument validation."""


class AgentControllerError(RuntimeError):
    """Raised when generation fails fatally during agent execution."""


@dataclass(frozen=True, slots=True)
class ParsedAction:
    action_type: str
    tool_name: str | None = None
    arguments: dict[str, Any] | None = None


def _strip_json_fences(raw_text: str) -> str:
    stripped = raw_text.strip()
    if stripped.startswith("```"):
        lines = stripped.splitlines()
        if len(lines) >= 3 and lines[-1].strip() == "```":
            return "\n".join(lines[1:-1]).strip()
    return stripped


def _require_str(value: Any, name: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ActionValidationError(f"Argument '{name}' must be a non-empty string")
    return value


def _require_optional_str(value: Any, name: str) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str) or not value.strip():
        raise ActionValidationError(f"Argument '{name}' must be a non-empty string or null")
    return value


def _require_int(value: Any, name: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
        raise ActionValidationError(f"Argument '{name}' must be a positive integer")
    return value


def _require_bool(value: Any, name: str) -> bool:
    if not isinstance(value, bool):
        raise ActionValidationError(f"Argument '{name}' must be a boolean")
    return value


def parse_agent_action(raw_text: str, config: AgentConfig) -> ParsedAction:
    """Parse and strictly validate a JSON agent action."""

    cleaned = _strip_json_fences(raw_text)
    try:
        payload = json.loads(cleaned)
    except json.JSONDecodeError as exc:
        raise ActionValidationError(f"Invalid JSON action: {exc.msg}") from exc

    if not isinstance(payload, dict):
        raise ActionValidationError("Agent action must be a JSON object")

    action_type = payload.get("action")
    if action_type == "final_answer":
        return ParsedAction(action_type="final_answer")
    if action_type != "tool_call":
        raise ActionValidationError(
            "Field 'action' must be 'tool_call' or 'final_answer'"
        )

    tool_name = payload.get("tool")
    if not isinstance(tool_name, str) or tool_name not in APPROVED_TOOLS:
        raise ActionValidationError(f"Unknown or unapproved tool: {tool_name!r}")

    raw_args = payload.get("arguments", {})
    if not isinstance(raw_args, dict):
        raise ActionValidationError("Field 'arguments' must be a JSON object")

    unknown_keys = set(raw_args) - _TOOL_ALLOWED_ARGS[tool_name]
    if unknown_keys:
        raise ActionValidationError(
            f"Unsupported arguments for {tool_name}: {sorted(unknown_keys)}"
        )

    validated: dict[str, Any] = {}
    if tool_name == "search_chunks":
        validated["query"] = _require_str(raw_args.get("query"), "query")
        method = raw_args.get("method", config.default_retrieval_method)
        if not isinstance(method, str) or method not in SUPPORTED_METHODS:
            raise ActionValidationError(f"Unsupported retrieval method: {method!r}")
        validated["method"] = method
        scope = raw_args.get("evidence_scope", config.evidence_scope)
        if not isinstance(scope, str) or scope not in SUPPORTED_EVIDENCE_SCOPES:
            raise ActionValidationError(f"Unsupported evidence_scope: {scope!r}")
        validated["evidence_scope"] = scope
        if "top_k" in raw_args:
            validated["top_k"] = _require_int(raw_args["top_k"], "top_k")
        else:
            validated["top_k"] = 5

    elif tool_name == "grep_repo":
        validated["pattern"] = _require_str(raw_args.get("pattern"), "pattern")
        if "path_prefix" in raw_args:
            validated["path_prefix"] = _require_optional_str(
                raw_args["path_prefix"], "path_prefix"
            )
        if "case_sensitive" in raw_args:
            validated["case_sensitive"] = _require_bool(
                raw_args["case_sensitive"], "case_sensitive"
            )
        if "regex" in raw_args:
            validated["regex"] = _require_bool(raw_args["regex"], "regex")
        if "max_results" in raw_args:
            validated["max_results"] = _require_int(raw_args["max_results"], "max_results")

    elif tool_name == "read_file_lines":
        validated["file_path"] = _require_str(raw_args.get("file_path"), "file_path")
        start_line = _require_int(raw_args.get("start_line"), "start_line")
        end_line = _require_int(raw_args.get("end_line"), "end_line")
        if end_line < start_line:
            raise ActionValidationError("Argument 'end_line' must be >= 'start_line'")
        validated["start_line"] = start_line
        validated["end_line"] = end_line

    elif tool_name == "find_symbol":
        validated["symbol_name"] = _require_str(raw_args.get("symbol_name"), "symbol_name")
        if "file_path" in raw_args:
            validated["file_path"] = _require_optional_str(
                raw_args["file_path"], "file_path"
            )
        if "max_results" in raw_args:
            validated["max_results"] = _require_int(raw_args["max_results"], "max_results")

    elif tool_name == "list_files":
        if "path_prefix" in raw_args:
            validated["path_prefix"] = _require_optional_str(
                raw_args["path_prefix"], "path_prefix"
            )
        if "max_entries" in raw_args:
            validated["max_entries"] = _require_int(raw_args["max_entries"], "max_entries")

    return ParsedAction(
        action_type="tool_call",
        tool_name=tool_name,
        arguments=validated,
    )


def _merge_usage(usages: list[dict[str, Any] | None]) -> dict[str, int] | None:
    totals: dict[str, int] = {}
    for usage in usages:
        if not isinstance(usage, dict):
            continue
        for key, value in usage.items():
            if isinstance(value, int) and not isinstance(value, bool):
                totals[key] = totals.get(key, 0) + value
    return totals or None


def _summarize_evidence_store(store: EvidenceStore) -> str:
    if not store.items:
        return "(no evidence collected yet)"
    lines = [
        f"- [{item.source_id}] {item.file_path} lines {item.start_line}-{item.end_line}"
        + (f" ({item.symbol_name})" if item.symbol_name else "")
        for item in store.items
    ]
    return "\n".join(lines)


def _action_signature(tool_name: str, arguments: dict[str, Any]) -> str:
    return f"{tool_name}:{json.dumps(arguments, sort_keys=True, ensure_ascii=False)}"


def _execute_tool(
    explorer: RepositoryExplorer,
    tool_name: str,
    arguments: dict[str, Any],
) -> tuple[str, tuple[str, ...], bool]:
    """Execute one approved read-only tool.

    Returns (summary, new_evidence_ids, made_progress).
    """

    store = explorer.evidence_store
    before_ids = {item.source_id for item in store.items} if store is not None else set()
    navigation_progress = False

    if tool_name == "search_chunks":
        res = explorer.search_chunks(**arguments, add_to_store=True)
        hits_desc = ", ".join(
            f"{h.file_path}:{h.start_line}-{h.end_line}"
            + (f"[{h.source_id}]" if h.source_id else "")
            for h in res.hits
        )
        summary = f"search_chunks returned {len(res.hits)} hits" + (
            f": {hits_desc}" if hits_desc else ""
        )
    elif tool_name == "grep_repo":
        res = explorer.grep_repo(**arguments)
        navigation_progress = len(res.matches) > 0
        matches_desc = "; ".join(
            f"{m.file_path}:{m.line_number}" for m in res.matches[:10]
        )
        summary = f"grep_repo found {len(res.matches)} matches" + (
            f" (truncated)" if res.truncated else ""
        ) + (f": {matches_desc}" if matches_desc else "")
    elif tool_name == "read_file_lines":
        res = explorer.read_file_lines(**arguments, add_to_store=True)
        summary = (
            f"read_file_lines read {res.file_path}:{res.start_line}-{res.end_line}"
            + (f" [{res.source_id}]" if res.source_id else "")
        )
    elif tool_name == "find_symbol":
        res = explorer.find_symbol(**arguments, add_to_store=True)
        navigation_progress = len(res.matches) > 0
        matches_desc = ", ".join(
            f"{m.file_path}:{m.start_line}-{m.end_line}"
            + (f"[{m.source_id}]" if m.source_id else "")
            for m in res.matches[:10]
        )
        summary = f"find_symbol found {len(res.matches)} matches" + (
            f": {matches_desc}" if matches_desc else ""
        )
    elif tool_name == "list_files":
        res = explorer.list_files(**arguments)
        navigation_progress = len(res.files) > 0
        preview = ", ".join(res.files[:10])
        summary = f"list_files returned {len(res.files)} files" + (
            " (truncated)" if res.truncated else ""
        ) + (f": {preview}" if preview else "")
    else:
        raise ActionValidationError(f"Unsupported tool: {tool_name}")

    after_items = store.items if store is not None else ()
    new_ids = tuple(
        item.source_id for item in after_items if item.source_id not in before_ids
    )
    made_progress = bool(new_ids) or navigation_progress
    return summary, new_ids, made_progress


def run_agent_qa(
    question: str,
    explorer: RepositoryExplorer,
    generator: GeneratorProvider,
    *,
    question_id: str | None = None,
    config: AgentConfig = DEFAULT_AGENT_CONFIG,
) -> AgentQAResult:
    """Execute bounded iterative repository exploration and grounded synthesis."""

    if not question or not question.strip():
        raise ValueError("question must not be empty")

    if explorer.evidence_store is None:
        explorer.evidence_store = EvidenceStore()
    store = explorer.evidence_store
    qid = question_id or default_question_id(question)
    commit_hash, _branch = git_metadata(explorer.repository_root)

    started = perf_counter()
    steps: list[AgentStepTrace] = []
    history_lines: list[str] = []
    seen_signatures: set[str] = set()
    usages: list[dict[str, Any] | None] = []
    llm_calls = 0
    tool_calls = 0
    consecutive_no_new_evidence = 0
    stopping_reason = "max_steps_reached"
    failed_invalid = False
    provider_name: str | None = None
    model_name: str | None = None

    for step_num in range(1, config.max_steps + 1):
        if tool_calls >= config.max_tool_calls:
            stopping_reason = "max_tool_calls_reached"
            break

        step_started = perf_counter()
        parsed: ParsedAction | None = None
        format_feedback: str | None = None
        step_usage: dict[str, Any] | None = None
        last_error: str | None = None

        for _attempt in range(config.max_format_retries + 1):
            planner_input = build_planner_input(
                question=question,
                step_number=step_num,
                max_steps=config.max_steps,
                tool_calls_used=tool_calls,
                max_tool_calls=config.max_tool_calls,
                evidence_summary=_summarize_evidence_store(store),
                history_lines=history_lines,
                format_feedback=format_feedback,
            )
            try:
                gen = generator.generate(AGENT_PLANNER_INSTRUCTIONS, planner_input)
            except GenerationError as exc:
                raise AgentControllerError(f"Agent planner generation failed: {exc}") from exc

            llm_calls += 1
            provider_name = gen.provider
            model_name = gen.model
            step_usage = gen.usage
            usages.append(gen.usage)

            try:
                parsed = parse_agent_action(gen.text, config)
                last_error = None
                break
            except ActionValidationError as exc:
                last_error = str(exc)
                format_feedback = last_error

        if parsed is None:
            steps.append(
                AgentStepTrace(
                    step_number=step_num,
                    action_type="invalid_action",
                    tool_name=None,
                    arguments={},
                    tool_success=False,
                    observation_summary=f"Invalid action: {last_error}",
                    new_evidence_ids=(),
                    latency_seconds=perf_counter() - step_started,
                    usage=step_usage,
                    error=last_error,
                )
            )
            stopping_reason = "invalid_action_limit"
            failed_invalid = True
            break

        if parsed.action_type == "final_answer":
            steps.append(
                AgentStepTrace(
                    step_number=step_num,
                    action_type="final_answer",
                    tool_name=None,
                    arguments={},
                    tool_success=None,
                    observation_summary="Agent selected final_answer",
                    new_evidence_ids=(),
                    latency_seconds=perf_counter() - step_started,
                    usage=step_usage,
                )
            )
            stopping_reason = "final_answer"
            break

        tool_name = parsed.tool_name or ""
        arguments = parsed.arguments or {}
        signature = _action_signature(tool_name, arguments)
        if signature in seen_signatures:
            steps.append(
                AgentStepTrace(
                    step_number=step_num,
                    action_type="tool_call",
                    tool_name=tool_name,
                    arguments=arguments,
                    tool_success=False,
                    observation_summary="Skipped repeated identical tool call",
                    new_evidence_ids=(),
                    latency_seconds=perf_counter() - step_started,
                    usage=step_usage,
                    error="repeated_action",
                )
            )
            stopping_reason = "repeated_action"
            break
        seen_signatures.add(signature)

        tool_calls += 1
        try:
            summary, new_ids, made_progress = _execute_tool(explorer, tool_name, arguments)
            tool_ok = True
            tool_err = None
        except (RepositoryToolError, ValueError, ActionValidationError) as exc:
            summary = f"Tool error ({tool_name}): {exc}"
            new_ids = ()
            made_progress = False
            tool_ok = False
            tool_err = str(exc)

        steps.append(
            AgentStepTrace(
                step_number=step_num,
                action_type="tool_call",
                tool_name=tool_name,
                arguments=arguments,
                tool_success=tool_ok,
                observation_summary=summary,
                new_evidence_ids=new_ids,
                latency_seconds=perf_counter() - step_started,
                usage=step_usage,
                error=tool_err,
            )
        )
        history_lines.append(f"Step {step_num} [{tool_name}]: {summary}")

        if made_progress:
            consecutive_no_new_evidence = 0
        else:
            consecutive_no_new_evidence += 1
            if (
                len(store.items) >= store.budget.max_items
                or store.total_chars >= store.budget.max_total_chars
            ):
                stopping_reason = "evidence_budget_exhausted"
                break
            if consecutive_no_new_evidence >= config.no_new_evidence_patience:
                stopping_reason = "no_new_evidence"
                break

        if tool_calls >= config.max_tool_calls:
            stopping_reason = "max_tool_calls_reached"
            break

    evidence_tuple = store.to_evidence_tuple()
    context_text = store.format_context()

    if failed_invalid:
        answer_text = FAILED_PLANNING_ANSWER
        status = "failed"
        cited_ids: tuple[str, ...] = ()
        unknown_ids: tuple[str, ...] = ()
        citations_valid = False
    elif not evidence_tuple:
        answer_text = INSUFFICIENT_EVIDENCE_ANSWER
        status = "insufficient_evidence"
        cited_ids = ()
        unknown_ids = ()
        citations_valid = False
    else:
        synth_input = build_synthesis_input(question, context_text)
        try:
            synth = generator.generate(AGENT_SYNTHESIS_INSTRUCTIONS, synth_input)
        except GenerationError as exc:
            raise AgentControllerError(f"Agent synthesis failed: {exc}") from exc
        if not synth.text.strip():
            raise AgentControllerError("Agent synthesis failed: empty response")

        llm_calls += 1
        provider_name = synth.provider
        model_name = synth.model
        usages.append(synth.usage)
        answer_text = synth.text
        validation = validate_citations(answer_text, evidence_tuple)
        cited_ids = validation.cited_source_ids
        unknown_ids = validation.unknown_source_ids
        citations_valid = validation.citations_valid
        status = (
            "budget_exhausted"
            if stopping_reason
            in {"max_steps_reached", "max_tool_calls_reached", "evidence_budget_exhausted"}
            else "completed"
        )

    total_seconds = perf_counter() - started
    total_usage = _merge_usage(usages)
    trace = AgentTrace(
        question_id=qid,
        question=question,
        repository=explorer.repository_name,
        commit_hash=commit_hash,
        config=config.to_dict(),
        steps=tuple(steps),
        stopping_reason=stopping_reason,
        status=status,
        llm_calls=llm_calls,
        tool_calls=tool_calls,
        total_usage=total_usage,
        total_latency_seconds=total_seconds,
    )
    return AgentQAResult(
        question_id=qid,
        question=question,
        answer_text=answer_text,
        status=status,
        stopping_reason=stopping_reason,
        evidence=evidence_tuple,
        cited_source_ids=cited_ids,
        unknown_source_ids=unknown_ids,
        citations_valid=citations_valid,
        context_text=context_text,
        trace=trace,
        provider=provider_name,
        model=model_name,
        usage=total_usage,
        total_latency_seconds=total_seconds,
    )
