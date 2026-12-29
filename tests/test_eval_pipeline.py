from __future__ import annotations

import json
import subprocess
import tempfile
import unittest
from pathlib import Path

from reporag.eval import (
    BenchmarkQuestion,
    DatasetValidationError,
    EvaluationConfig,
    EvaluationRunRecord,
    EvidenceRecord,
    GoldSpan,
    HumanLabelRecord,
    compute_aggregate_summary,
    compute_human_label_metrics,
    export_report_artifacts,
    gold_file_recall,
    gold_span_recall,
    load_benchmark,
    run_evaluation,
    validate_benchmark_against_repos,
)
from reporag.generation.protocol import GenerationResult
from reporag.retrieval.models import SearchResult


class FakeRetriever:
    def __init__(self, results=()) -> None:
        self.results = tuple(results)

    def retrieve(self, question: str, method: str, top_k: int):
        return self.results[:top_k]

    def fingerprint(self, method: str) -> str:
        return f"{method}-fp"


class ScriptedEvalGenerator:
    def generate(self, instructions: str, user_input: str) -> GenerationResult:
        if "Respond with a single valid JSON object" in instructions and '"action"' in instructions:
            if "Step 1" not in user_input:
                text = json.dumps(
                    {
                        "action": "tool_call",
                        "tool": "search_chunks",
                        "arguments": {"query": "auth", "top_k": 1},
                    }
                )
            else:
                text = json.dumps({"action": "final_answer"})
        elif "Extract atomic factual" in instructions:
            text = json.dumps(
                {
                    "claims": [
                        {
                            "text": "Auth returns True [S1].",
                            "cited_source_ids": ["S1"],
                        }
                    ]
                }
            )
        elif "Verify each atomic claim" in instructions:
            text = json.dumps(
                {
                    "verdicts": [
                        {
                            "claim_id": "C1",
                            "status": "SUPPORTED",
                            "explanation": "S1 shows return True.",
                        }
                    ]
                }
            )
        else:
            text = "Auth returns True [S1]."
        return GenerationResult(
            text=text,
            provider="fake",
            model="scripted-eval-v1",
            usage={"input_tokens": 10, "output_tokens": 5, "total_tokens": 15},
            latency_seconds=0.01,
        )


def _create_git_repo(root: Path) -> tuple[Path, str]:
    repo = root / "sample_repo"
    (repo / "src").mkdir(parents=True)
    (repo / "src" / "auth.py").write_text(
        "def authenticate(token):\n    return True\n",
        encoding="utf-8",
    )
    subprocess.run(["git", "init"], cwd=repo, check=True, capture_output=True)
    subprocess.run(["git", "config", "user.email", "a@b.c"], cwd=repo, check=True, capture_output=True)
    subprocess.run(["git", "config", "user.name", "Test"], cwd=repo, check=True, capture_output=True)
    subprocess.run(["git", "add", "."], cwd=repo, check=True, capture_output=True)
    subprocess.run(["git", "commit", "-m", "init"], cwd=repo, check=True, capture_output=True)
    commit = subprocess.run(
        ["git", "rev-parse", "HEAD"],
        cwd=repo,
        check=True,
        capture_output=True,
        text=True,
    ).stdout.strip()
    return repo, commit


