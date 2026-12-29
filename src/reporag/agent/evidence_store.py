"""Run-scoped evidence accumulator with provenance, deduplication, and budgets."""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass
from pathlib import PurePosixPath, PureWindowsPath
from typing import Any, Sequence

from reporag.chunking.models import Chunk
from reporag.qa.context import format_evidence
from reporag.qa.models import Evidence


DEFAULT_MAX_EVIDENCE_ITEMS = 24
DEFAULT_MAX_TOTAL_CHARS = 32_000


@dataclass(frozen=True, slots=True)
class EvidenceBudget:
    """Hard limits for evidence accumulated during a single QA run."""

    max_items: int = DEFAULT_MAX_EVIDENCE_ITEMS
    max_total_chars: int = DEFAULT_MAX_TOTAL_CHARS

    def __post_init__(self) -> None:
        if self.max_items <= 0:
            raise ValueError("max_items must be positive")
        if self.max_total_chars <= 0:
            raise ValueError("max_total_chars must be positive")


DEFAULT_EVIDENCE_BUDGET = EvidenceBudget()


@dataclass(frozen=True, slots=True)
class EvidenceItem:
    """Single piece of repository evidence with stable citation ID and provenance."""

    source_id: str
    source_kind: str
    repository: str
    file_path: str
    language: str
    chunk_type: str
    symbol_name: str | None
    parent_symbol: str | None
    start_line: int
    end_line: int
    content: str
    chunk_id: str | None = None
    retrieval_rank: int | None = None
    retrieval_method: str | None = None

    def to_evidence(self) -> Evidence:
        """Convert to the standard QA Evidence model for citation validation."""

        return Evidence(
            source_id=self.source_id,
            chunk_id=self.chunk_id or f"span:{self.file_path}:{self.start_line}-{self.end_line}",
            retrieval_rank=self.retrieval_rank if self.retrieval_rank is not None else 0,
            repository=self.repository,
            file_path=self.file_path,
            language=self.language,
            chunk_type=self.chunk_type,
            symbol_name=self.symbol_name,
            parent_symbol=self.parent_symbol,
            start_line=self.start_line,
            end_line=self.end_line,
            content=self.content,
        )

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True, slots=True)
class EvidenceAddResult:
    """Outcome of attempting to add evidence to an EvidenceStore."""

    item: EvidenceItem | None
    added: bool
    deduplicated: bool = False
    budget_exceeded: bool = False
    reason: str | None = None


def _validate_relative_path(file_path: str) -> str:
    if not file_path or not file_path.strip():
        raise ValueError("file_path must not be empty")
    if PurePosixPath(file_path).is_absolute() or PureWindowsPath(file_path).is_absolute():
        raise ValueError("Repository evidence file paths must be relative")
    normalized = file_path.replace("\\", "/")
    if any(part == ".." for part in PurePosixPath(normalized).parts):
        raise ValueError("Repository evidence file paths must not traverse parent directories")
    return normalized


def _validate_line_range(start_line: int, end_line: int) -> None:
    if start_line <= 0 or end_line <= 0:
        raise ValueError("Line numbers must be positive")
    if end_line < start_line:
        raise ValueError("end_line must be >= start_line")


def _trim_overlapping_span(
    start_line: int,
    end_line: int,
    content: str,
    existing_ranges: Sequence[tuple[int, int]],
) -> tuple[int, int, str] | None:
    """Trim leading/trailing lines already covered by existing spans in the same file.

    Returns None if the entire span is already covered.
    """

    lines = content.splitlines()
    if len(lines) != (end_line - start_line + 1):
        # If line count does not match declared range, only perform exact/containment check.
        for ex_start, ex_end in existing_ranges:
            if ex_start <= start_line and end_line <= ex_end:
                return None
        return start_line, end_line, content

    uncovered = [
        line_no
        for line_no in range(start_line, end_line + 1)
        if not any(ex_start <= line_no <= ex_end for ex_start, ex_end in existing_ranges)
    ]
    if not uncovered:
        return None

    new_start = uncovered[0]
    new_end = uncovered[-1]
    sliced_lines = lines[new_start - start_line : new_end - start_line + 1]
    return new_start, new_end, "\n".join(sliced_lines)


