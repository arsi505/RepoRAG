from __future__ import annotations

import json
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

from reporag.agent import (
    AgentConfig,
    AgentControllerError,
    AgentQAResult,
    AgentStepTrace,
    AgentTrace,
    VerificationReport,
    VerifiedAgentQAResult,
)
from reporag.api.app import _MAX_OBSERVATION_SUMMARY_CHARS, app
from reporag.api.dependencies import RepositoryQAExecutor, get_qa_executor
from reporag.chunking.models import Chunk
from reporag.embeddings.config import DEFAULT_EMBEDDING_CONFIG
from reporag.embeddings.index import EmbeddingIndex, IndexMetadata
from reporag.generation.protocol import GenerationResult
from reporag.lexical.index import build_index as build_bm25_index
from reporag.qa.models import Evidence, QAResult


def _sample_evidence() -> tuple[Evidence, ...]:
    return (
        Evidence(
            source_id="S1",
            chunk_id="c1",
            retrieval_rank=1,
            repository="sample_repo",
            file_path="src/auth.py",
            language="Python",
            chunk_type="function",
            symbol_name="authenticate",
            parent_symbol=None,
            start_line=1,
            end_line=2,
            content="def authenticate(token):\n    return True\n",
        ),
    )


def _agent_qa_result(*, status: str = "completed", obs: str = "Found 1 hit") -> AgentQAResult:
    ev = _sample_evidence()
    trace = AgentTrace(
        question_id="q-1",
        question="Where is auth?",
        repository="sample_repo",
        commit_hash="abc123",
        config=AgentConfig().to_dict(),
        steps=(
            AgentStepTrace(
                step_number=1,
                action_type="tool_call",
                tool_name="search_chunks",
                arguments={"query": "auth"},
                tool_success=True,
                observation_summary=obs,
                new_evidence_ids=("S1",),
                latency_seconds=0.02,
            ),
        ),
        stopping_reason="final_answer",
        status=status,
        llm_calls=2,
        tool_calls=1,
        total_usage={"input_tokens": 30, "output_tokens": 12, "total_tokens": 42},
        total_latency_seconds=0.15,
    )
    return AgentQAResult(
        question_id="q-1",
        question="Where is auth?",
        answer_text="Auth is in `src/auth.py` [S1]." if status == "completed" else "Failed.",
        status=status,
        stopping_reason="final_answer",
        evidence=ev,
        cited_source_ids=("S1",) if status == "completed" else (),
        unknown_source_ids=(),
        citations_valid=status == "completed",
        context_text="context",
        trace=trace,
        provider="deepseek",
        model="deepseek-flash",
        usage=trace.total_usage,
        total_latency_seconds=0.15,
    )


class FakeModeExecutor:
    def __init__(self, outcome=None, error: Exception | None = None) -> None:
        self.outcome = outcome
        self.error = error
        self.requests = []

    def execute(self, request):
        self.requests.append(request)
        if self.error is not None:
            raise self.error
        return self.outcome


def _base_payload(mode: str | None = None) -> dict[str, object]:
    body: dict[str, object] = {
        "repository": "D:\\Repositories\\sample_repo",
        "question": "Where is auth?",
        "retrieval_method": "hybrid",
        "evidence_scope": "all",
        "provider": "deepseek",
        "context_k": 5,
        "max_output_tokens": 2000,
    }
    if mode is not None:
        body["mode"] = mode
    return body


