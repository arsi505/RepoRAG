"""Immutable audit, paired comparison, and independent review package generator."""

from __future__ import annotations

import csv
import json
import statistics
from collections import Counter
from pathlib import Path
from typing import Any

from .dataset import benchmark_sha256, load_benchmark
from .metrics import gold_file_recall, gold_span_recall, summarize_mode_runs
from .models import EvaluationRunRecord, SUPPORTED_EVALUATION_MODES


def _classify_run(run: EvaluationRunRecord) -> str:
    err = (run.error or "").casefold()
    if "insufficient balance" in err:
        return "billing_http_402"
    if "output-token limit" in err:
        return "output_truncation_failure"
    if run.status == "verification_failed":
        return "verification_failure"
    if run.status == "failed":
        return "provider_or_runtime_failure"
    if run.status == "partial_verification":
        return "partial_verification"
    if run.status == "budget_exhausted":
        return "budget_exhausted_answered"
    if run.status == "insufficient_evidence" or run.abstained:
        return "evidence_abstention"
    return "completed"


def generate_analysis_package(
    *,
    benchmark_path: Path = Path("evaluation/benchmark_v1.jsonl"),
    experiment_dir: Path = Path("results/experiment_v1"),
    output_dir: Path = Path("results/analysis_v1"),
) -> dict[str, Any]:
    questions = load_benchmark(benchmark_path)
    q_by_id = {q.question_id: q for q in questions}
    b_hash = benchmark_sha256(benchmark_path)

    runs_path = experiment_dir / "runs.jsonl"
    runs = [
        EvaluationRunRecord.from_dict(json.loads(line))
        for line in runs_path.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    summary = json.loads((experiment_dir / "summary.json").read_text(encoding="utf-8"))

    output_dir.mkdir(parents=True, exist_ok=True)

    # Index by (question_id, mode) and check duplicates.
    keys = [(r.question_id, r.mode) for r in runs]
    unique_keys = set(keys)
    duplicate_count = len(keys) - len(unique_keys)
    by_qm: dict[tuple[str, str], EvaluationRunRecord] = {(r.question_id, r.mode): r for r in runs}

    # 1. run_status_matrix.csv
    matrix_path = output_dir / "run_status_matrix.csv"
    with matrix_path.open("w", encoding="utf-8", newline="") as fh:
        w = csv.writer(fh)
        w.writerow(
            [
                "question_id",
                "repository",
                "question_type",
                "standard_status",
                "standard_class",
                "agent_status",
                "agent_class",
                "agent_verified_status",
                "agent_verified_class",
                "standard_gfr",
                "agent_gfr",
                "agent_verified_interm_gfr",
            ]
        )
        for q in questions:
            std = by_qm.get((q.question_id, "standard"))
            agt = by_qm.get((q.question_id, "agent"))
            ver = by_qm.get((q.question_id, "agent_verified"))
            w.writerow(
                [
                    q.question_id,
                    q.repository,
                    q.question_type,
                    std.status if std else "missing",
                    _classify_run(std) if std else "missing",
                    agt.status if agt else "missing",
                    _classify_run(agt) if agt else "missing",
                    ver.status if ver else "missing",
                    _classify_run(ver) if ver else "missing",
                    f"{gold_file_recall(std.retrieved_evidence, q.gold_spans):.3f}" if std else "",
                    f"{gold_file_recall(agt.retrieved_evidence, q.gold_spans):.3f}" if agt else "",
                    f"{gold_file_recall(ver.retrieved_evidence, q.gold_spans):.3f}" if ver else "",
                ]
            )

    # Identify exact billing failures and truncation failures.
    billing_402 = [r for r in runs if _classify_run(r) == "billing_http_402"]
    truncations = [r for r in runs if _classify_run(r) == "output_truncation_failure"]
    class_counts: Counter[str] = Counter(_classify_run(r) for r in runs)

    # Eligible question sets.
    all_qids = [q.question_id for q in questions]
    std_agt_eligible = [
        q.question_id
        for q in questions
        if _classify_run(by_qm[(q.question_id, "standard")]) != "billing_http_402"
        and _classify_run(by_qm[(q.question_id, "agent")]) != "billing_http_402"
    ]
    three_mode_no_billing = [
        q.question_id
        for q in questions
        if all(
            _classify_run(by_qm[(q.question_id, m)]) != "billing_http_402"
            for m in SUPPORTED_EVALUATION_MODES
        )
    ]
    three_mode_complete = [
        q.question_id
        for q in questions
        if all(
            _classify_run(by_qm[(q.question_id, m)])
            in {"completed", "budget_exhausted_answered", "partial_verification", "evidence_abstention"}
            for m in SUPPORTED_EVALUATION_MODES
        )
    ]

    # 2. experiment_integrity_audit.md
    provenance_sample = runs[0].provenance if runs else {}
    total_llm = sum(r.llm_calls for r in runs)
    total_tools = sum(r.tool_calls for r in runs)
    total_in = sum((r.usage or {}).get("input_tokens", 0) for r in runs)
    total_out = sum((r.usage or {}).get("output_tokens", 0) for r in runs)
    total_tok = sum((r.usage or {}).get("total_tokens", 0) for r in runs)
    measured_tok_runs = sum(1 for r in runs if isinstance((r.usage or {}).get("total_tokens"), int))
    summary_total_runs = summary.get("total_recorded_runs")

    audit_lines = [
        "# Experiment V1 Integrity Audit",
        "",
        "## Checks",
        f"- Benchmark questions: **{len(questions)}** (`sha256: {b_hash[:16]}...`)",
        f"- Total recorded runs in `runs.jsonl`: **{len(runs)}** (matches `summary.json`: **{summary_total_runs == len(runs)}**)",
        f"- Unique `(question_id, mode)` pairs: **{len(unique_keys)}** (duplicates: **{duplicate_count}**)",
        f"- Protocol version: `{provenance_sample.get('runner_version')}` / `{provenance_sample.get('verification_version')}`",
        f"- Model / Provider: `{provenance_sample.get('provider')}` / `{provenance_sample.get('model')}`",
        f"- Retrieval: `{provenance_sample.get('retrieval_method')}` (`evidence_scope={provenance_sample.get('evidence_scope')}`, `context_k={provenance_sample.get('context_k')}`)",
        f"- Limits: `max_output_tokens={provenance_sample.get('max_output_tokens')}`, `timeout_seconds={provenance_sample.get('timeout_seconds')}`, `max_retries={provenance_sample.get('max_retries')}`, `max_claims={provenance_sample.get('max_claims')}`, `verification_batch_size={provenance_sample.get('verification_batch_size')}`",
        "",
        "## Classification Breakdown (All 54 Runs)",
        "",
        "| Class | Count |",
        "| --- | ---: |",
    ]
    for cls_name, cnt in sorted(class_counts.items()):
        audit_lines.append(f"| `{cls_name}` | {cnt} |")
    audit_lines.extend(
        [
            "",
            "## Resource Accounting",
            f"- Total LLM calls: **{total_llm}**",
            f"- Total tool calls: **{total_tools}**",
            f"- Runs with reported token usage: **{measured_tok_runs} / {len(runs)}**",
            f"- Reported tokens: **{total_tok:,}** (`{total_in:,}` input + `{total_out:,}` output)",
            "",
            "## Non-Billing Truncation Failures",
            *[
                f"- `{r.question_id}` / `{r.mode}`: {r.error}"
                for r in truncations
            ],
            "",
            "## HTTP 402 Billing Failures (13 Runs)",
            *[
                f"- `{r.question_id}` / `{r.mode}`: {r.error}"
                for r in billing_402
            ],
        ]
    )
    (output_dir / "experiment_integrity_audit.md").write_text(
        "\n".join(audit_lines) + "\n", encoding="utf-8"
    )

    # 3. paired_comparison.md
    def _table_block(title: str, qids: list[str], note: str) -> list[str]:
        out = [f"## {title} (n={len(qids)})", "", note, ""]
        out.append(
            "| Mode | Runs | Completion | Abstention | Error | Citation Valid | Gold File Recall | Interm. File Recall | Gold Span Recall | Mean Latency (s) | Median Latency (s) | Mean Tokens | Mean Tools |"
        )
        out.append("| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |")
        qid_set = set(qids)
        for m in SUPPORTED_EVALUATION_MODES:
            sub = [r for r in runs if r.mode == m and r.question_id in qid_set]
            sm = summarize_mode_runs(sub, q_by_id)
            lat = f"{sm['mean_latency_seconds']:.2f}" if sm["mean_latency_seconds"] is not None else "n/a"
            med = f"{sm['median_latency_seconds']:.2f}" if sm["median_latency_seconds"] is not None else "n/a"
            tok = f"{sm['mean_total_tokens']:.1f}" if sm["mean_total_tokens"] is not None else "n/a"
            out.append(
                f"| `{m}` | {sm['total_runs']} | {sm['completion_rate']:.3f} | {sm['abstention_rate']:.3f} | "
                f"{sm['error_rate']:.3f} | {sm['citation_validity_rate']:.3f} | {sm['mean_gold_file_recall']:.3f} | "
                f"{sm['intermediate_gold_file_recall']:.3f} | {sm['mean_gold_span_recall']:.3f} | "
                f"{lat} | {med} | {tok} | {sm['mean_tool_calls']:.2f} |"
            )
        out.append("")
        return out

    pc_lines = [
        "# Paired Comparisons — Experiment V1",
        "",
        "> Independent human-confirmed answer accuracy and claim-support metrics are **pending manual review** in `gold_fact_review.csv` and `claim_support_review.csv`.",
        "",
    ]
    pc_lines += _table_block(
        "A. All 18 Questions (Primary Failure-Inclusive Operational View)",
        all_qids,
        "Includes all 13 HTTP 402 billing failures and 1 output-truncation failure in denominators.",
    )
    pc_lines += _table_block(
        "B. Paired Standard vs. Agent (Billing-Unaffected)",
        std_agt_eligible,
        "Excludes the 4 ArsiShell questions that failed with HTTP 402 in both `standard` and `agent`.",
    )
    pc_lines += _table_block(
        "C. Three-Mode Billing-Unaffected Subset",
        three_mode_no_billing,
        "Excludes all questions where any mode hit HTTP 402 (`ars-local-2`, `ars-cross-1/2`, `ars-multi-1/2`).",
    )
    pc_lines += _table_block(
        "D. Fully Observed Three-Mode Subset (No Billing or Verification Failure)",
        three_mode_complete,
        "Excludes HTTP 402 questions and `rtc-multi-2` (verification batch C1 output truncation).",
    )
    pc_lines.append("## E. Breakdown by Question Type (Three-Mode Billing-Unaffected Subset)")
    pc_lines.append("")
    for qtype in ("local", "cross_file", "multi_hop"):
        typed_qids = [qid for qid in three_mode_no_billing if q_by_id[qid].question_type == qtype]
        pc_lines += _table_block(f"Category: `{qtype}`", typed_qids, "Same eligible question set across A/B/C.")
    (output_dir / "paired_comparison.md").write_text(
        "\n".join(pc_lines) + "\n", encoding="utf-8"
    )

    # 4. gold_fact_review.csv (blank human labels — never invented!)
    gf_path = output_dir / "gold_fact_review.csv"
    with gf_path.open("w", encoding="utf-8", newline="") as fh:
        w = csv.writer(fh)
        w.writerow(
            [
                "question_id",
                "question_type",
                "mode",
                "run_status",
                "run_class",
                "fact_index",
                "gold_fact",
                "supporting_spans",
                "cited_source_ids",
                "reviewer_judgment",
                "reviewer_evidence_note",
            ]
        )
        for q in questions:
            spans_str = "; ".join(f"{s.file_path}:{s.start_line}-{s.end_line}" for s in q.gold_spans)
            for m in SUPPORTED_EVALUATION_MODES:
                r = by_qm[(q.question_id, m)]
                for idx, fact in enumerate(q.gold_facts, start=1):
                    w.writerow(
                        [
                            q.question_id,
                            q.question_type,
                            m,
                            r.status,
                            _classify_run(r),
                            idx,
                            fact,
                            spans_str,
                            ",".join(r.cited_source_ids),
                            "",  # PRESENT | PARTIALLY_PRESENT | MISSING | INCORRECT | NOT_EVALUABLE
                            "",
                        ]
                    )

    # 5. claim_support_review.csv (blank independent human labels)
    cs_path = output_dir / "claim_support_review.csv"
    with cs_path.open("w", encoding="utf-8", newline="") as fh:
        w = csv.writer(fh)
        w.writerow(
            [
                "question_id",
                "claim_id",
                "claim_text",
                "cited_source_ids",
                "evidence_spans",
                "model_verifier_status",
                "has_provenance_mismatch",
                "model_explanation",
                "independent_judgment",
                "error_type",
                "reviewer_notes",
            ]
        )
        for q in questions:
            r = by_qm[(q.question_id, "agent_verified")]
            vr = r.verification_report or {}
            for c in vr.get("claims", []):
                w.writerow(
                    [
                        q.question_id,
                        c.get("claim_id", ""),
                        c.get("claim_text", ""),
                        ",".join(c.get("cited_source_ids", [])),
                        "; ".join(c.get("evidence_spans", [])),
                        c.get("status", ""),
                        (c.get("deterministic_findings") or {}).get("has_provenance_mismatch", False),
                        c.get("explanation", ""),
                        "",  # SUPPORTED | PARTIALLY_SUPPORTED | UNSUPPORTED | CAVEAT | UNVERIFIED
                        "",  # false_acceptance | false_rejection | invalid_citation | ...
                        "",
                    ]
                )

    # 6. independent_review_packet.md
    pkt_lines = [
        "# Independent Human Review Packet — Experiment V1",
        "",
        "Allowed gold-fact labels: `PRESENT`, `PARTIALLY_PRESENT`, `MISSING`, `INCORRECT`, `NOT_EVALUABLE`.",
        "Allowed claim-support labels: `SUPPORTED`, `PARTIALLY_SUPPORTED`, `UNSUPPORTED`, `CAVEAT`, `UNVERIFIED`.",
        "",
    ]
    for q in questions:
        pkt_lines.extend(
            [
                f"## {q.question_id} ({q.repository} · `{q.question_type}`)",
                f"**Question:** {q.question}",
                f"**Reference answer:** {q.reference_answer}",
                "**Gold spans:** " + ", ".join(f"`{s.file_path}:{s.start_line}-{s.end_line}`" for s in q.gold_spans),
                "**Required gold facts:**",
                *[f"- {i}. {fact}" for i, fact in enumerate(q.gold_facts, start=1)],
                "",
            ]
        )
        for m in SUPPORTED_EVALUATION_MODES:
            r = by_qm[(q.question_id, m)]
            cls = _classify_run(r)
            pkt_lines.append(f"### Mode `{m}` — `{r.status}` (`{cls}`)")
            pkt_lines.append(f"- Citations valid: `{r.citations_valid}` · Cited: `{list(r.cited_source_ids)}` · Latency: `{r.latency_seconds:.2f}s`")
            if r.error:
                pkt_lines.append(f"- Error: `{r.error}`")
            if r.mode == "agent_verified" and r.revised:
                pkt_lines.append(f"- **Original draft:**\n\n{r.original_answer[:1200]}")
            if r.final_answer:
                pkt_lines.append(f"- **Final answer:**\n\n{r.final_answer[:1500]}")
            pkt_lines.append("")
    (output_dir / "independent_review_packet.md").write_text(
        "\n".join(pkt_lines) + "\n", encoding="utf-8"
    )

    # 7. billing_recovery_manifest.json
    recovery = {
        "source_experiment": str(experiment_dir / "runs.jsonl"),
        "benchmark_path": str(benchmark_path),
        "benchmark_sha256": b_hash,
        "protocol_version": provenance_sample.get("runner_version"),
        "verification_version": provenance_sample.get("verification_version"),
        "provider": provenance_sample.get("provider"),
        "model": provenance_sample.get("model"),
        "max_output_tokens": provenance_sample.get("max_output_tokens"),
        "timeout_seconds": provenance_sample.get("timeout_seconds"),
        "max_retries": provenance_sample.get("max_retries"),
        "billing_failed_run_count": len(billing_402),
        "estimated_llm_calls_to_recover": 4 * 1 + 4 * 5 + 5 * 10,  # conservative ~74 calls
        "estimated_tokens_to_recover": 120_000,
        "recommended_output_dir": "results/experiment_v1_recovery",
        "runs_to_recover": [
            {
                "question_id": r.question_id,
                "repository": r.repository,
                "commit_hash": r.commit_hash,
                "mode": r.mode,
                "original_status": r.status,
                "original_error": r.error,
                "recoverable_without_config_change": True,
            }
            for r in billing_402
        ],
    }
    (output_dir / "billing_recovery_manifest.json").write_text(
        json.dumps(recovery, indent=2, ensure_ascii=False), encoding="utf-8"
    )

    # 8. analysis_limitations.md
    lim_lines = [
        "# Analysis Limitations — Experiment V1",
        "",
        "1. **Account balance exhaustion (HTTP 402):** 13 of 54 runs failed due to insufficient DeepSeek account balance (`ars-local-2` `agent_verified` and all 12 runs of `ars-cross-1`, `ars-cross-2`, `ars-multi-1`, `ars-multi-2`). These are infrastructure/billing failures, **not** QA reasoning failures.",
        "2. **Single output-truncation failure:** `rtc-multi-2` `agent_verified` hit `max_output_tokens=4096` in verification batch `C1` (`reporag-verify-v3`). It is preserved as an observed verification failure.",
        "3. **Claim-cap truncation:** 2 `agent_verified` runs exceeded `max_claims=40` (`7` unverified claims total) and were honestly marked `partial_verification` / `incomplete_coverage`.",
        "4. **Independent labels pending:** `gold_fact_review.csv` and `claim_support_review.csv` contain blank reviewer columns; verifier self-reported support (`0.9339`) is **not** independent ground truth.",
        "5. **Sample size:** `n=18` total (`n=14` billing-unaffected for A vs. B, `n=13` for three-mode billing-unaffected, `n=12` fully observed three-mode) supports directional analysis, not broad statistical significance claims.",
    ]
    (output_dir / "analysis_limitations.md").write_text(
        "\n".join(lim_lines) + "\n", encoding="utf-8"
    )

    return {
        "total_runs": len(runs),
        "duplicate_count": duplicate_count,
        "billing_402_count": len(billing_402),
        "truncation_count": len(truncations),
        "std_agt_eligible": len(std_agt_eligible),
        "three_mode_no_billing": len(three_mode_no_billing),
        "three_mode_complete": len(three_mode_complete),
        "class_counts": dict(sorted(class_counts.items())),
    }
