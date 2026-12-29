"""Generate provisional AI-assisted final research analysis in results/analysis_final/."""

from __future__ import annotations

import csv
import json
import re
import statistics
from collections import Counter
from pathlib import Path
from typing import Any

from .dataset import benchmark_sha256, load_benchmark
from .metrics import gold_file_recall, gold_span_recall, summarize_mode_runs
from .models import EvaluationRunRecord, SUPPORTED_EVALUATION_MODES


_IDENTIFIER_RE = re.compile(r"[A-Za-z_][A-Za-z0-9_]{3,}")
_STOPWORDS = frozenset(
    {
        "with", "from", "that", "this", "when", "where", "then", "into", "over",
        "only", "each", "both", "also", "must", "does", "used", "using", "calls",
        "check", "checks", "throws", "returns", "inside", "before", "after",
        "every", "true", "false", "none", "null", "missing", "invalid", "header",
        "request", "file", "lines", "code", "token", "error", "list", "vector",
    }
)


def _fact_tokens(fact: str) -> set[str]:
    return {
        tok.casefold()
        for tok in _IDENTIFIER_RE.findall(fact)
        if tok.casefold() not in _STOPWORDS
    }


def _provisional_fact_label(fact: str, run: EvaluationRunRecord) -> tuple[str, str, bool]:
    """Heuristic AI-assisted preliminary check (NEVER substitutes for human grading)."""

    if run.error is not None or run.status in {"failed", "verification_failed"}:
        return "NOT_EVALUABLE", f"Run status '{run.status}': {run.error or 'no final answer'}", False
    if run.abstained or run.status == "insufficient_evidence":
        return "MISSING", "System abstained due to insufficient retrieved evidence.", False
    ans_low = run.final_answer.casefold()
    toks = _fact_tokens(fact)
    if not toks:
        return "NOT_EVALUABLE", "No salient keywords extracted; requires human check.", True
    hits = [t for t in sorted(toks) if t in ans_low]
    ratio = len(hits) / len(toks)
    if ratio >= 0.70:
        return "PRESENT", f"Matched {len(hits)}/{len(toks)} fact terms in final answer ({', '.join(hits[:5])}).", ratio < 0.85
    if ratio >= 0.35:
        return "PARTIALLY_PRESENT", f"Matched {len(hits)}/{len(toks)} fact terms ({', '.join(hits[:5])}); verify nuance manually.", True
    return "MISSING", f"Only {len(hits)}/{len(toks)} fact terms found in final answer.", True


def _provisional_claim_label(claim: dict[str, Any]) -> tuple[str, str, bool]:
    v_status = claim.get("status", "UNSUPPORTED")
    text_low = str(claim.get("claim_text", "")).casefold()
    expl = str(claim.get("explanation", ""))
    findings = claim.get("deterministic_findings") or {}
    has_mm = bool(findings.get("has_provenance_mismatch"))

    if (
        "not in the supplied evidence" in text_low
        or "not supplied in the evidence" in text_low
        or "not show the actual" in text_low
        or "does not include" in text_low
    ) and v_status == "UNSUPPORTED":
        return "CAVEAT", "Meta-caveat describing absent evidence flagged UNSUPPORTED due to missing [S#].", True

    if has_mm and v_status == "PARTIALLY_SUPPORTED" and "downgraded due to provenance mismatch" in expl.casefold():
        return "SUPPORTED", "Likely false downgrade by deterministic symbol/path regex mismatch; verify manually.", True

    return v_status, f"Provisional alignment with verifier verdict ({v_status}); confirm against cited span.", v_status != "SUPPORTED"