class APIAgentModesTests(unittest.TestCase):
    def setUp(self) -> None:
        self.client = TestClient(app)

    def tearDown(self) -> None:
        app.dependency_overrides.clear()

    def test_standard_mode_default_backward_compatibility(self) -> None:
        std = QAResult(
            question="Where is auth?",
            answer_text="Auth [S1].",
            retrieval_method="hybrid",
            context_k=5,
            evidence_scope="all",
            cited_source_ids=("S1",),
            unknown_source_ids=(),
            citations_valid=True,
            evidence=_sample_evidence(),
            context_text="ctx",
            qa_fingerprint="fp",
            provider="deepseek",
            model="deepseek-flash",
            usage={"total_tokens": 10},
            generation_latency_seconds=0.5,
        )
        fake = FakeModeExecutor(std)
        app.dependency_overrides[get_qa_executor] = lambda: fake

        res = self.client.post("/api/qa", json=_base_payload())
        self.assertEqual(res.status_code, 200)
        body = res.json()
        self.assertEqual(body["mode"], "standard")
        self.assertEqual(body["status"], "completed")
        self.assertIsNone(body["agent_trace"])
        self.assertIsNone(body["verification"])
        self.assertEqual(fake.requests[0].mode, "standard")

    def test_agent_mode_and_bounded_trace_serialization(self) -> None:
        long_obs = "x" * (_MAX_OBSERVATION_SUMMARY_CHARS + 50)
        fake = FakeModeExecutor(_agent_qa_result(obs=long_obs))
        app.dependency_overrides[get_qa_executor] = lambda: fake

        res = self.client.post("/api/qa", json=_base_payload(mode="agent"))
        self.assertEqual(res.status_code, 200)
        body = res.json()
        self.assertEqual(body["mode"], "agent")
        self.assertEqual(body["status"], "completed")
        self.assertTrue(body["citations_valid"])
        self.assertIsNone(body["verification"])
        self.assertEqual(body["agent_trace"]["tool_calls"], 1)
        self.assertEqual(
            len(body["agent_trace"]["steps"][0]["observation_summary"]),
            _MAX_OBSERVATION_SUMMARY_CHARS,
        )

    def test_verified_mode_and_verification_failure(self) -> None:
        agent_res = _agent_qa_result()
        verified_ok = VerifiedAgentQAResult(
            question_id="q-1",
            question="Where is auth?",
            original_answer_text="Auth [S1].",
            final_answer_text="Auth is in `src/auth.py` [S1].",
            revised=True,
            abstained=False,
            status="completed",
            evidence=agent_res.evidence,
            cited_source_ids=("S1",),
            unknown_source_ids=(),
            citations_valid=True,
            verification_report=VerificationReport(
                verification_status="completed",
                total_claims=1,
                supported_count=1,
                partially_supported_count=0,
                unsupported_count=0,
                claims=(),
            ),
            agent_result=agent_res,
            total_usage={"total_tokens": 60},
            total_latency_seconds=0.3,
        )
        app.dependency_overrides[get_qa_executor] = lambda: FakeModeExecutor(verified_ok)
        res = self.client.post("/api/qa", json=_base_payload(mode="agent_verified"))
        self.assertEqual(res.status_code, 200)
        body = res.json()
        self.assertEqual(body["mode"], "agent_verified")
        self.assertTrue(body["verification"]["revised"])
        self.assertEqual(body["verification"]["supported_count"], 1)

        verified_fail = VerifiedAgentQAResult(
            question_id="q-1",
            question="Where is auth?",
            original_answer_text="Auth [S1].",
            final_answer_text="Auth [S1].",
            revised=False,
            abstained=False,
            status="verification_failed",
            evidence=agent_res.evidence,
            cited_source_ids=("S1",),
            unknown_source_ids=(),
            citations_valid=True,
            verification_report=VerificationReport(
                verification_status="failed",
                total_claims=0,
                supported_count=0,
                partially_supported_count=0,
                unsupported_count=0,
                claims=(),
                unverified_reason="Provider timeout",
            ),
            agent_result=agent_res,
        )
        app.dependency_overrides[get_qa_executor] = lambda: FakeModeExecutor(verified_fail)
        res_fail = self.client.post("/api/qa", json=_base_payload(mode="agent_verified"))
        self.assertEqual(res_fail.status_code, 200)
        self.assertEqual(res_fail.json()["status"], "verification_failed")
        self.assertEqual(res_fail.json()["verification"]["verification_status"], "failed")

    def test_invalid_mode_and_agent_failure_rejected(self) -> None:
        res = self.client.post("/api/qa", json=_base_payload(mode="invalid_mode"))
        self.assertEqual(res.status_code, 422)
        self.assertEqual(res.json()["code"], "invalid_request")

        app.dependency_overrides[get_qa_executor] = lambda: FakeModeExecutor(_agent_qa_result(status="failed"))
        res_agent_fail = self.client.post("/api/qa", json=_base_payload(mode="agent"))
        self.assertEqual(res_agent_fail.status_code, 200)
        self.assertEqual(res_agent_fail.json()["status"], "failed")

    def test_executor_dependency_construction_and_snapshot_protection(self) -> None:
        import numpy as np
        from reporag.api.schemas import QARequest

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            repo = root / "sample_repo"
            (repo / "src").mkdir(parents=True)
            (repo / "src" / "auth.py").write_text("def auth():\n    return True\n", encoding="utf-8")
            subprocess.run(["git", "init"], cwd=repo, check=True, capture_output=True)
            subprocess.run(["git", "config", "user.email", "a@b.c"], cwd=repo, check=True, capture_output=True)
            subprocess.run(["git", "config", "user.name", "Test"], cwd=repo, check=True, capture_output=True)
            subprocess.run(["git", "add", "."], cwd=repo, check=True, capture_output=True)
            subprocess.run(["git", "commit", "-m", "init"], cwd=repo, check=True, capture_output=True)
            head = subprocess.run(
                ["git", "rev-parse", "HEAD"], cwd=repo, check=True, capture_output=True, text=True
            ).stdout.strip()

            chunk = Chunk(
                chunk_id="c1",
                repository="sample_repo",
                commit_hash=head,
                file_path="src/auth.py",
                language="Python",
                chunk_type="function",
                symbol_name="auth",
                parent_symbol=None,
                start_line=1,
                end_line=2,
                part_index=None,
                part_count=1,
                content_hash="h1",
                content="def auth():\n    return True",
                parser_status="parsed",
            )
            vec_meta = IndexMetadata(
                repository="sample_repo",
                commit_hash=head,
                chunk_count=1,
                ordered_chunk_ids=("c1",),
                source_fingerprint="fp-vec",
                model_name=DEFAULT_EMBEDDING_CONFIG.model_name,
                model_revision=DEFAULT_EMBEDDING_CONFIG.model_revision,
                embedding_dimension=DEFAULT_EMBEDDING_CONFIG.embedding_dimension,
                normalize_embeddings=True,
                text_format_version=DEFAULT_EMBEDDING_CONFIG.text_format_version,
                trusted_code_revision=DEFAULT_EMBEDDING_CONFIG.trusted_code_revision,
                max_sequence_length=DEFAULT_EMBEDDING_CONFIG.max_sequence_length,
                maximum_observed_document_tokens=10,
                documents_over_model_limit=0,
                documents_truncated=0,
                truncated_chunk_ids=(),
                created_at_utc="2026-10-01T00:00:00Z",
            )
            vec_index = EmbeddingIndex(
                metadata=vec_meta,
                chunks=(chunk,),
                embeddings=np.ones(
                    (1, DEFAULT_EMBEDDING_CONFIG.embedding_dimension), dtype=np.float32
                ),
            )
            bm25_index = build_bm25_index((chunk,))

            class ScriptedGen:
                def __init__(self) -> None:
                    self.n = 0

                def generate(self, instructions: str, user_input: str) -> GenerationResult:
                    self.n += 1
                    responses = [
                        json.dumps({"action": "tool_call", "tool": "list_files", "arguments": {}}),
                        json.dumps({"action": "tool_call", "tool": "read_file_lines", "arguments": {"file_path": "src/auth.py", "start_line": 1, "end_line": 2}}),
                        json.dumps({"action": "final_answer"}),
                        "Auth returns True [S1].",
                    ]
                    return GenerationResult(
                        text=responses[self.n - 1],
                        provider="deepseek",
                        model="deepseek-flash",
                        usage={"total_tokens": 5},
                        latency_seconds=0.01,
                    )

            executor = RepositoryQAExecutor(
                vector_root=root / "vec",
                bm25_root=root / "bm25",
                model_cache=root / "cache",
            )
            (root / "vec" / "sample_repo").mkdir(parents=True)
            (root / "bm25" / "sample_repo").mkdir(parents=True)

            with (
                patch("reporag.api.dependencies.load_vector", return_value=vec_index),
                patch("reporag.api.dependencies.load_bm25", return_value=bm25_index),
                patch("reporag.api.dependencies.create_generator", return_value=ScriptedGen()),
            ):
                req = QARequest(repository=str(repo), question="What does auth do?", mode="agent")
                out = executor.execute(req)
                self.assertIsInstance(out, AgentQAResult)
                self.assertEqual(out.status, "completed")
                self.assertEqual(out.cited_source_ids, ("S1",))

            # Snapshot mismatch on commit hash raises 409 stale_artifacts.
            (repo / "src" / "auth.py").write_text("def auth():\n    return False\n", encoding="utf-8")
            subprocess.run(["git", "add", "."], cwd=repo, check=True, capture_output=True)
            subprocess.run(["git", "commit", "-m", "second"], cwd=repo, check=True, capture_output=True)

            with (
                patch("reporag.api.dependencies.load_vector", return_value=vec_index),
                patch("reporag.api.dependencies.load_bm25", return_value=bm25_index),
            ):
                from reporag.api.dependencies import APIRequestError

                with self.assertRaises(APIRequestError) as ctx:
                    executor.execute(QARequest(repository=str(repo), question="Q?", mode="agent"))
                self.assertEqual(ctx.exception.status_code, 409)
                self.assertEqual(ctx.exception.code, "stale_artifacts")
