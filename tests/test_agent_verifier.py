from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from reporag.agent import (
    AgentConfig,
    AgentQAResult,
    AgentTrace,
    AtomicClaim,
    EvidenceStore,
    RepositoryExplorer,
    VERIFIED_ABSTENTION_ANSWER,
    VerificationConfig,
    VerificationError,
    check_claim_provenance,
    run_verified_agent_qa,
    verify_agent_result,
)
from reporag.generation.fake import FakeGenerator
from reporag.generation.protocol import GenerationError, GenerationResult
from reporag.qa.models import Evidence
from reporag.qa.service import answer_question
from reporag.retrieval.models import SearchResult


class ScriptedGenerator:
    def __init__(
        self,
        responses: list[str | Exception],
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
        item = self._responses[idx]
        if isinstance(item, Exception):
            raise item
        usage = (
            self._usages[idx]
            if self._usages is not None and idx < len(self._usages)
            else {"input_tokens": 12, "output_tokens": 6, "total_tokens": 18}
        )
        return GenerationResult(
            text=item,
            provider="fake",
            model="scripted-fake-v1",
            response_id=f"resp-{idx + 1}",
            usage=usage,
            latency_seconds=0.01,
        )


class FakeRetriever:
    def __init__(self, results=()) -> None:
        self.results = tuple(results)

    def retrieve(self, question: str, method: str, top_k: int):
        return self.results[:top_k]

    def fingerprint(self, method: str) -> str:
        return f"{method}-fp"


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
            start_line=3,
            end_line=6,
            content="def authenticate(token: str) -> bool:\n    return verify_session(token)\n",
        ),
        Evidence(
            source_id="S2",
            chunk_id="c2",
            retrieval_rank=2,
            repository="sample_repo",
            file_path="src/session.py",
            language="Python",
            chunk_type="function",
            symbol_name="verify_session",
            parent_symbol=None,
            start_line=1,
            end_line=4,
            content="def verify_session(token: str) -> bool:\n    return token.startswith('valid_')\n",
        ),
    )


def _agent_result(
    answer_text: str,
    *,
    evidence: tuple[Evidence, ...] | None = None,
    cited: tuple[str, ...] = ("S1",),
    unknown: tuple[str, ...] = (),
) -> AgentQAResult:
    ev = _sample_evidence() if evidence is None else evidence
    trace = AgentTrace(
        question_id="q-test",
        question="How does auth work?",
        repository="sample_repo",
        commit_hash="abc123",
        config=AgentConfig().to_dict(),
        steps=(),
        stopping_reason="final_answer",
        status="completed",
        llm_calls=2,
        tool_calls=1,
        total_usage={"input_tokens": 20, "output_tokens": 10, "total_tokens": 30},
        total_latency_seconds=0.05,
    )
    return AgentQAResult(
        question_id="q-test",
        question="How does auth work?",
        answer_text=answer_text,
        status="completed",
        stopping_reason="final_answer",
        evidence=ev,
        cited_source_ids=cited,
        unknown_source_ids=unknown,
        citations_valid=bool(cited) and not unknown,
        context_text="context",
        trace=trace,
        provider="fake",
        model="scripted-fake-v1",
        usage=trace.total_usage,
        total_latency_seconds=0.05,
    )


