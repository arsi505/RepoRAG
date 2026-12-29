from __future__ import annotations

import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from reporag.agent.evidence_store import EvidenceStore
from reporag.agent.tools import (
    RepositoryExplorer,
    RepositorySnapshotError,
    RepositoryToolError,
    ToolLimits,
    ToolSecurityError,
)
from reporag.chunking.models import Chunk
from reporag.retrieval.models import SearchResult


class FakeRetriever:
    def __init__(self, results=()) -> None:
        self.results = tuple(results)
        self.calls: list[tuple[str, str, int]] = []

    def retrieve(self, question: str, method: str, top_k: int):
        self.calls.append((question, method, top_k))
        return self.results[:top_k]

    def fingerprint(self, method: str) -> str:
        return f"{method}-fp"


def _make_chunk(
    chunk_id: str,
    file_path: str,
    symbol_name: str | None,
    *,
    parent_symbol: str | None = None,
    start_line: int = 1,
    end_line: int = 3,
    content: str = "def fn():\n    return 1\n",
) -> Chunk:
    return Chunk(
        chunk_id=chunk_id,
        repository="sample_repo",
        commit_hash=None,
        file_path=file_path,
        language="Python",
        chunk_type="function",
        symbol_name=symbol_name,
        parent_symbol=parent_symbol,
        start_line=start_line,
        end_line=end_line,
        part_index=None,
        part_count=1,
        content_hash=f"h-{chunk_id}",
        content=content,
        parser_status="parsed",
    )


