from __future__ import annotations

import json
import subprocess
import tempfile
import unittest
from pathlib import Path

from reporag.agent import (
    ActionValidationError,
    AgentConfig,
    EvidenceStore,
    FAILED_PLANNING_ANSWER,
    INSUFFICIENT_EVIDENCE_ANSWER,
    RepositoryExplorer,
    RepositorySnapshotError,
    parse_agent_action,
    run_agent_qa,
)
from reporag.chunking.models import Chunk
from reporag.generation.fake import FakeGenerator
from reporag.generation.protocol import GenerationResult
from reporag.qa.service import answer_question
from reporag.retrieval.models import SearchResult


class ScriptedGenerator:
    """Deterministic offline GeneratorProvider returning scripted responses."""

    def __init__(
        self,
        responses: list[str],
        *,
        usages: list[dict[str, int] | None] | None = None,
    ) -> None:
        self._responses = list(responses)
        self._usages = list(usages) if usages is not None else None
        self.calls: list[tuple[str, str]] = []

    def generate(self, instructions: str, user_input: str) -> GenerationResult:
        idx = len(self.calls)
        self.calls.append((instructions, user_input))
        if idx >= len(self._responses):
            raise AssertionError(f"ScriptedGenerator exhausted at call {idx + 1}")
        usage = (
            self._usages[idx]
            if self._usages is not None and idx < len(self._usages)
            else {"input_tokens": 10, "output_tokens": 5, "total_tokens": 15}
        )
        return GenerationResult(
            text=self._responses[idx],
            provider="fake",
            model="scripted-fake-v1",
            response_id=f"resp-{idx + 1}",
            usage=usage,
            latency_seconds=0.01,
        )


class FakeRetriever:
    def __init__(self, results=()) -> None:
        self.results = tuple(results)
        self.calls: list[tuple[str, str, int]] = []

    def retrieve(self, question: str, method: str, top_k: int):
        self.calls.append((question, method, top_k))
        return self.results[:top_k]

    def fingerprint(self, method: str) -> str:
        return f"{method}-fp"