class EvalPipelineTests(unittest.TestCase):
    def test_dataset_loading_and_validation_errors(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            repo, commit = _create_git_repo(root)
            bench = root / "bench.jsonl"
            q = {
                "question_id": "q1",
                "repository": "sample_repo",
                "commit_hash": commit,
                "question_type": "local",
                "question": "What does authenticate return?",
                "reference_answer": "True",
                "gold_facts": ["Returns True"],
                "gold_spans": [{"file_path": "src/auth.py", "start_line": 1, "end_line": 2}],
                "symbols": ["authenticate"],
                "explanation": "Simple",
                "validation_evidence": "src/auth.py:1-2",
                "review_status": "verified",
            }
            bench.write_text(json.dumps(q) + "\n", encoding="utf-8")
            loaded = load_benchmark(bench)
            self.assertEqual(len(loaded), 1)
            validate_benchmark_against_repos(loaded, {"sample_repo": repo})

            # Out-of-range gold span fails validation.
            bad_q = dict(q, gold_spans=[{"file_path": "src/auth.py", "start_line": 1, "end_line": 99}])
            bench.write_text(json.dumps(bad_q) + "\n", encoding="utf-8")
            with self.assertRaises(DatasetValidationError):
                validate_benchmark_against_repos(load_benchmark(bench), {"sample_repo": repo})

            # Commit mismatch fails validation.
            bad_commit = dict(q, commit_hash="deadbeef")
            bench.write_text(json.dumps(bad_commit) + "\n", encoding="utf-8")
            with self.assertRaises(DatasetValidationError):
                validate_benchmark_against_repos(load_benchmark(bench), {"sample_repo": repo})

    def test_metrics_denominators_missing_usage_and_human_labels(self) -> None:
        q = BenchmarkQuestion(
            question_id="q1",
            repository="sample_repo",
            commit_hash="abc",
            question_type="local",
            question="Q?",
            reference_answer="A",
            gold_facts=("F1", "F2"),
            gold_spans=(GoldSpan("src/auth.py", 1, 5),),
            symbols=("authenticate",),
            explanation="",
            validation_evidence="",
            review_status="verified",
        )
        ev = (EvidenceRecord("S1", "src/auth.py", 2, 4, "authenticate"),)
        self.assertEqual(gold_file_recall(ev, q.gold_spans), 1.0)
        self.assertEqual(gold_span_recall(ev, q.gold_spans), 1.0)

        ok_run = EvaluationRunRecord(
            question_id="q1",
            repository="sample_repo",
            commit_hash="abc",
            question_type="local",
            mode="agent_verified",
            status="completed",
            error=None,
            original_answer="A [S1].",
            final_answer="A [S1].",
            abstained=False,
            revised=False,
            cited_source_ids=("S1",),
            unknown_source_ids=(),
            citations_valid=True,
            retrieved_evidence=ev,
            llm_calls=3,
            tool_calls=1,
            usage=None,  # missing token usage must not be fabricated
            latency_seconds=1.5,
            provenance={"benchmark_hash": "h"},
            verification_report={
                "total_claims": 2,
                "supported_count": 1,
                "claims": [
                    {"claim_id": "C1", "status": "SUPPORTED"},
                    {"claim_id": "C2", "status": "UNSUPPORTED"},
                ],
            },
        )
        failed_run = EvaluationRunRecord(
            question_id="q1",
            repository="sample_repo",
            commit_hash="abc",
            question_type="local",
            mode="agent_verified",
            status="failed",
            error="RuntimeError: boom",
            original_answer="",
            final_answer="",
            abstained=False,
            revised=False,
            cited_source_ids=(),
            unknown_source_ids=(),
            citations_valid=False,
            retrieved_evidence=(),
            llm_calls=0,
            tool_calls=0,
            usage=None,
            latency_seconds=0.1,
            provenance={"benchmark_hash": "h"},
        )
        human = [
            HumanLabelRecord(
                question_id="q1",
                mode="agent_verified",
                gold_fact_hits=(True, False),
                claim_labels=("UNSUPPORTED", "SUPPORTED"),
                failure_category="verification_false_acceptance",
            )
        ]
        summary = compute_aggregate_summary([ok_run, failed_run], [q], human_labels=human)
        mode_stats = summary["per_mode"]["agent_verified"]
        # Failed run is included in denominator (2 runs total).
        self.assertEqual(mode_stats["total_runs"], 2)
        self.assertEqual(mode_stats["failed_runs"], 1)
        self.assertEqual(mode_stats["completion_rate"], 0.5)
        self.assertEqual(mode_stats["error_rate"], 0.5)
        self.assertEqual(mode_stats["measured_token_runs"], 0)
        self.assertIsNone(mode_stats["mean_total_tokens"])

        h_stats = compute_human_label_metrics([ok_run], human)["agent_verified"]
        self.assertEqual(h_stats["gold_fact_recall"], 0.5)
        self.assertEqual(h_stats["verifier_false_acceptance_rate"], 1.0)
        self.assertEqual(h_stats["verifier_false_rejection_rate"], 1.0)

    def test_runner_abc_modes_resumption_and_report_export(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            repo, commit = _create_git_repo(root)
            bench = root / "bench.jsonl"
            q = {
                "question_id": "q1",
                "repository": "sample_repo",
                "commit_hash": commit,
                "question_type": "local",
                "question": "What does authenticate return?",
                "reference_answer": "True",
                "gold_facts": ["Returns True"],
                "gold_spans": [{"file_path": "src/auth.py", "start_line": 1, "end_line": 2}],
                "symbols": ["authenticate"],
                "explanation": "Simple",
                "validation_evidence": "src/auth.py:1-2",
                "review_status": "verified",
            }
            bench.write_text(json.dumps(q) + "\n", encoding="utf-8")

            sr = (
                SearchResult(
                    rank=1,
                    chunk_id="c1",
                    score=0.9,
                    repository="sample_repo",
                    file_path="src/auth.py",
                    language="Python",
                    chunk_type="function",
                    symbol_name="authenticate",
                    parent_symbol=None,
                    start_line=1,
                    end_line=2,
                    content="def authenticate(token):\n    return True",
                ),
            )
            out_dir = root / "results"
            cfg = EvaluationConfig(
                benchmark_path=bench,
                output_dir=out_dir,
                repo_roots={"sample_repo": repo},
                resume=True,
            )

            runs_first, artifacts = run_evaluation(
                cfg,
                retriever_factory=lambda _name, _cfg: FakeRetriever(sr),
                generator_factory=ScriptedEvalGenerator,
                project_root=Path("."),
            )
            self.assertEqual(len(runs_first), 3)
            self.assertEqual([r.mode for r in runs_first], ["standard", "agent", "agent_verified"])
            self.assertTrue(all(r.citations_valid for r in runs_first))
            self.assertTrue(artifacts["summary_json"].is_file())
            self.assertTrue(artifacts["summary_csv"].is_file())
            self.assertTrue(artifacts["worksheet_csv"].is_file())

            # Resuming does not duplicate already-completed runs.
            runs_resumed, _ = run_evaluation(
                cfg,
                retriever_factory=lambda _name, _cfg: FakeRetriever(sr),
                generator_factory=ScriptedEvalGenerator,
                project_root=Path("."),
            )
            self.assertEqual(len(runs_resumed), 3)
            lines = (out_dir / "runs.jsonl").read_text(encoding="utf-8").splitlines()
            self.assertEqual(len(lines), 3)

            summary = json.loads(artifacts["summary_json"].read_text(encoding="utf-8"))
            exported = export_report_artifacts(out_dir, summary, runs_resumed)
            self.assertTrue(exported["report_md"].is_file())
            self.assertTrue(exported["gold_span_recall_svg"].is_file())

            # Budget stop condition halts before starting modes beyond max_total_llm_calls.
            budget_dir = root / "budget_results"
            budget_cfg = EvaluationConfig(
                benchmark_path=bench,
                output_dir=budget_dir,
                repo_roots={"sample_repo": repo},
                resume=False,
                max_total_llm_calls=1,
            )
            budget_runs, _ = run_evaluation(
                budget_cfg,
                retriever_factory=lambda _name, _cfg: FakeRetriever(sr),
                generator_factory=ScriptedEvalGenerator,
                project_root=Path("."),
            )
            # Only 'standard' (1 LLM call) executes before hitting max_total_llm_calls=1.
            self.assertEqual([r.mode for r in budget_runs], ["standard"])

    def test_budgeted_generator_enforces_per_request_call_and_token_limits(self) -> None:
        from reporag.eval.runner import BudgetExceededError, BudgetedGenerator

        inner = ScriptedEvalGenerator()
        gen_calls = BudgetedGenerator(inner, max_total_llm_calls=1, max_output_tokens=2000)
        gen_calls.generate("inst", "inp")
        with self.assertRaises(BudgetExceededError):
            gen_calls.generate("inst", "inp")

        gen_tokens = BudgetedGenerator(
            inner, max_total_tokens=2005, max_output_tokens=2000
        )
        # Estimate for ("inst", "inp") is 3 tokens + 2000 max_output = 2003 <= 2005 -> allowed.
        gen_tokens.generate("inst", "inp")
        # Next call has used=15 + est_in=3 + 2000 = 2018 > 2005 -> blocked before call.
        with self.assertRaises(BudgetExceededError):
            gen_tokens.generate("inst", "inp")

        # 4096 output-token reservation blocks when limit=4098.
        gen_4096 = BudgetedGenerator(
            inner, max_total_tokens=4098, max_output_tokens=4096
        )
        with self.assertRaises(BudgetExceededError):
            gen_4096.generate("inst", "inp")

    def test_intermediate_retrieval_metrics_preserved_on_verification_failure(self) -> None:
        q = BenchmarkQuestion(
            question_id="q1",
            repository="sample_repo",
            commit_hash="abc",
            question_type="local",
            question="Q?",
            reference_answer="A",
            gold_facts=("F1",),
            gold_spans=(GoldSpan("src/auth.py", 1, 5),),
            symbols=("authenticate",),
            explanation="",
            validation_evidence="",
            review_status="verified",
        )
        ev = (EvidenceRecord("S1", "src/auth.py", 1, 5, "authenticate"),)
        ver_fail_run = EvaluationRunRecord(
            question_id="q1",
            repository="sample_repo",
            commit_hash="abc",
            question_type="local",
            mode="agent_verified",
            status="verification_failed",
            error="Claim extraction failed",
            original_answer="Draft [S1].",
            final_answer="Draft [S1].",
            abstained=False,
            revised=False,
            cited_source_ids=("S1",),
            unknown_source_ids=(),
            citations_valid=True,
            retrieved_evidence=ev,
            llm_calls=5,
            tool_calls=2,
            usage={"total_tokens": 500},
            latency_seconds=5.0,
            provenance={"benchmark_hash": "h"},
        )
        summary = compute_aggregate_summary([ver_fail_run], [q])
        m = summary["per_mode"]["agent_verified"]
        self.assertEqual(m["verification_failed_runs"], 1)
        self.assertEqual(m["mean_gold_file_recall"], 0.0)
        self.assertEqual(m["intermediate_gold_file_recall"], 1.0)
        self.assertEqual(m["intermediate_gold_span_recall"], 1.0)