class RepositoryExplorerTests(unittest.TestCase):
    def _create_sample_repo(self, root: Path) -> Path:
        repo = root / "sample_repo"
        (repo / "src").mkdir(parents=True)
        (repo / "docs").mkdir(parents=True)
        (repo / "node_modules" / "pkg").mkdir(parents=True)
        (repo / ".git").mkdir(parents=True)

        (repo / "src" / "auth.py").write_text(
            "class AuthService:\n"
            "    def verify_token(self, token: str) -> bool:\n"
            "        return token == 'ok'\n",
            encoding="utf-8",
        )
        (repo / "src" / "main.py").write_text(
            "\n".join(f"line_{idx} = {idx}" for idx in range(1, 21)) + "\n",
            encoding="utf-8",
        )
        (repo / "docs" / "README.md").write_text(
            "# Sample Repo\nverify_token documentation\n",
            encoding="utf-8",
        )
        (repo / ".env").write_text("SECRET_KEY=do_not_read\n", encoding="utf-8")
        (repo / "cert.pem").write_text("PRIVATE KEY\n", encoding="utf-8")
        (repo / "bin.py").write_bytes(b"abc\x00def")
        (repo / "node_modules" / "pkg" / "index.js").write_text(
            "function verify_token() {}\n", encoding="utf-8"
        )
        (repo / ".git" / "config").write_text("[core]\n", encoding="utf-8")
        return repo

    def test_list_files_respects_exclusions_and_bounds(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            repo = self._create_sample_repo(Path(tmp))
            explorer = RepositoryExplorer(
                repo,
                FakeRetriever(),
                limits=ToolLimits(max_list_entries=2),
            )
            listing = explorer.list_files()
            self.assertTrue(listing.truncated)
            self.assertEqual(len(listing.files), 2)
            self.assertEqual(listing.files, ("docs/README.md", "src/auth.py"))

            all_listing = RepositoryExplorer(repo, FakeRetriever()).list_files()
            self.assertNotIn(".env", all_listing.files)
            self.assertNotIn("cert.pem", all_listing.files)
            self.assertNotIn("node_modules/pkg/index.js", all_listing.files)
            self.assertNotIn(".git/config", all_listing.files)

    def test_read_file_lines_and_evidence_store_integration(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            repo = self._create_sample_repo(Path(tmp))
            store = EvidenceStore()
            explorer = RepositoryExplorer(
                repo,
                FakeRetriever(),
                evidence_store=store,
                limits=ToolLimits(max_read_lines=5, max_read_chars=500),
            )
            span = explorer.read_file_lines("src/main.py", 2, 5)
            self.assertEqual(span.source_id, "S1")
            self.assertEqual(span.start_line, 2)
            self.assertEqual(span.end_line, 5)
            self.assertEqual(span.total_file_lines, 20)
            self.assertIn("line_2 = 2", span.content)
            self.assertIn("line_5 = 5", span.content)

            with self.assertRaises(ValueError):
                explorer.read_file_lines("src/main.py", 1, 10)

            with self.assertRaises(RepositoryToolError):
                explorer.read_file_lines("src/missing.py", 1, 2)

    def test_grep_repo_is_bounded_and_skips_excluded_or_binary(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            repo = self._create_sample_repo(Path(tmp))
            explorer = RepositoryExplorer(
                repo,
                FakeRetriever(),
                limits=ToolLimits(max_grep_results=1, max_grep_line_chars=40),
            )
            result = explorer.grep_repo("verify_token")
            self.assertTrue(result.truncated)
            self.assertEqual(len(result.matches), 1)
            self.assertEqual(result.matches[0].file_path, "docs/README.md")

            full = RepositoryExplorer(repo, FakeRetriever()).grep_repo(
                "verify_token", path_prefix="src"
            )
            self.assertFalse(full.truncated)
            self.assertEqual(len(full.matches), 1)
            self.assertEqual(full.matches[0].file_path, "src/auth.py")
            self.assertEqual(full.matches[0].line_number, 2)

    def test_search_chunks_reuses_retriever_and_scope(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            repo = self._create_sample_repo(Path(tmp))
            results = (
                SearchResult(
                    rank=1,
                    chunk_id="doc-1",
                    score=0.9,
                    repository="sample_repo",
                    file_path="docs/README.md",
                    language="Markdown",
                    chunk_type="fallback",
                    symbol_name=None,
                    parent_symbol=None,
                    start_line=1,
                    end_line=2,
                    content="# Sample Repo\n",
                ),
                SearchResult(
                    rank=2,
                    chunk_id="code-1",
                    score=0.8,
                    repository="sample_repo",
                    file_path="src/auth.py",
                    language="Python",
                    chunk_type="method",
                    symbol_name="verify_token",
                    parent_symbol="AuthService",
                    start_line=2,
                    end_line=3,
                    content="def verify_token(self, token: str) -> bool:\n",
                ),
            )
            store = EvidenceStore()
            retriever = FakeRetriever(results)
            explorer = RepositoryExplorer(repo, retriever, evidence_store=store)
            found = explorer.search_chunks(
                "verify token", method="hybrid", evidence_scope="code", top_k=2
            )
            self.assertEqual(len(found.hits), 1)
            self.assertEqual(found.hits[0].chunk_id, "code-1")
            self.assertEqual(found.hits[0].source_id, "S1")
            self.assertEqual(retriever.calls, [("verify token", "hybrid", 50)])

    def test_find_symbol_orders_exact_before_partial_and_handles_missing(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            repo = self._create_sample_repo(Path(tmp))
            chunks = (
                _make_chunk("c2", "src/b.py", "verify_token_extra", start_line=10),
                _make_chunk(
                    "c1",
                    "src/auth.py",
                    "verify_token",
                    parent_symbol="AuthService",
                    start_line=2,
                ),
            )
            explorer = RepositoryExplorer(repo, FakeRetriever(), chunks=chunks)
            exact = explorer.find_symbol("verify_token")
            self.assertEqual([m.chunk_id for m in exact.matches], ["c1", "c2"])

            qualified = explorer.find_symbol("AuthService.verify_token")
            self.assertEqual([m.chunk_id for m in qualified.matches], ["c1"])

            missing = explorer.find_symbol("does_not_exist")
            self.assertEqual(missing.matches, ())

    def test_security_rejects_traversal_sensitive_binary_and_symlinks(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            repo = self._create_sample_repo(Path(tmp))
            explorer = RepositoryExplorer(repo, FakeRetriever())

            for bad_path in (
                "../outside.py",
                "src/../../outside.py",
                "/etc/passwd",
                "C:\\Windows\\win.ini",
                ".env",
                "cert.pem",
                "bin.py",
                "node_modules/pkg/index.js",
                ".git/config",
            ):
                with self.subTest(bad_path=bad_path):
                    with self.assertRaises(ToolSecurityError):
                        explorer.read_file_lines(bad_path, 1, 1)

            # Symlink check (mocked so it is deterministic regardless of OS symlink privileges).
            with patch.object(Path, "is_symlink", return_value=True):
                with self.assertRaises(ToolSecurityError):
                    explorer.read_file_lines("src/auth.py", 1, 1)

    def test_snapshot_consistency_checks(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            repo = self._create_sample_repo(Path(tmp))
            with self.assertRaises(RepositorySnapshotError):
                RepositoryExplorer(
                    repo,
                    FakeRetriever(),
                    expected_repository="different_repo",
                )

            with self.assertRaises(RepositorySnapshotError):
                RepositoryExplorer(
                    repo,
                    FakeRetriever(),
                    expected_commit_hash="deadbeef",
                )

            # Initialize a real git repo and verify commit match succeeds.
            subprocess.run(["git", "init"], cwd=repo, check=True, capture_output=True)
            subprocess.run(
                ["git", "config", "user.email", "test@example.com"],
                cwd=repo,
                check=True,
                capture_output=True,
            )
            subprocess.run(
                ["git", "config", "user.name", "Tester"],
                cwd=repo,
                check=True,
                capture_output=True,
            )
            subprocess.run(["git", "add", "src/auth.py"], cwd=repo, check=True, capture_output=True)
            subprocess.run(
                ["git", "commit", "-m", "init"],
                cwd=repo,
                check=True,
                capture_output=True,
            )
            head = subprocess.run(
                ["git", "rev-parse", "HEAD"],
                cwd=repo,
                check=True,
                capture_output=True,
                text=True,
            ).stdout.strip()

            ok = RepositoryExplorer(
                repo,
                FakeRetriever(),
                expected_repository="sample_repo",
                expected_commit_hash=head,
            )
            self.assertEqual(ok.repository_name, "sample_repo")
