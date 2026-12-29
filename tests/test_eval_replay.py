from __future__ import annotations

import json
import subprocess
import tempfile
import unittest
from pathlib import Path

from reporag.eval.replay import ReplayError, reconstruct_evidence, replay_verification
from reporag.generation.protocol import GenerationResult


class MockReplayGenerator:
    def __init__(self, *, effort: str | None = None, efforts: list[str | None] | None = None):
        self.effort = effort
        self.efforts = efforts if efforts is not None else []

    def with_reasoning_effort(self, effort: str | None):
        return MockReplayGenerator(effort=effort, efforts=self.efforts)

    def generate(self, instructions: str, user_input: str) -> GenerationResult:
        self.efforts.append(self.effort)
        if "Extract atomic factual" in instructions:
            text = json.dumps(
                {
                    "claims": [
                        {"text": f"Claim {i} [S1].", "cited_source_ids": ["S1"]}
                        for i in range(42)
                    ]
                }
            )
        else:
            import re
            ids = re.findall(r"- (C[1-9][0-9]*):", user_input)
            text = json.dumps(
                {
                    "verdicts": [
                        {"claim_id": cid, "status": "SUPPORTED", "explanation": "ok"}
                        for cid in ids
                    ]
                }
            )
        return GenerationResult(
            text=text,
            provider="fake",
            model="deepseek-flash",
            usage={"input_tokens": 10, "output_tokens": 5, "total_tokens": 15},
            latency_seconds=0.01,
        )


def _init_repo(root: Path) -> tuple[Path, str]:
    repo = root / "sample_repo"
    (repo / "src").mkdir(parents=True)
    (repo / "src" / "a.py").write_text("def alpha():\n    return 1\n", encoding="utf-8")
    (repo / "src" / "b.py").write_text("def beta():\n    return 2\n", encoding="utf-8")
    subprocess.run(["git", "init"], cwd=repo, check=True, capture_output=True)
    subprocess.run(["git", "config", "user.email", "a@b.c"], cwd=repo, check=True, capture_output=True)
    subprocess.run(["git", "config", "user.name", "Test"], cwd=repo, check=True, capture_output=True)
    subprocess.run(["git", "add", "."], cwd=repo, check=True, capture_output=True)
    subprocess.run(["git", "commit", "-m", "init"], cwd=repo, check=True, capture_output=True)
    commit = subprocess.run(
        ["git", "rev-parse", "HEAD"], cwd=repo, check=True, capture_output=True, text=True
    ).stdout.strip()
    return repo, commit


class ReplayTests(unittest.TestCase):
    def test_reconstructs_all_evidence_items_and_checks_missing_citations(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            repo, commit = _init_repo(root)
            record = {
                "question_id": "q1",
                "repository": "sample_repo",
                "commit_hash": commit,
                "mode": "agent_verified",
                "original_answer": "Alpha [S1] calls beta [S2].",
                "cited_source_ids": ["S1", "S2"],
                "unknown_source_ids": [],
                "citations_valid": True,
                "retrieved_evidence": [
                    {"source_id": "S1", "file_path": "src/a.py", "start_line": 1, "end_line": 2, "symbol_name": "alpha"},
                    {"source_id": "S2", "file_path": "src/b.py", "start_line": 1, "end_line": 2, "symbol_name": "beta"},
                ],
            }
            ev = reconstruct_evidence(record, repo, chunks_root=root / "no_chunks")
            self.assertEqual([e.source_id for e in ev], ["S1", "S2"])
            self.assertIn("def alpha", ev[0].content)
            self.assertIn("def beta", ev[1].content)

            # Missing cited S3 raises ReplayError.
            bad_record = dict(record, original_answer="Alpha [S1] and [S3].")
            with self.assertRaises(ReplayError):
                reconstruct_evidence(bad_record, repo, chunks_root=root / "no_chunks")

            # Commit mismatch raises ReplayError.
            with self.assertRaises(ReplayError):
                reconstruct_evidence(dict(record, commit_hash="deadbeef"), repo, chunks_root=root / "no_chunks")

    def test_replay_uses_none_reasoning_for_extraction_and_reports_incomplete_coverage(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            repo, commit = _init_repo(root)
            runs_path = root / "runs.jsonl"
            bench_path = root / "bench.jsonl"
            record = {
                "question_id": "q1",
                "repository": "sample_repo",
                "commit_hash": commit,
                "mode": "agent_verified",
                "original_answer": "Alpha [S1].",
                "cited_source_ids": ["S1"],
                "unknown_source_ids": [],
                "citations_valid": True,
                "retrieved_evidence": [
                    {"source_id": "S1", "file_path": "src/a.py", "start_line": 1, "end_line": 2, "symbol_name": "alpha"},
                ],
            }
            runs_path.write_text(json.dumps(record) + "\n", encoding="utf-8")
            bench_path.write_text(
                json.dumps(
                    {
                        "question_id": "q1",
                        "repository": "sample_repo",
                        "commit_hash": commit,
                        "question_type": "local",
                        "question": "How does alpha work?",
                        "reference_answer": "Returns 1",
                        "gold_facts": ["Returns 1"],
                        "gold_spans": [{"file_path": "src/a.py", "start_line": 1, "end_line": 2}],
                    }
                )
                + "\n",
                encoding="utf-8",
            )
            gen = MockReplayGenerator()
            res = replay_verification(
                runs_jsonl=runs_path,
                benchmark_path=bench_path,
                question_id="q1",
                repo_root=repo,
                generator=gen,
                chunks_root=root / "no_chunks",
            )
            self.assertEqual(gen.efforts, ["none", None, None, None, None])
            self.assertEqual(res.status, "partial_verification")
            self.assertEqual(res.verification_report.verification_status, "incomplete_coverage")
            self.assertEqual(res.verification_report.total_claims, 40)
            self.assertTrue(res.verification_report.claims_truncated)
            self.assertEqual(res.verification_report.unverified_claim_count, 2)
