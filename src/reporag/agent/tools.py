"""Read-only, snapshot-checked repository exploration tools for RepoRAG-Agent."""

from __future__ import annotations

import os
import re
from dataclasses import dataclass
from pathlib import Path, PurePosixPath, PureWindowsPath
from typing import Any, Sequence

from reporag.chunking.models import Chunk
from reporag.ingestion.filters import (
    DEFAULT_MAX_FILE_SIZE_BYTES,
    appears_binary,
    classify_supported_file,
    is_excluded_directory,
    normalized_relative_path,
)
from reporag.ingestion.repository import git_metadata
from reporag.qa.config import SUPPORTED_EVIDENCE_SCOPES, SUPPORTED_METHODS
from reporag.qa.context import filter_by_evidence_scope
from reporag.qa.retrieval import QARetriever

from .evidence_store import EvidenceStore


SENSITIVE_FILENAMES: frozenset[str] = frozenset(
    {
        ".env",
        ".npmrc",
        ".pypirc",
        ".netrc",
    }
)
SENSITIVE_PREFIXES: tuple[str, ...] = (".env.", "id_rsa", "id_ed25519", "id_ecdsa")
SENSITIVE_EXTENSIONS: frozenset[str] = frozenset(
    {".pem", ".key", ".p12", ".pfx", ".jks", ".keystore"}
)


class RepositoryToolError(RuntimeError):
    """Base error for bounded repository exploration tool failures."""


class ToolSecurityError(RepositoryToolError):
    """Raised when a tool request violates path, symlink, or file-policy boundaries."""


class RepositorySnapshotError(RepositoryToolError):
    """Raised when the repository on disk does not match the indexed snapshot."""


@dataclass(frozen=True, slots=True)
class ToolLimits:
    """Resource and output bounds for read-only repository exploration tools."""

    max_search_top_k: int = 10
    max_read_lines: int = 120
    max_read_chars: int = 12_000
    max_grep_results: int = 25
    max_grep_line_chars: int = 300
    max_grep_files_scanned: int = 2_000
    max_symbol_results: int = 25
    max_list_entries: int = 200
    max_file_size_bytes: int = DEFAULT_MAX_FILE_SIZE_BYTES

    def __post_init__(self) -> None:
        for field_name in (
            "max_search_top_k",
            "max_read_lines",
            "max_read_chars",
            "max_grep_results",
            "max_grep_line_chars",
            "max_grep_files_scanned",
            "max_symbol_results",
            "max_list_entries",
            "max_file_size_bytes",
        ):
            if getattr(self, field_name) <= 0:
                raise ValueError(f"{field_name} must be positive")


DEFAULT_TOOL_LIMITS = ToolLimits()


@dataclass(frozen=True, slots=True)
class SearchChunkHit:
    chunk_id: str
    rank: int
    file_path: str
    language: str
    chunk_type: str
    symbol_name: str | None
    parent_symbol: str | None
    start_line: int
    end_line: int
    content: str
    source_id: str | None = None


@dataclass(frozen=True, slots=True)
class SearchChunksResult:
    query: str
    method: str
    evidence_scope: str
    hits: tuple[SearchChunkHit, ...]
    truncated: bool = False


@dataclass(frozen=True, slots=True)
class GrepMatch:
    file_path: str
    line_number: int
    line_text: str


@dataclass(frozen=True, slots=True)
class GrepRepoResult:
    pattern: str
    matches: tuple[GrepMatch, ...]
    files_scanned: int
    truncated: bool = False


@dataclass(frozen=True, slots=True)
class ReadFileLinesResult:
    file_path: str
    language: str
    start_line: int
    end_line: int
    total_file_lines: int
    content: str
    source_id: str | None = None
    truncated: bool = False


@dataclass(frozen=True, slots=True)
class SymbolMatch:
    chunk_id: str
    file_path: str
    language: str
    chunk_type: str
    symbol_name: str | None
    parent_symbol: str | None
    start_line: int
    end_line: int
    content: str
    source_id: str | None = None


@dataclass(frozen=True, slots=True)
class FindSymbolResult:
    symbol_name: str
    matches: tuple[SymbolMatch, ...]
    truncated: bool = False


@dataclass(frozen=True, slots=True)
class ListFilesResult:
    path_prefix: str | None
    files: tuple[str, ...]
    truncated: bool = False


