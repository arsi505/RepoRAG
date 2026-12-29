"""Metrics, paired comparisons, and statistical summaries for RepoRAG-Agent."""

from __future__ import annotations

import statistics
from collections import Counter
from typing import Any, Sequence

from .models import (
    BenchmarkQuestion,
    EvaluationMode,
    EvaluationRunRecord,
    EvidenceRecord,
    GoldSpan,
    HumanLabelRecord,
    SUPPORTED_EVALUATION_MODES,
    SUPPORTED_QUESTION_TYPES,
)


def gold_file_recall(
    evidence: Sequence[EvidenceRecord], gold_spans: Sequence[GoldSpan]
) -> float:
    gold_files = {span.file_path for span in gold_spans}
    if not gold_files:
        return 0.0
    retrieved_files = {item.file_path for item in evidence}
    return len(gold_files & retrieved_files) / len(gold_files)


def gold_span_recall(
    evidence: Sequence[EvidenceRecord], gold_spans: Sequence[GoldSpan]
) -> float:
    if not gold_spans:
        return 0.0
    hits = 0
    for span in gold_spans:
        if any(
            ev.file_path == span.file_path
            and max(ev.start_line, span.start_line) <= min(ev.end_line, span.end_line)
            for ev in evidence
        ):
            hits += 1
    return hits / len(gold_spans)


def _mean(values: Sequence[float]) -> float | None:
    return statistics.fmean(values) if values else None


def _median(values: Sequence[float]) -> float | None:
    return statistics.median(values) if values else None


def _is_failed_run(run: EvaluationRunRecord) -> bool:
    return run.error is not None or run.status in {"failed", "verification_failed"}