class EvidenceStore:
    """Persistent-within-run evidence accumulator with stable [S#] citation IDs."""

    def __init__(self, budget: EvidenceBudget = DEFAULT_EVIDENCE_BUDGET) -> None:
        self.budget = budget
        self._items: list[EvidenceItem] = []
        self._by_source_id: dict[str, EvidenceItem] = {}
        self._by_chunk_id: dict[str, EvidenceItem] = {}
        self._total_chars: int = 0

    @property
    def items(self) -> tuple[EvidenceItem, ...]:
        return tuple(self._items)

    @property
    def total_chars(self) -> int:
        return self._total_chars

    def get(self, source_id: str) -> EvidenceItem | None:
        return self._by_source_id.get(source_id)

    def _find_covering_item(
        self, file_path: str, start_line: int, end_line: int
    ) -> EvidenceItem | None:
        for item in self._items:
            if (
                item.file_path == file_path
                and item.start_line <= start_line
                and end_line <= item.end_line
            ):
                return item
        return None

    def _append_item(
        self,
        *,
        source_kind: str,
        repository: str,
        file_path: str,
        language: str,
        chunk_type: str,
        symbol_name: str | None,
        parent_symbol: str | None,
        start_line: int,
        end_line: int,
        content: str,
        chunk_id: str | None,
        retrieval_rank: int | None,
        retrieval_method: str | None,
    ) -> EvidenceAddResult:
        if len(self._items) >= self.budget.max_items:
            return EvidenceAddResult(
                item=None,
                added=False,
                budget_exceeded=True,
                reason=f"Evidence item budget reached ({self.budget.max_items})",
            )
        content_len = len(content)
        if self._total_chars + content_len > self.budget.max_total_chars:
            return EvidenceAddResult(
                item=None,
                added=False,
                budget_exceeded=True,
                reason=f"Evidence character budget exceeded ({self.budget.max_total_chars})",
            )

        source_id = f"S{len(self._items) + 1}"
        item = EvidenceItem(
            source_id=source_id,
            source_kind=source_kind,
            repository=repository,
            file_path=file_path,
            language=language,
            chunk_type=chunk_type,
            symbol_name=symbol_name,
            parent_symbol=parent_symbol,
            start_line=start_line,
            end_line=end_line,
            content=content,
            chunk_id=chunk_id,
            retrieval_rank=retrieval_rank,
            retrieval_method=retrieval_method,
        )
        self._items.append(item)
        self._by_source_id[source_id] = item
        if chunk_id is not None:
            self._by_chunk_id[chunk_id] = item
        self._total_chars += content_len
        return EvidenceAddResult(item=item, added=True)

    def add_chunk(
        self,
        chunk: Chunk | Any,
        *,
        source_kind: str = "retrieval",
        retrieval_rank: int | None = None,
        retrieval_method: str | None = None,
    ) -> EvidenceAddResult:
        """Add a retrieved chunk or SearchResult/Chunk-like object."""

        chunk_id = getattr(chunk, "chunk_id", None)
        if chunk_id and chunk_id in self._by_chunk_id:
            return EvidenceAddResult(
                item=self._by_chunk_id[chunk_id],
                added=False,
                deduplicated=True,
                reason="Duplicate chunk_id",
            )

        file_path = _validate_relative_path(str(chunk.file_path))
        start_line = int(chunk.start_line)
        end_line = int(chunk.end_line)
        _validate_line_range(start_line, end_line)

        covering = self._find_covering_item(file_path, start_line, end_line)
        if covering is not None:
            return EvidenceAddResult(
                item=covering,
                added=False,
                deduplicated=True,
                reason="Span already covered by existing evidence",
            )

        rank = retrieval_rank if retrieval_rank is not None else getattr(chunk, "rank", None)
        return self._append_item(
            source_kind=source_kind,
            repository=str(chunk.repository),
            file_path=file_path,
            language=str(chunk.language),
            chunk_type=str(chunk.chunk_type),
            symbol_name=getattr(chunk, "symbol_name", None),
            parent_symbol=getattr(chunk, "parent_symbol", None),
            start_line=start_line,
            end_line=end_line,
            content=str(chunk.content),
            chunk_id=str(chunk_id) if chunk_id else None,
            retrieval_rank=int(rank) if rank is not None else None,
            retrieval_method=retrieval_method,
        )

    def add_file_span(
        self,
        *,
        repository: str,
        file_path: str,
        language: str,
        start_line: int,
        end_line: int,
        content: str,
        source_kind: str = "file_span",
        chunk_type: str = "file_span",
        symbol_name: str | None = None,
        parent_symbol: str | None = None,
    ) -> EvidenceAddResult:
        """Add an inspected file line span, trimming or deduplicating overlaps."""

        normalized_path = _validate_relative_path(file_path)
        _validate_line_range(start_line, end_line)

        existing_ranges = [
            (item.start_line, item.end_line)
            for item in self._items
            if item.file_path == normalized_path
        ]
        if existing_ranges:
            covering = self._find_covering_item(normalized_path, start_line, end_line)
            if covering is not None:
                return EvidenceAddResult(
                    item=covering,
                    added=False,
                    deduplicated=True,
                    reason="Span already covered by existing evidence",
                )
            trimmed = _trim_overlapping_span(start_line, end_line, content, existing_ranges)
            if trimmed is None:
                # Covered by combination of existing spans in this file.
                first_overlap = next(
                    item
                    for item in self._items
                    if item.file_path == normalized_path
                    and not (item.end_line < start_line or item.start_line > end_line)
                )
                return EvidenceAddResult(
                    item=first_overlap,
                    added=False,
                    deduplicated=True,
                    reason="Span already covered by existing evidence",
                )
            start_line, end_line, content = trimmed

        return self._append_item(
            source_kind=source_kind,
            repository=repository,
            file_path=normalized_path,
            language=language,
            chunk_type=chunk_type,
            symbol_name=symbol_name,
            parent_symbol=parent_symbol,
            start_line=start_line,
            end_line=end_line,
            content=content,
            chunk_id=None,
            retrieval_rank=None,
            retrieval_method=None,
        )

    def to_evidence_tuple(self) -> tuple[Evidence, ...]:
        """Return standard QA Evidence objects in stable [S#] order."""

        return tuple(item.to_evidence() for item in self._items)

    def format_context(self) -> str:
        """Format accumulated evidence in the standard RepoRAG [S#] context format."""

        return "\n\n".join(format_evidence(item.to_evidence()) for item in self._items)

    def to_dict(self) -> dict[str, Any]:
        """Deterministic dictionary representation for trace/evaluation serialization."""

        return {
            "budget": {
                "max_items": self.budget.max_items,
                "max_total_chars": self.budget.max_total_chars,
            },
            "item_count": len(self._items),
            "total_chars": self._total_chars,
            "items": [item.to_dict() for item in self._items],
        }

    def to_json(self) -> str:
        """Deterministic JSON serialization."""

        return json.dumps(self.to_dict(), sort_keys=True, ensure_ascii=False)
