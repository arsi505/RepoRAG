import { useState } from "react";
import ReactMarkdown from "react-markdown";

import type {
  AgentTraceSummary,
  ExecutionMode,
  QaResponse,
  VerificationSummary,
} from "../lib/api";

interface AnswerViewProps {
  result: QaResponse;
  onCitation: (sourceId: string) => void;
}

const modeLabel: Record<ExecutionMode, string> = {
  standard: "Standard QA",
  agent: "Agentic QA",
  agent_verified: "Agentic + Verification",
};

function titleCase(value: string): string {
  if (value === "bm25") return "BM25";
  if (value === "deepseek") return "DeepSeek";
  if (value === "openai") return "OpenAI";
  return value.charAt(0).toUpperCase() + value.slice(1);
}

function citationLinks(markdown: string): string {
  return markdown
    .split(/(```[\s\S]*?```|`[^`\n]+`)/g)
    .map((part) => (part.startsWith("`") ? part : part.replace(/\[(S\d+)\]/g, "[$1](#source-$1)")))
    .join("");
}

function ResultMetadata({ result }: { result: QaResponse }) {
  return (
    <div className="metadata-chips" aria-label="Answer metadata">
      {result.mode && <span className="metadata-chip">{modeLabel[result.mode]}</span>}
      {result.status && result.status !== "completed" && (
        <span className={`metadata-chip ${result.status === "failed" || result.status === "verification_failed" ? "metadata-error" : ""}`}>
          Status: {result.status.replace(/_/g, " ")}
        </span>
      )}
      <span className="metadata-chip">{titleCase(result.provider)} · {result.model}</span>
      <span className="metadata-chip">{titleCase(result.retrieval_method)}</span>
      <span className="metadata-chip">{titleCase(result.evidence_scope)} evidence</span>
      <span className="metadata-chip">{result.sources.length} {result.sources.length === 1 ? "source" : "sources"}</span>
      <span className={`metadata-chip ${result.citations_valid ? "metadata-success" : "metadata-error"}`}>
        {result.citations_valid && <span className="validation-check" aria-hidden="true">✓</span>}
        {result.citations_valid ? "Citations verified" : "Citation validation failed"}
      </span>
      {result.generation_latency_seconds != null && (
        <span className="metadata-chip">{result.generation_latency_seconds.toFixed(2)}s</span>
      )}
      {result.usage?.total_tokens != null && (
        <span className="metadata-chip">{result.usage.total_tokens.toLocaleString()} tokens</span>
      )}
    </div>
  );
}

export function AnswerView({ result, onCitation }: AnswerViewProps) {
  const [copied, setCopied] = useState(false);

  const copyAnswer = async () => {
    try {
      await navigator.clipboard.writeText(result.answer);
      setCopied(true);
      window.setTimeout(() => setCopied(false), 1600);
    } catch {
      setCopied(false);
    }
  };

  const exportAnswer = () => {
    const sources = result.sources.map((source) => {
      const symbol = sourceSymbol(source);
      return `- [${source.id}] \`${source.file_path}\`${symbol ? ` — \`${symbol}\`` : ""} (lines ${source.start_line}–${source.end_line})`;
    }).join("\n");
    const markdown = `# RepoRAG answer\n\n## Question\n\n${result.question}\n\n## Answer\n\n${result.answer}\n\n## Retrieved evidence\n\n${sources}\n`;
    const url = URL.createObjectURL(new Blob([markdown], { type: "text/markdown;charset=utf-8" }));
    const anchor = document.createElement("a");
    anchor.href = url;
    anchor.download = "reporag-answer.md";
    anchor.click();
    URL.revokeObjectURL(url);
  };

  return (
    <section aria-labelledby="answer-heading" className="answer-section">
      <div className="answer-heading-row">
        <div>
          <p className="eyebrow">Grounded response</p>
          <h2 id="answer-heading" className="mt-1.5 text-[21px] font-semibold tracking-[-0.015em] text-[var(--text-primary)]">Answer</h2>
        </div>
        <div className="answer-actions">
          <span className="copy-status" aria-live="polite">{copied ? "Copied" : ""}</span>
          <button type="button" className={`utility-button ${copied ? "utility-success" : ""}`} onClick={() => void copyAnswer()}>
            {copied ? "Copied" : "Copy answer"}
          </button>
          <button type="button" className="utility-button" onClick={exportAnswer}>Export .md</button>
        </div>
      </div>
      <div className="answer-surface">
        <div className="answer-surface-header" aria-hidden="true">
          <span className="answer-signal"><span /> Evidence-backed response</span>
          <span className="answer-rule" />
        </div>
        <div className="answer-markdown">
          <ReactMarkdown
            components={{
              a: ({ href, children }) => {
                const sourceId = /^#source-(S\d+)$/.exec(href ?? "")?.[1];
                if (sourceId) {
                  return (
                    <button
                      type="button"
                      onClick={() => onCitation(sourceId)}
                      aria-label={`Show source ${sourceId}`}
                      className="citation-marker"
                    >
                      {children}
                    </button>
                  );
                }
                return <a href={href} target="_blank" rel="noreferrer">{children}</a>;
              },
              pre: ({ children }) => <pre>{children}</pre>,
              code: ({ className, children }) => {
                const block = Boolean(className) || String(children).includes("\n");
                return block ? <code className={className}>{children}</code> : <code>{children}</code>;
              },
            }}
          >
            {citationLinks(result.answer)}
          </ReactMarkdown>
        </div>
        <ResultMetadata result={result} />
      </div>
      {result.verification && <VerificationSummaryPanel verification={result.verification} />}
      {result.agent_trace && <AgentTracePanel trace={result.agent_trace} />}
    </section>
  );
}

const claimStatusLabel: Record<"SUPPORTED" | "PARTIALLY_SUPPORTED" | "UNSUPPORTED", string> = {
  SUPPORTED: "Supported",
  PARTIALLY_SUPPORTED: "Partially supported",
  UNSUPPORTED: "Unsupported",
};

function VerificationSummaryPanel({ verification }: { verification: VerificationSummary }) {
  const isFailed = verification.verification_status === "failed";
  return (
    <section
      aria-label="Verification summary"
      className="mt-4 rounded-xl border border-white/10 bg-white/[0.03] p-4"
    >
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div>
          <p className="eyebrow">Claim-level evidence check (model-assisted)</p>
          <p className="mt-1 text-[13px] text-[var(--text-secondary)]">
            Status: <span className="font-medium text-[var(--text-primary)]">{verification.verification_status.replace(/_/g, " ")}</span>
            {verification.revised && " · Revised after verification"}
            {verification.abstained && " · Abstained due to insufficient verified evidence"}
          </p>
        </div>
        <div className="metadata-chips">
          <span className="metadata-chip metadata-success">{verification.supported_count} supported</span>
          <span className="metadata-chip">{verification.partially_supported_count} partially supported</span>
          <span className={`metadata-chip ${verification.unsupported_count > 0 || isFailed ? "metadata-error" : ""}`}>
            {verification.unsupported_count} unsupported
          </span>
        </div>
      </div>

      {verification.unverified_reason && (
        <p className="mt-2 text-[13px] text-[#fda4af]" role="status">
          {verification.unverified_reason}
        </p>
      )}

      {verification.claims.length > 0 && (
        <details className="mt-3">
          <summary className="cursor-pointer text-[13px] font-medium text-[var(--text-primary)]">
            Inspect {verification.claims.length} verified {verification.claims.length === 1 ? "claim" : "claims"}
          </summary>
          <ul className="mt-3 space-y-2.5">
            {verification.claims.map((claim) => (
              <li
                key={claim.claim_id}
                className="rounded-lg border border-white/10 bg-black/20 p-3 text-[13px]"
              >
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <span className="code-font font-semibold text-[var(--text-primary)]">
                    {claim.claim_id}
                  </span>
                  <span
                    className={`metadata-chip ${
                      claim.status === "SUPPORTED"
                        ? "metadata-success"
                        : claim.status === "UNSUPPORTED"
                          ? "metadata-error"
                          : ""
                    }`}
                  >
                    {claimStatusLabel[claim.status]}
                  </span>
                </div>
                <p className="mt-1.5 text-[var(--text-primary)]">{claim.claim_text}</p>
                <p className="mt-1 text-[12px] text-[var(--text-secondary)]">{claim.explanation}</p>
                {claim.evidence_spans.length > 0 && (
                  <p className="mt-1 code-font text-[11px] text-[var(--text-secondary)]">
                    Evidence: {claim.evidence_spans.join(" · ")}
                  </p>
                )}
                {claim.has_provenance_mismatch && (
                  <p className="mt-1 text-[12px] text-[#fda4af]">
                    Provenance mismatch detected against cited source metadata.
                  </p>
                )}
              </li>
            ))}
          </ul>
        </details>
      )}
    </section>
  );
}

function AgentTracePanel({ trace }: { trace: AgentTraceSummary }) {
  return (
    <details
      aria-label="Agent exploration trace"
      className="mt-4 rounded-xl border border-white/10 bg-white/[0.03] p-4"
    >
      <summary className="cursor-pointer text-[13px] font-medium text-[var(--text-primary)]">
        Exploration trace ({trace.tool_calls} {trace.tool_calls === 1 ? "tool call" : "tool calls"} · {trace.llm_calls} LLM calls · stop: {trace.stopping_reason.replace(/_/g, " ")})
      </summary>
      <ol className="mt-3 space-y-2">
        {trace.steps.map((step) => (
          <li
            key={step.step_number}
            className="rounded-lg border border-white/10 bg-black/20 p-3 text-[13px]"
          >
            <div className="flex flex-wrap items-center justify-between gap-2">
              <span className="code-font font-medium text-[var(--text-primary)]">
                Step {step.step_number}: {step.tool_name || step.action_type}
              </span>
              <span className="text-[12px] text-[var(--text-secondary)]">
                {step.latency_seconds.toFixed(2)}s
                {step.new_evidence_ids.length > 0 && ` · +${step.new_evidence_ids.join(", ")}`}
                {step.tool_success === false && " · tool error"}
              </span>
            </div>
            {Object.keys(step.arguments).length > 0 && (
              <p className="mt-1 code-font text-[11px] text-[var(--text-secondary)]">
                args: {JSON.stringify(step.arguments)}
              </p>
            )}
            <p className="mt-1 text-[12px] text-[var(--text-secondary)]">{step.observation_summary}</p>
          </li>
        ))}
      </ol>
    </details>
  );
}

function sourceSymbol(source: QaResponse["sources"][number]): string | null {
  return source.parent_symbol
    ? [source.parent_symbol, source.symbol].filter(Boolean).join(".")
    : source.symbol;
}