def summarize_mode_runs(
    runs: Sequence[EvaluationRunRecord],
    questions_by_id: dict[str, BenchmarkQuestion],
) -> dict[str, Any]:
    total = len(runs)
    if total == 0:
        return {
            "total_runs": 0,
            "completed_runs": 0,
            "budget_exhausted_runs": 0,
            "abstained_runs": 0,
            "failed_runs": 0,
            "verification_failed_runs": 0,
            "provider_failed_runs": 0,
            "completion_rate": 0.0,
            "abstention_rate": 0.0,
            "error_rate": 0.0,
            "citation_validity_rate": 0.0,
            "mean_gold_file_recall": 0.0,
            "mean_gold_span_recall": 0.0,
            "intermediate_gold_file_recall": 0.0,
            "intermediate_gold_span_recall": 0.0,
            "mean_latency_seconds": None,
            "median_latency_seconds": None,
            "mean_llm_calls": 0.0,
            "mean_tool_calls": 0.0,
            "measured_token_runs": 0,
            "mean_total_tokens": None,
            "median_total_tokens": None,
            "revised_rate": 0.0,
            "verifier_self_reported_support_rate": None,
        }

    failed = sum(1 for r in runs if _is_failed_run(r))
    verification_failed = sum(1 for r in runs if r.status == "verification_failed")
    provider_failed = sum(1 for r in runs if _is_failed_run(r) and r.status != "verification_failed")
    budget_exhausted = sum(1 for r in runs if r.status == "budget_exhausted")
    abstained = sum(1 for r in runs if r.abstained and not _is_failed_run(r))
    completed = sum(1 for r in runs if not _is_failed_run(r) and not r.abstained)
    cited_ok = sum(1 for r in runs if r.citations_valid and not _is_failed_run(r))

    file_recalls: list[float] = []
    span_recalls: list[float] = []
    intermediate_file_recalls: list[float] = []
    intermediate_span_recalls: list[float] = []
    for run in runs:
        q = questions_by_id.get(run.question_id)
        if q is None:
            file_recalls.append(0.0)
            span_recalls.append(0.0)
            intermediate_file_recalls.append(0.0)
            intermediate_span_recalls.append(0.0)
        else:
            raw_file = gold_file_recall(run.retrieved_evidence, q.gold_spans)
            raw_span = gold_span_recall(run.retrieved_evidence, q.gold_spans)
            intermediate_file_recalls.append(raw_file)
            intermediate_span_recalls.append(raw_span)
            if _is_failed_run(run):
                file_recalls.append(0.0)
                span_recalls.append(0.0)
            else:
                file_recalls.append(raw_file)
                span_recalls.append(raw_span)

    latencies = [r.latency_seconds for r in runs]
    llm_calls = [float(r.llm_calls) for r in runs]
    tool_calls = [float(r.tool_calls) for r in runs]

    token_values: list[float] = []
    for run in runs:
        if isinstance(run.usage, dict):
            tot = run.usage.get("total_tokens")
            if isinstance(tot, int) and not isinstance(tot, bool):
                token_values.append(float(tot))

    verifier_claims_total = 0
    verifier_supported_total = 0
    for run in runs:
        if isinstance(run.verification_report, dict):
            verifier_claims_total += int(run.verification_report.get("total_claims", 0))
            verifier_supported_total += int(run.verification_report.get("supported_count", 0))

    return {
        "total_runs": total,
        "completed_runs": completed,
        "budget_exhausted_runs": budget_exhausted,
        "abstained_runs": abstained,
        "failed_runs": failed,
        "verification_failed_runs": verification_failed,
        "provider_failed_runs": provider_failed,
        "completion_rate": round(completed / total, 4),
        "abstention_rate": round(abstained / total, 4),
        "error_rate": round(failed / total, 4),
        "citation_validity_rate": round(cited_ok / total, 4),
        "mean_gold_file_recall": round(statistics.fmean(file_recalls), 4),
        "mean_gold_span_recall": round(statistics.fmean(span_recalls), 4),
        "intermediate_gold_file_recall": round(statistics.fmean(intermediate_file_recalls), 4),
        "intermediate_gold_span_recall": round(statistics.fmean(intermediate_span_recalls), 4),
        "mean_latency_seconds": round(statistics.fmean(latencies), 4),
        "median_latency_seconds": round(statistics.median(latencies), 4),
        "mean_llm_calls": round(statistics.fmean(llm_calls), 4),
        "mean_tool_calls": round(statistics.fmean(tool_calls), 4),
        "measured_token_runs": len(token_values),
        "mean_total_tokens": round(statistics.fmean(token_values), 2) if token_values else None,
        "median_total_tokens": round(statistics.median(token_values), 2) if token_values else None,
        "revised_rate": round(sum(1 for r in runs if r.revised) / total, 4),
        "verifier_self_reported_support_rate": (
            round(verifier_supported_total / verifier_claims_total, 4)
            if verifier_claims_total > 0
            else None
        ),
    }


def compute_human_label_metrics(
    runs: Sequence[EvaluationRunRecord],
    human_labels: Sequence[HumanLabelRecord],
) -> dict[str, dict[str, Any]]:
    """Compute independent gold-fact correctness and claim-support metrics per mode."""

    labels_by_key = {(lbl.question_id, lbl.mode): lbl for lbl in human_labels}
    by_mode: dict[str, list[HumanLabelRecord]] = {m: [] for m in SUPPORTED_EVALUATION_MODES}
    runs_by_key = {(r.question_id, r.mode): r for r in runs}

    for lbl in human_labels:
        if lbl.mode in by_mode:
            by_mode[lbl.mode].append(lbl)

    output: dict[str, dict[str, Any]] = {}
    for mode, items in by_mode.items():
        if not items:
            continue
        total_facts = sum(len(lbl.gold_fact_hits) for lbl in items)
        hit_facts = sum(sum(1 for h in lbl.gold_fact_hits if h) for lbl in items)

        total_claims = sum(len(lbl.claim_labels) for lbl in items)
        supported_claims = sum(
            sum(1 for c in lbl.claim_labels if c == "SUPPORTED") for lbl in items
        )
        unsupported_claims = sum(
            sum(1 for c in lbl.claim_labels if c == "UNSUPPORTED") for lbl in items
        )

        # False acceptance / rejection where verifier report is also present.
        false_accept = 0
        accept_denom = 0
        false_reject = 0
        reject_denom = 0
        failures: Counter[str] = Counter()

        for lbl in items:
            if lbl.failure_category:
                failures[lbl.failure_category] += 1
            run = runs_by_key.get((lbl.question_id, mode))
            if run and isinstance(run.verification_report, dict):
                v_claims = run.verification_report.get("claims", [])
                for idx, v_claim in enumerate(v_claims):
                    if idx >= len(lbl.claim_labels):
                        break
                    v_status = v_claim.get("status")
                    h_status = lbl.claim_labels[idx]
                    if v_status == "SUPPORTED":
                        accept_denom += 1
                        if h_status != "SUPPORTED":
                            false_accept += 1
                    elif v_status == "UNSUPPORTED":
                        reject_denom += 1
                        if h_status == "SUPPORTED":
                            false_reject += 1

        output[mode] = {
            "labeled_questions": len(items),
            "gold_fact_recall": round(hit_facts / total_facts, 4) if total_facts else None,
            "independent_claim_support_rate": (
                round(supported_claims / total_claims, 4) if total_claims else None
            ),
            "unsupported_claim_rate": (
                round(unsupported_claims / total_claims, 4) if total_claims else None
            ),
            "verifier_false_acceptance_rate": (
                round(false_accept / accept_denom, 4) if accept_denom else None
            ),
            "verifier_false_rejection_rate": (
                round(false_reject / reject_denom, 4) if reject_denom else None
            ),
            "failure_categories": dict(sorted(failures.items())),
        }

    return output