def _is_sensitive_filename(path: Path) -> bool:
    name_lower = path.name.lower()
    if name_lower in SENSITIVE_FILENAMES:
        return True
    if any(name_lower.startswith(prefix) for prefix in SENSITIVE_PREFIXES):
        return True
    if path.suffix.lower() in SENSITIVE_EXTENSIONS:
        return True
    return False


def _validate_relative_input(raw_path: str) -> PurePosixPath:
    if not raw_path or not raw_path.strip() or "\x00" in raw_path:
        raise ToolSecurityError("Path must be a non-empty relative path")
    if PurePosixPath(raw_path).is_absolute() or PureWindowsPath(raw_path).is_absolute():
        raise ToolSecurityError("Absolute paths are not permitted")
    normalized = raw_path.replace("\\", "/").strip()
    if normalized.startswith("/") or (len(normalized) >= 2 and normalized[1] == ":"):
        raise ToolSecurityError("Absolute or drive-qualified paths are not permitted")
    posix = PurePosixPath(normalized)
    if any(part in {"", ".", ".."} for part in posix.parts):
        if posix.parts == (".",):
            raise ToolSecurityError("Use None instead of '.' for repository root")
        if any(part == ".." for part in posix.parts):
            raise ToolSecurityError("Parent directory traversal ('..') is not permitted")
    return posix