def _chunk(
    chunk_id: str,
    file_path: str,
    symbol_name: str,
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


class AgentControllerTests(unittest.TestCase):
    def _create_repo(self, root: Path, *, with_git: bool = False) -> tuple[Path, str | None]:
        repo = root / "sample_repo"
        (repo / "src").mkdir(parents=True)
        (repo / "src" / "auth.py").write_text(
            "from .session import verify_session\n"
            "\n"
            "def authenticate(token: str) -> bool:\n"
            "    return verify_session(token)\n",
            encoding="utf-8",
        )
        (repo / "src" / "session.py").write_text(
            "def verify_session(token: str) -> bool:\n"
            "    return token.startswith('valid_')\n",
            encoding="utf-8",
        )
        commit_hash = None
        if with_git:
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
            subprocess.run(["git", "add", "."], cwd=repo, check=True, capture_output=True)
            subprocess.run(
                ["git", "commit", "-m", "init"],
                cwd=repo,
                check=True,
                capture_output=True,
            )
            commit_hash = subprocess.run(
                ["git", "rev-parse", "HEAD"],
                cwd=repo,
                check=True,
                capture_output=True,
                text=True,
            ).stdout.strip()
        return repo, commit_hash

    def _search_results(self) -> tuple[SearchResult, ...]:
        return (
            SearchResult(
                rank=1,
                chunk_id="c-auth",
                score=0.95,
                repository="sample_repo",
                file_path="src/auth.py",
                language="Python",
                chunk_type="function",
                symbol_name="authenticate",
                parent_symbol=None,
                start_line=3,
                end_line=4,
                content="def authenticate(token: str) -> bool:\n    return verify_session(token)",
            ),
        )

    def test_one_retrieval_step_and_final_answer(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            repo, _ = self._create_repo(Path(tmp))
            explorer = RepositoryExplorer(
                repo, FakeRetriever(self._search_results()), evidence_store=EvidenceStore()
            )
            gen = ScriptedGenerator(
                [
                    json.dumps(
                        {
                            "action": "tool_call",
                            "tool": "search_chunks",
                            "arguments": {"query": "authenticate", "top_k": 1},
                        }
                    ),
                    json.dumps({"action": "final_answer"}),
                    "Authentication delegates to `verify_session` [S1].",
                ]
            )
            result = run_agent_qa("How does authenticate work?", explorer, gen)
            self.assertEqual(result.status, "completed")
            self.assertEqual(result.stopping_reason, "final_answer")
            self.assertTrue(result.citations_valid)
            self.assertEqual(result.cited_source_ids, ("S1",))
            self.assertEqual(result.trace.tool_calls, 1)
            self.assertEqual(result.trace.llm_calls, 3)

    def test_multi_step_cross_file_exploration_and_symbol_lookup(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            repo, commit = self._create_repo(Path(tmp), with_git=True)
            chunks = (
                _chunk(
                    "c-auth",
                    "src/auth.py",
                    "authenticate",
                    start_line=3,
                    end_line=4,
                    content="def authenticate(token: str) -> bool:\n    return verify_session(token)",
                ),
            )
            explorer = RepositoryExplorer(
                repo,
                FakeRetriever(self._search_results()),
                chunks=chunks,
                expected_commit_hash=commit,
                evidence_store=EvidenceStore(),
            )
            gen = ScriptedGenerator(
                [
                    json.dumps(
                        {
                            "action": "tool_call",
                            "tool": "find_symbol",
                            "arguments": {"symbol_name": "authenticate"},
                        }
                    ),
                    json.dumps(
                        {
                            "action": "tool_call",
                            "tool": "grep_repo",
                            "arguments": {"pattern": "def verify_session"},
                        }
                    ),
                    json.dumps(
                        {
                            "action": "tool_call",
                            "tool": "read_file_lines",
                            "arguments": {
                                "file_path": "src/session.py",
                                "start_line": 1,
                                "end_line": 2,
                            },
                        }
                    ),
                    json.dumps({"action": "final_answer"}),
                    "`authenticate` [S1] calls `verify_session` which checks the `'valid_'` prefix [S2].",
                ]
            )
            result = run_agent_qa(
                "How are tokens validated across files?",
                explorer,
                gen,
                question_id="q-cross-1",
            )
            self.assertEqual(result.status, "completed")
            self.assertEqual(result.stopping_reason, "final_answer")
            self.assertEqual(result.cited_source_ids, ("S1", "S2"))
            self.assertTrue(result.citations_valid)
            self.assertEqual(len(result.evidence), 2)
            self.assertEqual(result.evidence[0].file_path, "src/auth.py")
            self.assertEqual(result.evidence[1].file_path, "src/session.py")
            self.assertEqual(result.trace.commit_hash, commit)

    def test_max_steps_and_max_tool_calls_limits(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            repo, _ = self._create_repo(Path(tmp))
            explorer = RepositoryExplorer(
                repo, FakeRetriever(self._search_results()), evidence_store=EvidenceStore()
            )
            gen = ScriptedGenerator(
                [
                    json.dumps(
                        {
                            "action": "tool_call",
                            "tool": "search_chunks",
                            "arguments": {"query": "authenticate"},
                        }
                    ),
                    "Answer from limited budget [S1].",
                ]
            )
            res_calls = run_agent_qa(
                "Where is auth?",
                explorer,
                gen,
                config=AgentConfig(max_steps=5, max_tool_calls=1),
            )
            self.assertEqual(res_calls.stopping_reason, "max_tool_calls_reached")
            self.assertEqual(res_calls.status, "budget_exhausted")
            self.assertTrue(res_calls.citations_valid)

            explorer2 = RepositoryExplorer(
                repo, FakeRetriever(self._search_results()), evidence_store=EvidenceStore()
            )
            gen2 = ScriptedGenerator(
                [
                    json.dumps(
                        {
                            "action": "tool_call",
                            "tool": "list_files",
                            "arguments": {},
                        }
                    ),
                    json.dumps(
                        {
                            "action": "tool_call",
                            "tool": "search_chunks",
                            "arguments": {"query": "authenticate"},
                        }
                    ),
                    "Answer at step limit [S1].",
                ]
            )
            res_steps = run_agent_qa(
                "Where is auth?",
                explorer2,
                gen2,
                config=AgentConfig(max_steps=2, max_tool_calls=8, no_new_evidence_patience=3),
            )
            self.assertEqual(res_steps.stopping_reason, "max_steps_reached")
            self.assertEqual(res_steps.status, "budget_exhausted")

    def test_repeated_action_and_no_new_evidence_stopping(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            repo, _ = self._create_repo(Path(tmp))
            explorer = RepositoryExplorer(
                repo, FakeRetriever(self._search_results()), evidence_store=EvidenceStore()
            )
            same_call = json.dumps(
                {
                    "action": "tool_call",
                    "tool": "search_chunks",
                    "arguments": {"query": "authenticate"},
                }
            )
            gen = ScriptedGenerator([same_call, same_call, "Auth [S1]."])
            rep = run_agent_qa("Where is auth?", explorer, gen)
            self.assertEqual(rep.stopping_reason, "repeated_action")
            self.assertEqual(rep.status, "completed")
            self.assertEqual(rep.trace.tool_calls, 1)

            explorer2 = RepositoryExplorer(
                repo, FakeRetriever(()), evidence_store=EvidenceStore()
            )
            gen2 = ScriptedGenerator(
                [
                    json.dumps(
                        {
                            "action": "tool_call",
                            "tool": "grep_repo",
                            "arguments": {"pattern": "nonexistent_1"},
                        }
                    ),
                    json.dumps(
                        {
                            "action": "tool_call",
                            "tool": "grep_repo",
                            "arguments": {"pattern": "nonexistent_2"},
                        }
                    ),
                ]
            )
            no_ev = run_agent_qa(
                "Missing symbol?",
                explorer2,
                gen2,
                config=AgentConfig(no_new_evidence_patience=2),
            )
            self.assertEqual(no_ev.stopping_reason, "no_new_evidence")
            self.assertEqual(no_ev.status, "insufficient_evidence")
            self.assertEqual(no_ev.answer_text, INSUFFICIENT_EVIDENCE_ANSWER)
            self.assertFalse(no_ev.citations_valid)

            # Navigation-only tools with non-empty results should not trigger premature stop.
            explorer3 = RepositoryExplorer(
                repo, FakeRetriever(()), evidence_store=EvidenceStore()
            )
            gen3 = ScriptedGenerator(
                [
                    json.dumps({"action": "tool_call", "tool": "list_files", "arguments": {}}),
                    json.dumps(
                        {
                            "action": "tool_call",
                            "tool": "grep_repo",
                            "arguments": {"pattern": "verify_session"},
                        }
                    ),
                    json.dumps(
                        {
                            "action": "tool_call",
                            "tool": "read_file_lines",
                            "arguments": {
                                "file_path": "src/session.py",
                                "start_line": 1,
                                "end_line": 2,
                            },
                        }
                    ),
                    json.dumps({"action": "final_answer"}),
                    "Verified via navigation [S1].",
                ]
            )
            nav_ok = run_agent_qa(
                "How is session verified?",
                explorer3,
                gen3,
                config=AgentConfig(no_new_evidence_patience=2),
            )
            self.assertEqual(nav_ok.status, "completed")
            self.assertEqual(nav_ok.stopping_reason, "final_answer")
            self.assertTrue(nav_ok.citations_valid)

    def test_invalid_json_retry_unknown_tool_and_tool_error_recovery(self) -> None:
        with self.assertRaises(ActionValidationError):
            parse_agent_action('{"action":"tool_call","tool":"run_shell","arguments":{}}', AgentConfig())
        with self.assertRaises(ActionValidationError):
            parse_agent_action(
                '{"action":"tool_call","tool":"read_file_lines","arguments":{"file_path":"a.py","start_line":5,"end_line":2}}',
                AgentConfig(),
            )

        with tempfile.TemporaryDirectory() as tmp:
            repo, _ = self._create_repo(Path(tmp))
            # Recover from 1 malformed JSON, then recover from missing file error.
            explorer = RepositoryExplorer(
                repo, FakeRetriever(self._search_results()), evidence_store=EvidenceStore()
            )
            gen = ScriptedGenerator(
                [
                    "not valid json",
                    json.dumps(
                        {
                            "action": "tool_call",
                            "tool": "read_file_lines",
                            "arguments": {
                                "file_path": "src/missing.py",
                                "start_line": 1,
                                "end_line": 5,
                            },
                        }
                    ),
                    json.dumps(
                        {
                            "action": "tool_call",
                            "tool": "read_file_lines",
                            "arguments": {
                                "file_path": "src/session.py",
                                "start_line": 1,
                                "end_line": 2,
                            },
                        }
                    ),
                    json.dumps({"action": "final_answer"}),
                    "Verified in session [S1].",
                ]
            )
            recovered = run_agent_qa(
                "How is session verified?",
                explorer,
                gen,
                config=AgentConfig(max_format_retries=1, no_new_evidence_patience=2),
            )
            self.assertEqual(recovered.status, "completed")
            self.assertFalse(recovered.trace.steps[0].tool_success)
            self.assertTrue(recovered.trace.steps[1].tool_success)

            # Repeated invalid JSON stops gracefully.
            explorer_fail = RepositoryExplorer(
                repo, FakeRetriever(), evidence_store=EvidenceStore()
            )
            gen_fail = ScriptedGenerator(["bad json 1", "bad json 2"])
            failed = run_agent_qa(
                "Q?",
                explorer_fail,
                gen_fail,
                config=AgentConfig(max_format_retries=1),
            )
            self.assertEqual(failed.status, "failed")
            self.assertEqual(failed.stopping_reason, "invalid_action_limit")
            self.assertEqual(failed.answer_text, FAILED_PLANNING_ANSWER)

    def test_trace_serialization_usage_and_standard_qa_compatibility(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            repo, commit = self._create_repo(Path(tmp), with_git=True)
            retriever = FakeRetriever(self._search_results())

            # Usage is None when provider does not supply usage (never fabricated).
            explorer = RepositoryExplorer(
                repo, retriever, expected_commit_hash=commit, evidence_store=EvidenceStore()
            )
            gen_no_usage = ScriptedGenerator(
                [
                    json.dumps(
                        {
                            "action": "tool_call",
                            "tool": "search_chunks",
                            "arguments": {"query": "authenticate"},
                        }
                    ),
                    json.dumps({"action": "final_answer"}),
                    "Auth [S1].",
                ],
                usages=[None, None, None],
            )
            res = run_agent_qa("Where is auth?", explorer, gen_no_usage, question_id="q-1")
            self.assertIsNone(res.usage)
            self.assertIsNone(res.trace.total_usage)
            parsed_trace = json.loads(res.trace.to_json())
            self.assertEqual(parsed_trace["question_id"], "q-1")
            self.assertEqual(parsed_trace["commit_hash"], commit)
            self.assertGreaterEqual(res.total_latency_seconds, 0.0)

            # Snapshot mismatch still raises RepositorySnapshotError.
            with self.assertRaises(RepositorySnapshotError):
                RepositoryExplorer(repo, retriever, expected_commit_hash="000000")

            # Standard single-turn QA remains unaffected.
            std_res = answer_question(
                "Where is auth?",
                retriever,
                FakeGenerator("Standard answer [S1]."),
            )
            self.assertTrue(std_res.citations_valid)
            self.assertEqual(std_res.cited_source_ids, ("S1",))