def compute_aggregate_summary(
    runs: Sequence[EvaluationRunRecord],
    questions: Sequence[BenchmarkQuestion],
    human_labels: Sequence[HumanLabelRecord] | None = None,
) -> dict[str, Any]:
    questions_by_id = {q.question_id: q for q in questions}
    runs_by_mode: dict[str, list[EvaluationRunRecord]] = {
        mode: [] for mode in SUPPORTED_EVALUATION_MODES
    }
    for run in runs:
        if run.mode in runs_by_mode:
            runs_by_mode[run.mode].append(run)

    per_mode = {
        mode: summarize_mode_runs(mode_runs, questions_by_id)
        for mode, mode_runs in runs_by_mode.items()
    }

    by_question_type: dict[str, dict[str, Any]] = {}
    for qtype in sorted(SUPPORTED_QUESTION_TYPES):
        by_question_type[qtype] = {
            mode: summarize_mode_runs(
                [r for r in runs_by_mode[mode] if r.question_type == qtype],
                questions_by_id,
            )
            for mode in SUPPORTED_EVALUATION_MODES
        }

    # Paired deltas across common question_ids.
    paired_deltas: dict[str, Any] = {}
    for left, right in (("standard", "agent"), ("agent", "agent_verified"), ("standard", "agent_verified")):
        left_map = {r.question_id: r for r in runs_by_mode[left]}
        right_map = {r.question_id: r for r in runs_by_mode[right]}
        common = sorted(set(left_map) & set(right_map))
        if not common:
            continue
        span_deltas: list[float] = []
        latency_deltas: list[float] = []
        for qid in common:
            q = questions_by_id.get(qid)
            if q is not None:
                l_span = 0.0 if _is_failed_run(left_map[qid]) else gold_span_recall(left_map[qid].retrieved_evidence, q.gold_spans)
                r_span = 0.0 if _is_failed_run(right_map[qid]) else gold_span_recall(right_map[qid].retrieved_evidence, q.gold_spans)
                span_deltas.append(r_span - l_span)
            latency_deltas.append(right_map[qid].latency_seconds - left_map[qid].latency_seconds)
        paired_deltas[f"{left}_to_{right}"] = {
            "paired_questions": len(common),
            "mean_gold_span_recall_delta": round(statistics.fmean(span_deltas), 4) if span_deltas else None,
            "mean_latency_delta_seconds": round(statistics.fmean(latency_deltas), 4) if latency_deltas else None,
        }

    summary: dict[str, Any] = {
        "benchmark_questions": len(questions),
        "total_recorded_runs": len(runs),
        "per_mode": per_mode,
        "by_question_type": by_question_type,
        "paired_comparisons": paired_deltas,
    }
    if human_labels:
        summary["human_evaluation"] = compute_human_label_metrics(runs, human_labels)
    return summary