class RepositoryExplorer:
    """Read-only, bounded repository tools scoped to one indexed repository snapshot."""

    def __init__(
        self,
        repository_root: Path | str,
        retriever: QARetriever,
        *,
        chunks: Sequence[Chunk] | None = None,
        expected_repository: str | None = None,
        expected_commit_hash: str | None = None,
        evidence_store: EvidenceStore | None = None,
        limits: ToolLimits = DEFAULT_TOOL_LIMITS,
    ) -> None:
        root = Path(repository_root).expanduser()
        if not root.exists() or not root.is_dir():
            raise RepositorySnapshotError(
                f"Repository directory does not exist: {repository_root}"
            )
        if root.is_symlink():
            raise ToolSecurityError("Repository root must not be a symbolic link")
        self.repository_root = root.resolve(strict=True)
        self.retriever = retriever
        self.evidence_store = evidence_store
        self.limits = limits

        vector_index = getattr(retriever, "vector_index", None)
        if chunks is not None:
            self._chunks: tuple[Chunk, ...] = tuple(chunks)
        elif vector_index is not None and hasattr(vector_index, "chunks"):
            self._chunks = tuple(vector_index.chunks)
        else:
            self._chunks = ()

        inferred_repo = (
            expected_repository
            if expected_repository is not None
            else (vector_index.metadata.repository if vector_index is not None else None)
        )
        inferred_commit = (
            expected_commit_hash
            if expected_commit_hash is not None
            else (vector_index.metadata.commit_hash if vector_index is not None else None)
        )
        self.repository_name = inferred_repo or self.repository_root.name

        if inferred_repo is not None and self.repository_root.name != inferred_repo:
            raise RepositorySnapshotError(
                f"Repository name mismatch: expected '{inferred_repo}', got '{self.repository_root.name}'"
            )

        if inferred_commit is not None:
            actual_commit, _branch = git_metadata(self.repository_root)
            if actual_commit is None:
                raise RepositorySnapshotError(
                    "Repository is not a valid Git repository matching the indexed snapshot"
                )
            if actual_commit != inferred_commit:
                raise RepositorySnapshotError(
                    "Repository commit does not match the indexed snapshot"
                )

    def _resolve_within_repo(self, raw_path: str, *, expect_dir: bool = False) -> tuple[Path, Path]:
        posix = _validate_relative_input(raw_path)
        current = self.repository_root
        rel_parts: list[str] = []
        for idx, part in enumerate(posix.parts):
            rel_parts.append(part)
            current = current / part
            if current.is_symlink():
                raise ToolSecurityError(f"Symbolic links are not permitted: {posix.as_posix()}")
            is_last = idx == len(posix.parts) - 1
            if not is_last or expect_dir:
                if is_excluded_directory(Path(*rel_parts)):
                    raise ToolSecurityError(
                        f"Access to excluded directory is not permitted: {Path(*rel_parts).as_posix()}"
                    )

        if not current.exists():
            raise RepositoryToolError(f"Path does not exist: {posix.as_posix()}")

        resolved = current.resolve(strict=True)
        try:
            resolved.relative_to(self.repository_root)
        except ValueError as exc:
            raise ToolSecurityError("Resolved path escapes repository root") from exc

        if expect_dir and not resolved.is_dir():
            raise RepositoryToolError(f"Path is not a directory: {posix.as_posix()}")
        if not expect_dir and not resolved.is_file():
            raise RepositoryToolError(f"Path is not a regular file: {posix.as_posix()}")

        return resolved, Path(*posix.parts)

    def _read_allowed_text(self, absolute_path: Path, relative_path: Path) -> tuple[str, str]:
        if _is_sensitive_filename(relative_path):
            raise ToolSecurityError(
                f"Access to sensitive file is not permitted: {normalized_relative_path(relative_path)}"
            )
        classification = classify_supported_file(relative_path)
        if classification is None:
            raise ToolSecurityError(
                f"Unsupported or disallowed file type: {normalized_relative_path(relative_path)}"
            )
        _ext, language = classification
        try:
            size_bytes = absolute_path.stat().st_size
        except OSError as exc:
            raise RepositoryToolError(f"Unable to stat file: {exc}") from exc
        if size_bytes > self.limits.max_file_size_bytes:
            raise RepositoryToolError(
                f"File exceeds size limit ({self.limits.max_file_size_bytes} bytes)"
            )
        try:
            raw = absolute_path.read_bytes()
        except OSError as exc:
            raise RepositoryToolError(f"Unable to read file: {exc}") from exc
        if appears_binary(raw):
            raise ToolSecurityError("Binary files cannot be inspected")
        try:
            text = raw.decode("utf-8")
        except UnicodeDecodeError as exc:
            raise RepositoryToolError("Non-UTF-8 files cannot be inspected") from exc
        return text, str(language)

    def _iter_allowed_files(
        self, *, path_prefix: str | None = None
    ) -> list[tuple[Path, Path, str]]:
        if path_prefix is not None:
            start_abs, start_rel = self._resolve_within_repo(path_prefix, expect_dir=True)
        else:
            start_abs, start_rel = self.repository_root, Path()

        collected: list[tuple[Path, Path, str]] = []
        for current_root, dir_names, file_names in os.walk(start_abs, followlinks=False):
            current_path = Path(current_root)
            kept_dirs: list[str] = []
            for dir_name in sorted(dir_names, key=str.casefold):
                candidate = current_path / dir_name
                rel_dir = candidate.relative_to(self.repository_root)
                if candidate.is_symlink() or is_excluded_directory(rel_dir):
                    continue
                kept_dirs.append(dir_name)
            dir_names[:] = kept_dirs

            for file_name in sorted(file_names, key=str.casefold):
                abs_file = current_path / file_name
                rel_file = abs_file.relative_to(self.repository_root)
                if abs_file.is_symlink() or _is_sensitive_filename(rel_file):
                    continue
                classification = classify_supported_file(rel_file)
                if classification is None:
                    continue
                try:
                    if abs_file.stat().st_size > self.limits.max_file_size_bytes:
                        continue
                    if appears_binary(abs_file.read_bytes()):
                        continue
                except OSError:
                    continue
                _ext, language = classification
                collected.append((abs_file, rel_file, str(language)))

        collected.sort(key=lambda item: normalized_relative_path(item[1]).casefold())
        return collected

    def list_files(
        self,
        *,
        path_prefix: str | None = None,
        max_entries: int | None = None,
    ) -> ListFilesResult:
        """List allowed repository files within the configured entry bound."""

        limit = self.limits.max_list_entries if max_entries is None else max_entries
        if limit <= 0 or limit > self.limits.max_list_entries:
            raise ValueError(
                f"max_entries must be between 1 and {self.limits.max_list_entries}"
            )
        discovered = self._iter_allowed_files(path_prefix=path_prefix)
        truncated = len(discovered) > limit
        files = tuple(normalized_relative_path(item[1]) for item in discovered[:limit])
        return ListFilesResult(path_prefix=path_prefix, files=files, truncated=truncated)

    def read_file_lines(
        self,
        file_path: str,
        start_line: int,
        end_line: int,
        *,
        add_to_store: bool = True,
    ) -> ReadFileLinesResult:
        """Inspect a bounded line range from an allowed repository file."""

        if start_line <= 0 or end_line <= 0 or end_line < start_line:
            raise ValueError("Line range must satisfy 1 <= start_line <= end_line")
        requested_lines = end_line - start_line + 1
        if requested_lines > self.limits.max_read_lines:
            raise ValueError(
                f"Requested line span ({requested_lines}) exceeds limit ({self.limits.max_read_lines})"
            )

        abs_path, rel_path = self._resolve_within_repo(file_path, expect_dir=False)
        text, language = self._read_allowed_text(abs_path, rel_path)
        all_lines = text.splitlines()
        total_lines = len(all_lines)
        if total_lines == 0:
            raise RepositoryToolError(f"File is empty: {normalized_relative_path(rel_path)}")
        if start_line > total_lines:
            raise ValueError(
                f"start_line ({start_line}) exceeds file line count ({total_lines})"
            )

        clamped_end = min(end_line, total_lines)
        selected_lines = all_lines[start_line - 1 : clamped_end]
        span_text = "\n".join(selected_lines)
        truncated = False
        if len(span_text) > self.limits.max_read_chars:
            # Trim whole lines to stay within max_read_chars deterministically.
            kept: list[str] = []
            running = 0
            for line in selected_lines:
                addition = len(line) + (1 if kept else 0)
                if running + addition > self.limits.max_read_chars:
                    break
                kept.append(line)
                running += addition
            if not kept:
                kept.append(selected_lines[0][: self.limits.max_read_chars])
            span_text = "\n".join(kept)
            clamped_end = start_line + len(kept) - 1
            truncated = True

        rel_str = normalized_relative_path(rel_path)
        source_id: str | None = None
        if add_to_store and self.evidence_store is not None:
            outcome = self.evidence_store.add_file_span(
                repository=self.repository_name,
                file_path=rel_str,
                language=language,
                start_line=start_line,
                end_line=clamped_end,
                content=span_text,
            )
            if outcome.item is not None:
                source_id = outcome.item.source_id

        return ReadFileLinesResult(
            file_path=rel_str,
            language=language,
            start_line=start_line,
            end_line=clamped_end,
            total_file_lines=total_lines,
            content=span_text,
            source_id=source_id,
            truncated=truncated,
        )

    def grep_repo(
        self,
        pattern: str,
        *,
        path_prefix: str | None = None,
        case_sensitive: bool = True,
        regex: bool = False,
        max_results: int | None = None,
    ) -> GrepRepoResult:
        """Bounded textual/regex search across allowed repository files."""

        if not pattern:
            raise ValueError("pattern must not be empty")
        limit = self.limits.max_grep_results if max_results is None else max_results
        if limit <= 0 or limit > self.limits.max_grep_results:
            raise ValueError(
                f"max_results must be between 1 and {self.limits.max_grep_results}"
            )

        flags = 0 if case_sensitive else re.IGNORECASE
        if regex:
            try:
                compiled = re.compile(pattern, flags)
            except re.error as exc:
                raise ValueError(f"Invalid regular expression: {exc}") from exc
        else:
            compiled = re.compile(re.escape(pattern), flags)

        candidates = self._iter_allowed_files(path_prefix=path_prefix)
        matches: list[GrepMatch] = []
        files_scanned = 0
        truncated = False

        for abs_path, rel_path, _language in candidates:
            if files_scanned >= self.limits.max_grep_files_scanned:
                truncated = True
                break
            files_scanned += 1
            try:
                text, _lang = self._read_allowed_text(abs_path, rel_path)
            except RepositoryToolError:
                continue

            rel_str = normalized_relative_path(rel_path)
            for line_no, line in enumerate(text.splitlines(), start=1):
                if compiled.search(line):
                    snippet = line[: self.limits.max_grep_line_chars]
                    matches.append(
                        GrepMatch(
                            file_path=rel_str,
                            line_number=line_no,
                            line_text=snippet,
                        )
                    )
                    if len(matches) >= limit:
                        truncated = True
                        break
            if truncated:
                break

        return GrepRepoResult(
            pattern=pattern,
            matches=tuple(matches),
            files_scanned=files_scanned,
            truncated=truncated,
        )

    def search_chunks(
        self,
        query: str,
        *,
        method: str = "hybrid",
        evidence_scope: str = "all",
        top_k: int = 5,
        add_to_store: bool = True,
    ) -> SearchChunksResult:
        """Reuse the existing QARetriever to search indexed repository chunks."""

        if not query or not query.strip():
            raise ValueError("query must not be empty")
        if method not in SUPPORTED_METHODS:
            raise ValueError(f"Unsupported retrieval method: {method}")
        if evidence_scope not in SUPPORTED_EVIDENCE_SCOPES:
            raise ValueError(f"Unsupported evidence scope: {evidence_scope}")
        if top_k <= 0 or top_k > self.limits.max_search_top_k:
            raise ValueError(
                f"top_k must be between 1 and {self.limits.max_search_top_k}"
            )

        candidate_k = top_k if evidence_scope == "all" else max(50, top_k * 10)
        raw_results = self.retriever.retrieve(query, method, candidate_k)
        scoped = filter_by_evidence_scope(raw_results, evidence_scope)
        truncated = len(scoped) > top_k
        selected = scoped[:top_k]

        hits: list[SearchChunkHit] = []
        for item in selected:
            source_id: str | None = None
            if add_to_store and self.evidence_store is not None:
                outcome = self.evidence_store.add_chunk(
                    item,
                    source_kind="retrieval",
                    retrieval_rank=int(item.rank),
                    retrieval_method=method,
                )
                if outcome.item is not None:
                    source_id = outcome.item.source_id
            hits.append(
                SearchChunkHit(
                    chunk_id=str(item.chunk_id),
                    rank=int(item.rank),
                    file_path=str(item.file_path),
                    language=str(item.language),
                    chunk_type=str(item.chunk_type),
                    symbol_name=item.symbol_name,
                    parent_symbol=item.parent_symbol,
                    start_line=int(item.start_line),
                    end_line=int(item.end_line),
                    content=str(item.content),
                    source_id=source_id,
                )
            )

        return SearchChunksResult(
            query=query,
            method=method,
            evidence_scope=evidence_scope,
            hits=tuple(hits),
            truncated=truncated,
        )

    def find_symbol(
        self,
        symbol_name: str,
        *,
        file_path: str | None = None,
        max_results: int | None = None,
        add_to_store: bool = False,
    ) -> FindSymbolResult:
        """Resolve symbols through existing chunk metadata deterministically."""

        target = symbol_name.strip()
        if not target:
            raise ValueError("symbol_name must not be empty")
        limit = self.limits.max_symbol_results if max_results is None else max_results
        if limit <= 0 or limit > self.limits.max_symbol_results:
            raise ValueError(
                f"max_results must be between 1 and {self.limits.max_symbol_results}"
            )

        normalized_filter: str | None = None
        if file_path is not None:
            normalized_filter = normalized_relative_path(
                Path(*_validate_relative_input(file_path).parts)
            )

        target_lower = target.casefold()
        scored_chunks: list[tuple[int, Chunk]] = []
        for chunk in self._chunks:
            if normalized_filter is not None and chunk.file_path != normalized_filter:
                continue
            sym = chunk.symbol_name or ""
            parent = chunk.parent_symbol or ""
            qualified = f"{parent}.{sym}" if parent and sym else sym
            if not sym and not parent:
                continue

            if sym == target or qualified == target:
                priority = 0
            elif sym.casefold() == target_lower or qualified.casefold() == target_lower:
                priority = 1
            elif target_lower in sym.casefold() or target_lower in qualified.casefold():
                priority = 2
            else:
                continue
            scored_chunks.append((priority, chunk))

        scored_chunks.sort(
            key=lambda entry: (
                entry[0],
                entry[1].file_path.casefold(),
                entry[1].start_line,
                entry[1].chunk_id,
            )
        )
        truncated = len(scored_chunks) > limit
        selected = [entry[1] for entry in scored_chunks[:limit]]

        matches: list[SymbolMatch] = []
        for chunk in selected:
            source_id: str | None = None
            if add_to_store and self.evidence_store is not None:
                outcome = self.evidence_store.add_chunk(
                    chunk,
                    source_kind="symbol",
                )
                if outcome.item is not None:
                    source_id = outcome.item.source_id
            matches.append(
                SymbolMatch(
                    chunk_id=chunk.chunk_id,
                    file_path=chunk.file_path,
                    language=chunk.language,
                    chunk_type=chunk.chunk_type,
                    symbol_name=chunk.symbol_name,
                    parent_symbol=chunk.parent_symbol,
                    start_line=chunk.start_line,
                    end_line=chunk.end_line,
                    content=chunk.content,
                    source_id=source_id,
                )
            )

        return FindSymbolResult(
            symbol_name=target,
            matches=tuple(matches),
            truncated=truncated,
        )
