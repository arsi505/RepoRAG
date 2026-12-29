"""Generate Markdown tables and SVG/PNG figures strictly from actual evaluation runs."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Sequence

from .models import EvaluationRunRecord, SUPPORTED_EVALUATION_MODES


def format_markdown_report(summary: dict[str, Any]) -> str:
    """Render an overall A/B/C and difficulty-stratified Markdown report."""

    lines = [
        "# RepoRAG-Agent Experimental Evaluation Report",
        "",
        f"- Benchmark questions: {summary.get('benchmark_questions', 0)}",
        f"- Recorded runs: {summary.get('total_recorded_runs', 0)}",
        "",
        "## Overall A/B/C Comparison",
        "",
        "| Mode | Runs | Completion | Abstention | Error | Citation Valid | Gold File Recall | Interm. File Recall | Gold Span Recall | Mean Latency (s) | Mean Tokens |",
        "| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
    ]
    per_mode = summary.get("per_mode", {})
    for mode in SUPPORTED_EVALUATION_MODES:
        m = per_mode.get(mode, {})
        lat = f"{m['mean_latency_seconds']:.2f}" if m.get("mean_latency_seconds") is not None else "n/a"
        tok = f"{m['mean_total_tokens']:.1f}" if m.get("mean_total_tokens") is not None else "n/a"
        lines.append(
            f"| `{mode}` | {m.get('total_runs', 0)} | "
            f"{m.get('completion_rate', 0):.3f} | {m.get('abstention_rate', 0):.3f} | "
            f"{m.get('error_rate', 0):.3f} | {m.get('citation_validity_rate', 0):.3f} | "
            f"{m.get('mean_gold_file_recall', 0):.3f} | {m.get('intermediate_gold_file_recall', m.get('mean_gold_file_recall', 0)):.3f} | "
            f"{m.get('mean_gold_span_recall', 0):.3f} | "
            f"{lat} | {tok} |"
        )

    lines.extend(["", "## Breakdown by Question Type", ""])
    by_type = summary.get("by_question_type", {})
    for qtype, mode_map in by_type.items():
        lines.append(f"### `{qtype}`")
        lines.append("")
        lines.append("| Mode | Runs | Gold File Recall | Gold Span Recall | Citation Valid | Mean Latency (s) |")
        lines.append("| --- | ---: | ---: | ---: | ---: | ---: |")
        for mode in SUPPORTED_EVALUATION_MODES:
            m = mode_map.get(mode, {})
            lat = f"{m['mean_latency_seconds']:.2f}" if m.get("mean_latency_seconds") is not None else "n/a"
            lines.append(
                f"| `{mode}` | {m.get('total_runs', 0)} | "
                f"{m.get('mean_gold_file_recall', 0):.3f} | {m.get('mean_gold_span_recall', 0):.3f} | "
                f"{m.get('citation_validity_rate', 0):.3f} | {lat} |"
            )
        lines.append("")

    return "\n".join(lines)


def _bar_chart_svg(
    title: str,
    labels: Sequence[str],
    values: Sequence[float],
    *,
    max_value: float = 1.0,
) -> str:
    width = 560
    height = 240
    bar_w = 90
    gap = 45
    x0 = 70
    y_base = 190
    chart_h = 130
    scale = max_value if max_value > 0 else 1.0

    bars = []
    colors = ["#3b82f6", "#06b6d4", "#10b981"]
    for idx, (label, val) in enumerate(zip(labels, values, strict=True)):
        x = x0 + idx * (bar_w + gap)
        h = max(2.0, (val / scale) * chart_h)
        y = y_base - h
        color = colors[idx % len(colors)]
        bars.append(
            f'<rect x="{x}" y="{y:.1f}" width="{bar_w}" height="{h:.1f}" rx="6" fill="{color}"/>'
            f'<text x="{x + bar_w / 2:.1f}" y="{y - 6:.1f}" text-anchor="middle" font-size="12" fill="#e2e8f0">{val:.3f}</text>'
            f'<text x="{x + bar_w / 2:.1f}" y="{y_base + 20}" text-anchor="middle" font-size="12" fill="#cbd5e1">{label}</text>'
        )

    return "\n".join(
        [
            f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" viewBox="0 0 {width} {height}">',
            f'<rect width="{width}" height="{height}" fill="#0f172a" rx="10"/>',
            f'<text x="{width / 2}" y="30" text-anchor="middle" font-size="15" font-weight="bold" fill="#f8fafc">{title}</text>',
            f'<line x1="50" y1="{y_base}" x2="{width - 30}" y2="{y_base}" stroke="#475569" stroke-width="1.5"/>',
            *bars,
            "</svg>",
        ]
    )


def export_report_artifacts(
    output_dir: Path,
    summary: dict[str, Any],
    runs: Sequence[EvaluationRunRecord] = (),
) -> dict[str, Path]:
    """Export Markdown report and SVG (plus PNG when matplotlib is available) figures."""

    output_dir.mkdir(parents=True, exist_ok=True)
    exported: dict[str, Path] = {}

    md_path = output_dir / "report.md"
    md_path.write_text(format_markdown_report(summary), encoding="utf-8")
    exported["report_md"] = md_path

    per_mode = summary.get("per_mode", {})
    labels = list(SUPPORTED_EVALUATION_MODES)
    span_vals = [float(per_mode.get(m, {}).get("mean_gold_span_recall", 0.0)) for m in labels]
    cite_vals = [float(per_mode.get(m, {}).get("citation_validity_rate", 0.0)) for m in labels]
    lat_vals = [float(per_mode.get(m, {}).get("mean_latency_seconds") or 0.0) for m in labels]

    charts = [
        ("gold_span_recall", "Gold Span Recall by Mode", span_vals, 1.0),
        ("citation_validity", "Citation Validity Rate by Mode", cite_vals, 1.0),
        ("mean_latency", "Mean End-to-End Latency (s) by Mode", lat_vals, max(lat_vals, default=1.0) or 1.0),
    ]
    for slug, title, vals, max_val in charts:
        svg_path = output_dir / f"{slug}.svg"
        svg_path.write_text(_bar_chart_svg(title, labels, vals, max_value=max_val), encoding="utf-8")
        exported[f"{slug}_svg"] = svg_path

        try:
            import matplotlib.pyplot as plt  # type: ignore[import-not-found]

            fig, ax = plt.subplots(figsize=(6, 3.6))
            ax.bar(labels, vals, color=["#3b82f6", "#06b6d4", "#10b981"])
            ax.set_title(title)
            ax.set_ylim(0, max_val * 1.15 if max_val > 0 else 1.0)
            png_path = output_dir / f"{slug}.png"
            fig.tight_layout()
            fig.savefig(png_path, dpi=150)
            plt.close(fig)
            exported[f"{slug}_png"] = png_path
        except ImportError:
            pass

    return exported