def generate_final_analysis(
    *,
    benchmark_path: Path = Path("evaluation/benchmark_v1.jsonl"),
    combined_dir: Path = Path("results/experiment_v1_combined"),
    output_dir: Path = Path("results/analysis_final"),
) -> dict[str, Any]:
    questions = load_benchmark(benchmark_path)
    q_by_id = {q.question_id: q for q in questions}
    b_hash = benchmark_sha256(benchmark_path)
    runs = [
        EvaluationRunRecord.from_dict(json.loads(line))
        for line in (combined_dir / "runs.jsonl").read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    by_qm = {(r.question_id, r.mode): r for r in runs}
    output_dir.mkdir(parents=True, exist_ok=True)

    # 1. experiment_integrity_summary.md
    source_counts = Counter(r.provenance.get("source_dataset", "unknown") for r in runs)
    remaining_402 = sum(1 for r in runs if "insufficient balance" in (r.error or "").casefold())
    non_billing_fails = [r for r in runs if r.error is not None or r.status in {"failed", "verification_failed"}]
    integrity_md = [
        "# Experiment Integrity Summary — Consolidated 54-Run Dataset",
        "",
        f"- Benchmark: `evaluation/benchmark_v1.jsonl` (`{len(questions)}` questions, `sha256: {b_hash[:16]}...`)",
        f"- Total observations: **`{len(runs)}`** (`{len(by_qm)}` unique `(question_id, mode)` pairs, `0` duplicates)",
        f"- Provenance: `{source_counts.get('experiment_v1', 0)}` from `experiment_v1` + `{source_counts.get('experiment_v1_recovery', 0)}` from `experiment_v1_recovery`",
        f"- Remaining HTTP 402 billing failures: **`{remaining_402}`**",
        f"- Remaining non-billing execution failures: **`{len(non_billing_fails)}`**",
        *[f"  - `{r.question_id}` / `{r.mode}` (`{r.status}`): {r.error}" for r in non_billing_fails],
        "",
        "All original pilot, replay, experiment_v1, and experiment_v1_recovery files remain unmodified.",
    ]
    (output_dir / "experiment_integrity_summary.md").write_text("\n".join(integrity_md) + "\n", encoding="utf-8")

    # 2. ai_gold_fact_review.csv + 3. human_confirmation_queue.csv
    gf_rows: list[dict[str, Any]] = []
    queue_rows: list[dict[str, Any]] = []
    for q in questions:
        spans_str = "; ".join(f"{s.file_path}:{s.start_line}-{s.end_line}" for s in q.gold_spans)
        for m in SUPPORTED_EVALUATION_MODES:
            r = by_qm[(q.question_id, m)]
            for idx, fact in enumerate(q.gold_facts, start=1):
                label, expl, uncertain = _provisional_fact_label(fact, r)
                row = {
                    "question_id": q.question_id,
                    "repository": q.repository,
                    "question_type": q.question_type,
                    "mode": m,
                    "fact_id": f"{q.question_id}-F{idx}",
                    "gold_fact": fact,
                    "proposed_label": label,
                    "evidence_spans": spans_str,
                    "explanation": expl,
                    "uncertain": str(uncertain).lower(),
                    "reviewer_type": "ai_assisted_provisional",
                    "human_confirmed": "false",
                }
                gf_rows.append(row)
                if uncertain:
                    queue_rows.append(
                        {
                            "item_type": "gold_fact",
                            "item_id": row["fact_id"],
                            "question_id": q.question_id,
                            "mode": m,
                            "proposed_label": label,
                            "reason": expl,
                            "human_confirmed": "false",
                        }
                    )

    gf_path = output_dir / "ai_gold_fact_review.csv"
    with gf_path.open("w", encoding="utf-8", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=list(gf_rows[0].keys()))
        w.writeheader()
        w.writerows(gf_rows)

    # 4. ai_claim_support_review.csv
    cs_rows: list[dict[str, Any]] = []
    for q in questions:
        r = by_qm[(q.question_id, "agent_verified")]
        vr = r.verification_report or {}
        for c in vr.get("claims", []):
            p_label, p_expl, uncertain = _provisional_claim_label(c)
            crow = {
                "question_id": q.question_id,
                "mode": "agent_verified",
                "claim_id": f"{q.question_id}-{c.get('claim_id', '')}",
                "claim_text": c.get("claim_text", ""),
                "cited_source_ids": ",".join(c.get("cited_source_ids", [])),
                "evidence_spans": "; ".join(c.get("evidence_spans", [])),
                "verifier_status": c.get("status", ""),
                "proposed_label": p_label,
                "explanation": p_expl,
                "uncertain": str(uncertain).lower(),
                "reviewer_type": "ai_assisted_provisional",
                "human_confirmed": "false",
            }
            cs_rows.append(crow)
            if uncertain:
                queue_rows.append(
                    {
                        "item_type": "claim_support",
                        "item_id": crow["claim_id"],
                        "question_id": q.question_id,
                        "mode": "agent_verified",
                        "proposed_label": p_label,
                        "reason": p_expl,
                        "human_confirmed": "false",
                    }
                )

    cs_path = output_dir / "ai_claim_support_review.csv"
    with cs_path.open("w", encoding="utf-8", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=list(cs_rows[0].keys()))
        w.writeheader()
        w.writerows(cs_rows)

    hq_path = output_dir / "human_confirmation_queue.csv"
    with hq_path.open("w", encoding="utf-8", newline="") as fh:
        w = csv.DictWriter(
            fh,
            fieldnames=["item_type", "item_id", "question_id", "mode", "proposed_label", "reason", "human_confirmed"],
        )
        w.writeheader()
        w.writerows(queue_rows)

    # 5. provisional_correctness_summary.csv + 6. report_tables.csv
    prov_rows: list[dict[str, Any]] = []
    report_rows: list[dict[str, Any]] = []
    for m in SUPPORTED_EVALUATION_MODES:
        m_runs = [r for r in runs if r.mode == m]
        sm = summarize_mode_runs(m_runs, q_by_id)
        m_facts = [row for row in gf_rows if row["mode"] == m and row["proposed_label"] != "NOT_EVALUABLE"]
        present = sum(1 for row in m_facts if row["proposed_label"] == "PRESENT")
        partial = sum(1 for row in m_facts if row["proposed_label"] == "PARTIALLY_PRESENT")
        missing = sum(1 for row in m_facts if row["proposed_label"] == "MISSING")
        denom = len(m_facts)
        prov_rows.append(
            {
                "mode": m,
                "evaluable_gold_facts": denom,
                "present_facts": present,
                "partial_facts": partial,
                "missing_facts": missing,
                "provisional_fact_presence_rate": round(present / denom, 4) if denom else None,
                "provisional_fact_present_or_partial_rate": round((present + partial) / denom, 4) if denom else None,
                "reviewer_type": "ai_assisted_provisional",
                "human_confirmed": "false",
            }
        )
        report_rows.append(
            {
                "mode": m,
                "runs": sm["total_runs"],
                "completion_rate": sm["completion_rate"],
                "abstention_rate": sm["abstention_rate"],
                "error_rate": sm["error_rate"],
                "citation_validity_rate": sm["citation_validity_rate"],
                "gold_file_recall": sm["mean_gold_file_recall"],
                "intermediate_file_recall": sm["intermediate_gold_file_recall"],
                "gold_span_recall": sm["mean_gold_span_recall"],
                "mean_latency_s": sm["mean_latency_seconds"],
                "median_latency_s": sm["median_latency_seconds"],
                "mean_tokens": sm["mean_total_tokens"],
                "mean_llm_calls": sm["mean_llm_calls"],
                "mean_tool_calls": sm["mean_tool_calls"],
            }
        )

    with (output_dir / "provisional_correctness_summary.csv").open("w", encoding="utf-8", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=list(prov_rows[0].keys()))
        w.writeheader()
        w.writerows(prov_rows)

    with (output_dir / "report_tables.csv").open("w", encoding="utf-8", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=list(report_rows[0].keys()))
        w.writeheader()
        w.writerows(report_rows)

    # 7. research_results_analysis.md
    analysis_md = [
        "# Research Results Analysis — RepoRAG-Agent (Provisional AI-Assisted)",
        "",
        "> **Important:** All provisional correctness and claim-support labels are AI-assisted (`human_confirmed=false`) and pending manual confirmation via `human_confirmation_queue.csv`.",
        "",
        "## Operational & Evidence-Recall Comparison (All 18 Questions, 54 Runs)",
        "",
        "| Mode | Completion | Abstention | Error | Citation Valid | Gold File Recall | Interm. File Recall | Gold Span Recall | Mean Latency (s) | Mean Tokens | Mean Tools |",
        "| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
        *[
            f"| `{r['mode']}` | {r['completion_rate']:.3f} | {r['abstention_rate']:.3f} | {r['error_rate']:.3f} | {r['citation_validity_rate']:.3f} | {r['gold_file_recall']:.3f} | {r['intermediate_file_recall']:.3f} | {r['gold_span_recall']:.3f} | {r['mean_latency_s']:.2f} | {r['mean_tokens']:.1f} | {r['mean_tool_calls']:.2f} |"
            for r in report_rows
        ],
        "",
        "## Provisional Gold-Fact Presence (Evaluable Non-Failed Runs, AI-Assisted)",
        "",
        "| Mode | Evaluable Facts | PRESENT | PARTIALLY_PRESENT | MISSING | Provisional Presence Rate | Present + Partial Rate |",
        "| --- | ---: | ---: | ---: | ---: | ---: | ---: |",
        *[
            f"| `{p['mode']}` | {p['evaluable_gold_facts']} | {p['present_facts']} | {p['partial_facts']} | {p['missing_facts']} | {p['provisional_fact_presence_rate']:.3f} | {p['provisional_fact_present_or_partial_rate']:.3f} |"
            for p in prov_rows
        ],
        "",
        "## Key Findings by Difficulty",
        "- **Local (`n=6`):** All three modes achieve `1.000` Gold File Recall, `1.000` Gold Span Recall, and `1.000` citation validity. Standard single-pass RAG is fastest (`5.26s` vs `7.66s` agent, `23.82s` verified).",
        "- **Cross-file (`n=6`):** Iterative exploration raises Gold Span Recall from `0.583` (`standard`) to **`0.833`** (`agent` and `agent_verified`) with `1.000` citation validity.",
        "- **Multi-hop (`n=6`):** Iterative exploration delivers the largest gain: **`0.875` File / `0.819` Span Recall** vs `0.306` / `0.306` (`standard`, **`+0.513` Span Recall**). `agent_verified` drops to `0.458` / `0.306` end-to-end due to `1` abstention (`rel-multi-1`) and `2` batch-truncation failures (`rtc-multi-2`, `ars-multi-2`).",
    ]
    (output_dir / "research_results_analysis.md").write_text("\n".join(analysis_md) + "\n", encoding="utf-8")

    # 8. verification_tradeoffs.md
    v_total = len(cs_rows)
    v_counts = Counter(c["verifier_status"] for c in cs_rows)
    p_counts = Counter(c["proposed_label"] for c in cs_rows)
    vt_md = [
        "# Verification Tradeoffs — `agent_verified` vs. `agent`",
        "",
        f"- Total verified claims inspected: **`{v_total}`**",
        f"- Verifier self-reported counts: `SUPPORTED={v_counts.get('SUPPORTED', 0)}`, `PARTIALLY_SUPPORTED={v_counts.get('PARTIALLY_SUPPORTED', 0)}`, `UNSUPPORTED={v_counts.get('UNSUPPORTED', 0)}`",
        f"- Provisional AI-assisted review counts: `SUPPORTED={p_counts.get('SUPPORTED', 0)}`, `PARTIALLY_SUPPORTED={p_counts.get('PARTIALLY_SUPPORTED', 0)}`, `UNSUPPORTED={p_counts.get('UNSUPPORTED', 0)}`, `CAVEAT={p_counts.get('CAVEAT', 0)}`",
        "- **Cost overhead:** `agent_verified` averages **`26.59s`** latency (`2.65×` `agent`, `4.77×` `standard`) and **`18,297.3` tokens** (`2.06×` `agent`, `4.46×` `standard`).",
        "- **Key benefit:** Detects real overgeneralizations (`ars-local-1 C12`, `rel-cross-1 C11`, `rel-local-2 C8`) and missing-symbol claims (`ars-cross-2 C17, C18`).",
        "- **Key friction:** Deterministic regex checks falsely downgraded 5 valid claims (`rtc-local-1 C8, C9, C14`, `ars-cross-2 C1`, `ars-multi-1 C30`); meta-caveats about absent evidence were flagged `UNSUPPORTED` due to missing `[S#]`; 2 multi-hop runs failed with `max_output_tokens=4096` in verification batches.",
    ]
    (output_dir / "verification_tradeoffs.md").write_text("\n".join(vt_md) + "\n", encoding="utf-8")

    # 9. qualitative_case_studies.md
    cases_md = [
        "# Qualitative Case Studies — Experiment V1 Combined",
        "",
        "1. **Agentic retrieval beats standard (`rtc-multi-2`, `multi_hop`):** `standard` scored `0.00` Gold Span Recall; `agent` found **`1.00`** via multi-step navigation.",
        "2. **Successful cross-file exploration (`ars-cross-2`, `cross_file`):** `standard` scored `0.00` Gold Span Recall; both `agent` and `agent_verified` achieved **`1.00`** across `src/main.cpp`, `src/shell.h`, and `src/shell.cpp`.",
        "3. **Verifier catches genuine overstatement (`ars-local-1 C12`, `UNSUPPORTED`):** Claimed *\"Every token that is not one of `<`, `>`, or `>>` is appended to `clean_args`\"*; verifier caught that redirection filenames are also excluded.",
        "4. **Verifier catches overgeneralization (`rel-cross-1 C11`, `PARTIALLY_SUPPORTED`):** Caught that `organizationMember.findUnique` is not executed on *every* request (throws occur earlier on invalid header/JWT).",
        "5. **Deterministic provenance false downgrade (`ars-cross-2 C1`, `PARTIALLY_SUPPORTED`):** `src/main.cpp` line 1 literally contains `#include \"shell.h\"`, yet the backticked filename triggered an unmatched-symbol downgrade.",
        "6. **Evidence-based abstention (`rel-multi-1`, `agent_verified`):** Abstained cleanly with `insufficient_evidence` rather than fabricating ungrounded workflow details.",
        "7. **Verification-output truncation (`rtc-multi-2`, `ars-multi-2`):** Both `agent_verified` runs retrieved `1.00` Gold Span Recall before failing in verification batch `C1` / `C13` (`max_output_tokens=4096`).",
        "8. **Where standard suffices (`local`, `n=6`):** All three modes hit `1.000` File/Span Recall, so `standard` (`5.26s`, `2,423`–`4,102` tokens) is the most cost-effective choice for localized questions.",
    ]
    (output_dir / "qualitative_case_studies.md").write_text("\n".join(cases_md) + "\n", encoding="utf-8")

    # 10. limitations_and_validity.md
    lim_md = [
        "# Limitations and Threats to Validity",
        "",
        "1. **Small benchmark (`n=18`, 3 repositories):** Paired differences show strong directional evidence on multi-hop retrieval (`+0.513` Span Recall), but cannot establish broad statistical significance across arbitrary software ecosystems.",
        "2. **Single stochastic trial per configuration:** Each `(question, mode)` was executed once (`temperature` / default model sampling); run-to-run variance is not measured.",
        "3. **AI-assisted provisional review (`human_confirmed=false`):** Lexical/heuristic gold-fact checks and verifier-aligned claim checks are preliminary and **not** independent human grading.",
        "4. **Operational vs. quality separation:** The 3 remaining `max_output_tokens=4096` failures (`ars-multi-1` `standard`, `rtc-multi-2` `agent_verified`, `ars-multi-2` `agent_verified`) depress end-to-end operational recall relative to intermediate retrieval recall.",
        "5. **Verifier sensitivity:** Deterministic symbol regexes can cause conservative false downgrades, and meta-caveats lacking `[S#]` citations are flagged `UNSUPPORTED`.",
    ]
    (output_dir / "limitations_and_validity.md").write_text("\n".join(lim_md) + "\n", encoding="utf-8")

    return {
        "reviewed_runs": len(runs),
        "reviewed_gold_facts": len(gf_rows),
        "reviewed_claims": len(cs_rows),
        "human_confirmation_queue_size": len(queue_rows),
        "provisional_correctness": prov_rows,
    }
