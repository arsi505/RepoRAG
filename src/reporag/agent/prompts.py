"""Structured planner instructions and prompt builders for RepoRAG-Agent."""

from __future__ import annotations

from typing import Sequence

from reporag.qa.prompts import GROUNDING_INSTRUCTIONS, build_user_input


AGENT_PLANNER_INSTRUCTIONS = """You are RepoRAG-Agent, a read-only repository exploration planner.
Your job is to gather sufficient, accurate source-code evidence to answer a question about a software repository.

Respond with a single valid JSON object (no surrounding prose) using one of two forms:

1. Call an approved read-only tool:
{"action": "tool_call", "tool": "<tool_name>", "arguments": {<args>}}

Approved tools and arguments:
- search_chunks: {"query": str, "method": "hybrid"|"vector"|"bm25"|"reranked", "evidence_scope": "all"|"code"|"docs", "top_k": int}
- grep_repo: {"pattern": str, "path_prefix": str|null, "case_sensitive": bool, "regex": bool, "max_results": int}
- read_file_lines: {"file_path": str, "start_line": int, "end_line": int}
- find_symbol: {"symbol_name": str, "file_path": str|null, "max_results": int}
- list_files: {"path_prefix": str|null, "max_entries": int}

2. Finish exploration when sufficient evidence is collected:
{"action": "final_answer"}

Rules:
- Never invent file paths, symbols, or code behavior.
- Use read_file_lines to inspect implementation details when search_chunks or find_symbol points to a relevant file.
- Do not repeat identical tool calls with the same arguments.
- Stop with {"action": "final_answer"} as soon as you have enough evidence."""


AGENT_SYNTHESIS_INSTRUCTIONS = GROUNDING_INSTRUCTIONS


def build_planner_input(
    *,
    question: str,
    step_number: int,
    max_steps: int,
    tool_calls_used: int,
    max_tool_calls: int,
    evidence_summary: str,
    history_lines: Sequence[str],
    format_feedback: str | None = None,
) -> str:
    """Build deterministic planner prompt from current exploration state."""

    history_block = "\n".join(history_lines) if history_lines else "(none yet)"
    parts = [
        f"QUESTION:\n{question}",
        (
            f"BUDGET:\nstep {step_number}/{max_steps}, "
            f"tool_calls {tool_calls_used}/{max_tool_calls}"
        ),
        f"COLLECTED EVIDENCE SUMMARY:\n{evidence_summary}",
        f"EXPLORATION HISTORY:\n{history_block}",
    ]
    if format_feedback:
        parts.append(f"FORMAT ERROR TO FIX:\n{format_feedback}")
    parts.append("Respond with one JSON action object only.")
    return "\n\n".join(parts)


def build_synthesis_input(question: str, context_text: str) -> str:
    """Reuse standard RepoRAG synthesis prompt formatting."""

    return build_user_input(question, context_text)