class AgentVerifierTests(unittest.TestCase):
    def test_supported_multifile_claims_preserved_without_revision(self) -> None:
        draft = "`authenticate` in src/auth.py delegates to `verify_session` [S1], which checks `'valid_'` in src/session.py [S2]."
        gen = ScriptedGenerator(
            [
                json.dumps(
                    {
                        "claims": [
                            {
                                "text": "`authenticate` in src/auth.py delegates to `verify_session` [S1].",
                                "cited_source_ids": ["S1"],
                            },
                            {
                                "text": "`verify_session` in src/session.py checks the `'valid_'` prefix [S2].",
                                "cited_source_ids": ["S2"],
                            },
                        ]
                    }
                ),
                json.dumps(
                    {
                        "verdicts": [
                            {
                                "claim_id": "C1",
                                "status": "SUPPORTED",
                                "explanation": "S1 directly shows authenticate calling verify_session.",
                            },
                            {
                                "claim_id": "C2",
                                "status": "SUPPORTED",
                                "explanation": "S2 directly shows token.startswith('valid_').",
                            },
                        ]
                    }
                ),
            ]
        )
        res = verify_agent_result(_agent_result(draft, cited=("S1", "S2")), gen)
        self.assertEqual(res.status, "completed")
        self.assertFalse(res.revised)
        self.assertFalse(res.abstained)
        self.assertEqual(res.final_answer_text, draft)
        self.assertEqual(res.verification_report.supported_count, 2)
        self.assertEqual(res.verification_report.unsupported_count, 0)
        self.assertTrue(res.citations_valid)

    def test_unsupported_claim_removed_and_partial_qualified(self) -> None:
        draft = "Auth calls `verify_session` [S1]. It also writes audit logs to Redis [S1]."
        gen = ScriptedGenerator(
            [
                json.dumps(
                    {
                        "claims": [
                            {
                                "text": "Auth calls `verify_session` [S1].",
                                "cited_source_ids": ["S1"],
                            },
                            {
                                "text": "It also writes audit logs to Redis [S1].",
                                "cited_source_ids": ["S1"],
                            },
                        ]
                    }
                ),
                json.dumps(
                    {
                        "verdicts": [
                            {
                                "claim_id": "C1",
                                "status": "PARTIALLY_SUPPORTED",
                                "explanation": "S1 shows authenticate calling verify_session.",
                            },
                            {
                                "claim_id": "C2",
                                "status": "UNSUPPORTED",
                                "explanation": "S1 contains no Redis or audit logging.",
                            },
                        ]
                    }
                ),
                "In src/auth.py, `authenticate` calls `verify_session` [S1].",
            ]
        )
        res = verify_agent_result(_agent_result(draft), gen)
        self.assertTrue(res.revised)
        self.assertFalse(res.abstained)
        self.assertNotIn("Redis", res.final_answer_text)
        self.assertTrue(res.citations_valid)
        self.assertEqual(res.verification_report.partially_supported_count, 1)
        self.assertEqual(res.verification_report.unsupported_count, 1)

    def test_all_unsupported_or_missing_or_unknown_citations_abstain(self) -> None:
        draft = "Auth uses OAuth2. Auth checks S99 [S99]."
        gen = ScriptedGenerator(
            [
                json.dumps(
                    {
                        "claims": [
                            {"text": "Auth uses OAuth2.", "cited_source_ids": []},
                            {"text": "Auth checks S99 [S99].", "cited_source_ids": ["S99"]},
                        ]
                    }
                )
            ]
        )
        res = verify_agent_result(_agent_result(draft, cited=("S99",), unknown=("S99",)), gen)
        self.assertTrue(res.abstained)
        self.assertTrue(res.revised)
        self.assertEqual(res.final_answer_text, VERIFIED_ABSTENTION_ANSWER)
        self.assertEqual(res.verification_report.unsupported_count, 2)
        self.assertEqual(res.verification_report.llm_calls, 1)  # skipped LLM judge for invalid cites

    def test_deterministic_provenance_downgrades_fabricated_file_symbol_and_line(self) -> None:
        ev_map = {e.source_id: e for e in _sample_evidence()}
        bad_claim = AtomicClaim(
            claim_id="C1",
            text="`fake_symbol` in src/fake.py lines 90-100 handles auth [S1].",
            cited_source_ids=("S1",),
        )
        findings = check_claim_provenance(bad_claim, ev_map)
        self.assertTrue(findings.has_provenance_mismatch)
        self.assertEqual(findings.unmatched_files, ("src/fake.py",))
        self.assertEqual(findings.unmatched_symbols, ("fake_symbol",))
        self.assertEqual(findings.mismatched_line_ranges, ((90, 100),))

        # Even if LLM says SUPPORTED, deterministic mismatch downgrades to PARTIALLY_SUPPORTED.
        gen = ScriptedGenerator(
            [
                json.dumps(
                    {
                        "claims": [
                            {
                                "text": bad_claim.text,
                                "cited_source_ids": ["S1"],
                            }
                        ]
                    }
                ),
                json.dumps(
                    {
                        "verdicts": [
                            {
                                "claim_id": "C1",
                                "status": "SUPPORTED",
                                "explanation": "Model thought it was supported.",
                            }
                        ]
                    }
                ),
                "Revised cautious answer [S1].",
            ]
        )
        res = verify_agent_result(_agent_result(bad_claim.text), gen)
        self.assertEqual(res.verification_report.claims[0].status, "PARTIALLY_SUPPORTED")
        self.assertEqual(res.verification_report.supported_count, 0)
        self.assertIn("Downgraded due to provenance mismatch", res.verification_report.claims[0].explanation)

    def test_partial_claim_is_never_returned_verbatim_unqualified(self) -> None:
        draft = "Auth calls `verify_session` for all users [S1]."
        gen = ScriptedGenerator(
            [
                json.dumps(
                    {
                        "claims": [
                            {"text": draft, "cited_source_ids": ["S1"]},
                        ]
                    }
                ),
                json.dumps(
                    {
                        "verdicts": [
                            {
                                "claim_id": "C1",
                                "status": "PARTIALLY_SUPPORTED",
                                "explanation": "S1 does not confirm 'all users'.",
                            }
                        ]
                    }
                ),
                # Revision LLM tries to echo the unqualified partial claim verbatim.
                draft,
            ]
        )
        res = verify_agent_result(_agent_result(draft), gen)
        self.assertTrue(res.revised)
        self.assertNotEqual(res.final_answer_text, draft)
        self.assertIn("partially supported", res.final_answer_text.casefold())

    def test_conflicting_or_irrelevant_evidence_marked_unsupported(self) -> None:
        draft = "`verify_session` rejects all tokens [S2]."
        gen = ScriptedGenerator(
            [
                json.dumps(
                    {
                        "claims": [
                            {
                                "text": draft,
                                "cited_source_ids": ["S2"],
                            }
                        ]
                    }
                ),
                json.dumps(
                    {
                        "verdicts": [
                            {
                                "claim_id": "C1",
                                "status": "UNSUPPORTED",
                                "explanation": "S2 conflicts with claim: it accepts tokens starting with 'valid_'.",
                            }
                        ]
                    }
                ),
            ]
        )
        res = verify_agent_result(_agent_result(draft, cited=("S2",)), gen)
        self.assertTrue(res.abstained)
        self.assertEqual(res.verification_report.unsupported_count, 1)

    def test_malformed_outputs_provider_failure_and_budgets(self) -> None:
        # Malformed extraction JSON recovers on 1 retry.
        gen_retry = ScriptedGenerator(
            [
                "not json",
                json.dumps({"claims": [{"text": "`authenticate` calls `verify_session` [S1].", "cited_source_ids": ["S1"]}]}),
                json.dumps({"verdicts": [{"claim_id": "C1", "status": "SUPPORTED", "explanation": "Shown in S1."}]}),
            ]
        )
        ok = verify_agent_result(_agent_result("`authenticate` calls `verify_session` [S1]."), gen_retry)
        self.assertEqual(ok.status, "completed")

        # Repeated malformed verifier JSON raises VerificationError.
        gen_bad_verify = ScriptedGenerator(
            [
                json.dumps({"claims": [{"text": "Auth [S1].", "cited_source_ids": ["S1"]}]}),
                "bad json 1",
                "bad json 2",
            ]
        )
        with self.assertRaises(VerificationError):
            verify_agent_result(_agent_result("Auth [S1]."), gen_bad_verify)

        # Provider failure raises VerificationError.
        gen_err = ScriptedGenerator([GenerationError("timeout")])
        with self.assertRaises(VerificationError):
            verify_agent_result(_agent_result("Auth [S1]."), gen_err)

        # Claim budget cap enforced.
        many_claims = [{"text": f"Claim {i} [S1].", "cited_source_ids": ["S1"]} for i in range(5)]
        gen_cap = ScriptedGenerator(
            [
                json.dumps({"claims": many_claims}),
                json.dumps(
                    {
                        "verdicts": [
                            {"claim_id": "C1", "status": "SUPPORTED", "explanation": "ok"},
                            {"claim_id": "C2", "status": "SUPPORTED", "explanation": "ok"},
                        ]
                    }
                ),
            ]
        )
        capped = verify_agent_result(
            _agent_result("Many claims [S1]."),
            gen_cap,
            config=VerificationConfig(max_claims=2),
        )
        self.assertEqual(capped.verification_report.total_claims, 2)
        self.assertTrue(capped.verification_report.claims_truncated)
        self.assertEqual(capped.verification_report.unverified_claim_count, 3)
        self.assertEqual(capped.verification_report.verification_status, "incomplete_coverage")
        self.assertEqual(capped.status, "partial_verification")

    def test_stage_specific_reasoning_effort_only_for_claim_extraction(self) -> None:
        recorded_efforts: list[str | None] = []

        class ReasoningAwareGenerator:
            def __init__(self, effort: str | None = None) -> None:
                self.effort = effort

            def with_reasoning_effort(self, effort: str | None):
                return ReasoningAwareGenerator(effort=effort)

            def generate(self, instructions: str, user_input: str) -> GenerationResult:
                recorded_efforts.append(self.effort)
                if "Extract atomic factual" in instructions:
                    text = json.dumps(
                        {
                            "claims": [
                                {
                                    "text": "`authenticate` calls `verify_session` [S1].",
                                    "cited_source_ids": ["S1"],
                                }
                            ]
                        }
                    )
                else:
                    text = json.dumps(
                        {
                            "verdicts": [
                                {
                                    "claim_id": "C1",
                                    "status": "SUPPORTED",
                                    "explanation": "S1 directly shows this.",
                                }
                            ]
                        }
                    )
                return GenerationResult(
                    text=text,
                    provider="deepseek",
                    model="deepseek-flash",
                    usage={"input_tokens": 10, "output_tokens": 5, "total_tokens": 15},
                    latency_seconds=0.01,
                )

        parent = ReasoningAwareGenerator(effort=None)
        res = verify_agent_result(
            _agent_result("`authenticate` calls `verify_session` [S1]."),
            parent,
        )
        self.assertEqual(res.status, "completed")
        self.assertEqual(recorded_efforts, ["none", None])
        self.assertIsNone(parent.effort)

    def test_batched_verification_for_12_34_40_and_over_40_claims(self) -> None:
        import re

        for total, expected_batches, expected_verified, expected_unverified in (
            (12, 1, 12, 0),
            (34, 3, 34, 0),
            (40, 4, 40, 0),
            (42, 4, 40, 2),
        ):
            with self.subTest(total=total):
                batch_sizes: list[int] = []

                class BatchGenerator:
                    def generate(self, instructions: str, user_input: str) -> GenerationResult:
                        if "Extract atomic factual" in instructions:
                            text = json.dumps(
                                {
                                    "claims": [
                                        {
                                            "text": f"Fact {i} [S1].",
                                            "cited_source_ids": ["S1"],
                                        }
                                        for i in range(1, total + 1)
                                    ]
                                }
                            )
                        else:
                            ids = re.findall(r"- (C[1-9][0-9]*):", user_input)
                            batch_sizes.append(len(ids))
                            text = json.dumps(
                                {
                                    "verdicts": [
                                        {
                                            "claim_id": cid,
                                            "status": "SUPPORTED",
                                            "explanation": "Supported in S1.",
                                        }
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

                res = verify_agent_result(_agent_result("Multi-claim draft [S1]."), BatchGenerator())
                self.assertEqual(len(batch_sizes), expected_batches)
                self.assertEqual(res.verification_report.total_claims, expected_verified)
                self.assertEqual(res.verification_report.supported_count, expected_verified)
                self.assertEqual(res.verification_report.unverified_claim_count, expected_unverified)
                self.assertEqual(
                    [c.claim_id for c in res.verification_report.claims],
                    [f"C{i}" for i in range(1, expected_verified + 1)],
                )
                if expected_unverified > 0:
                    self.assertTrue(res.verification_report.claims_truncated)
                    self.assertEqual(res.status, "partial_verification")
                else:
                    self.assertFalse(res.verification_report.claims_truncated)
                    self.assertEqual(res.status, "completed")

    def test_batch_provider_failure_raises_verification_error(self) -> None:
        import re

        class FailSecondBatchGenerator:
            def __init__(self) -> None:
                self.verify_calls = 0

            def generate(self, instructions: str, user_input: str) -> GenerationResult:
                if "Extract atomic factual" in instructions:
                    text = json.dumps(
                        {
                            "claims": [
                                {"text": f"Fact {i} [S1].", "cited_source_ids": ["S1"]}
                                for i in range(1, 26)
                            ]
                        }
                    )
                else:
                    self.verify_calls += 1
                    if self.verify_calls == 2:
                        raise GenerationError("batch timeout")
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
                    usage={"total_tokens": 10},
                    latency_seconds=0.01,
                )

        with self.assertRaisesRegex(VerificationError, "batch timeout"):
            verify_agent_result(_agent_result("Draft [S1]."), FailSecondBatchGenerator())

    def test_ars_multi_1_gold_facts_preserved_past_claim_12(self) -> None:
        import re

        facts = [
            f"Setup detail {i} [S1]." for i in range(1, 13)
        ] + [
            "Calls check_background_jobs() before prompt [S1].",
            "Calls tokenize(), add_to_history(), and parse_background() [S1].",
            "Calls parse_pipeline() to build PipelineStage vector [S1].",
            "Calls execute_pipeline() with stages and flags [S1].",
        ]

        class ArsFactGenerator:
            def generate(self, instructions: str, user_input: str) -> GenerationResult:
                if "Extract atomic factual" in instructions:
                    text = json.dumps(
                        {"claims": [{"text": f, "cited_source_ids": ["S1"]} for f in facts]}
                    )
                else:
                    ids = re.findall(r"- (C[1-9][0-9]*):", user_input)
                    text = json.dumps(
                        {
                            "verdicts": [
                                {"claim_id": cid, "status": "SUPPORTED", "explanation": "In S1."}
                                for cid in ids
                            ]
                        }
                    )
                return GenerationResult(
                    text=text,
                    provider="fake",
                    model="deepseek-flash",
                    usage={"total_tokens": 15},
                    latency_seconds=0.01,
                )

        draft = " ".join(facts)
        res = verify_agent_result(_agent_result(draft), ArsFactGenerator())
        self.assertEqual(res.status, "completed")
        self.assertFalse(res.revised)
        self.assertEqual(res.verification_report.total_claims, 16)
        self.assertEqual(res.verification_report.supported_count, 16)
        for token in (
            "check_background_jobs()",
            "tokenize()",
            "add_to_history()",
            "parse_background()",
            "parse_pipeline()",
            "execute_pipeline()",
        ):
            self.assertIn(token, res.final_answer_text)

    def test_deterministic_serialization_disabled_mode_and_standard_qa(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp) / "sample_repo"
            (repo / "src").mkdir(parents=True)
            (repo / "src" / "auth.py").write_text(
                "def authenticate(token: str) -> bool:\n    return True\n",
                encoding="utf-8",
            )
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
                    content="def authenticate(token: str) -> bool:\n    return True",
                ),
            )
            retriever = FakeRetriever(sr)

            # Verification disabled preserves Phase 02 behavior.
            explorer_disabled = RepositoryExplorer(repo, retriever, evidence_store=EvidenceStore())
            gen_disabled = ScriptedGenerator(
                [
                    json.dumps({"action": "tool_call", "tool": "search_chunks", "arguments": {"query": "auth"}}),
                    json.dumps({"action": "final_answer"}),
                    "Auth returns True [S1].",
                ]
            )
            disabled_res = run_verified_agent_qa(
                "What does auth return?",
                explorer_disabled,
                gen_disabled,
                verification_enabled=False,
            )
            self.assertEqual(disabled_res.verification_report.verification_status, "skipped_disabled")
            self.assertFalse(disabled_res.revised)
            self.assertEqual(disabled_res.final_answer_text, "Auth returns True [S1].")

            # Verification enabled with provider failure returns explicit verification_failed status.
            explorer_fail = RepositoryExplorer(repo, retriever, evidence_store=EvidenceStore())
            gen_fail = ScriptedGenerator(
                [
                    json.dumps({"action": "tool_call", "tool": "search_chunks", "arguments": {"query": "auth"}}),
                    json.dumps({"action": "final_answer"}),
                    "Auth returns True [S1].",
                    GenerationError("provider down"),
                ]
            )
            failed_res = run_verified_agent_qa("What does auth return?", explorer_fail, gen_fail)
            self.assertEqual(failed_res.status, "verification_failed")
            self.assertEqual(failed_res.verification_report.verification_status, "failed")
            serialized = json.loads(failed_res.verification_report.to_json())
            self.assertEqual(serialized["verification_status"], "failed")

            # Existing standard QA remains unaffected.
            std = answer_question("What does auth return?", retriever, FakeGenerator("Standard [S1]."))
            self.assertTrue(std.citations_valid)
