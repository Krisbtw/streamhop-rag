import { AlertTriangle, ChevronDown, ChevronRight, Loader2 } from "lucide-react";
import { Fragment, type ReactNode, useRef, useState } from "react";
import type {
  Citation,
  ErrorPayload,
  LLMFailoverPayload,
} from "../types/trace";

interface AnswerPaneProps {
  answer: string;
  citations: Citation[];
  failovers: LLMFailoverPayload[];
  error: ErrorPayload | null;
  isStreaming: boolean;
  cancelled: boolean;
  requestId: string | null;
  activeCitationIndex: number | null;
  onSelectCitation: (index: number | null) => void;
}

// Recursive inline formatter preserving commit a71a036 so backticks inside **bold** never leak.
function renderInlineFormatting(
  line: string,
  citations: Citation[],
  activeCitationIndex: number | null,
  onCiteClick: (index: number) => void,
  keyPrefix = ""
): ReactNode[] {
  const tokenRegex = /(`[^`]+`|\*\*(?:(?!\*\*).)+\*\*|\[\d+\])/g;
  const parts = line.split(tokenRegex);

  return parts.map((part, idx) => {
    const key = `${keyPrefix}${idx}`;
    const citeMatch = part.match(/^\[(\d+)\]$/);
    if (citeMatch) {
      const citeNum = Number(citeMatch[1]);
      const exists = citations.some((c) => c.index === citeNum);
      const isActive = activeCitationIndex === citeNum;
      return (
        <button
          key={key}
          type="button"
          onClick={() => onCiteClick(citeNum)}
          disabled={!exists}
          className={`mx-0.5 inline-flex items-center rounded px-1 py-0 align-baseline font-mono text-[11px] font-medium leading-4 tabular-nums transition-colors ${
            isActive
              ? "bg-blue-600 text-white dark:bg-blue-500"
              : exists
                ? "bg-blue-50 text-blue-700 hover:bg-blue-100 dark:bg-blue-500/15 dark:text-blue-300 dark:hover:bg-blue-500/25"
                : "bg-rose-50 text-rose-700 dark:bg-rose-500/15 dark:text-rose-300"
          }`}
          title={exists ? `Jump to source [${citeNum}]` : `Unresolved citation [${citeNum}]`}
        >
          [{citeNum}]
        </button>
      );
    }

    if (part.startsWith("`") && part.endsWith("`") && part.length >= 2) {
      return (
        <code
          key={key}
          className="rounded bg-bg-muted px-1 py-0.5 font-mono text-[12.5px] text-fg border border-line/80"
        >
          {part.slice(1, -1)}
        </code>
      );
    }

    if (part.startsWith("**") && part.endsWith("**") && part.length > 4) {
      return (
        <strong key={key} className="font-semibold text-fg">
          {renderInlineFormatting(
            part.slice(2, -2),
            citations,
            activeCitationIndex,
            onCiteClick,
            `${key}-`
          )}
        </strong>
      );
    }

    return <Fragment key={key}>{part}</Fragment>;
  });
}

export function AnswerPane({
  answer,
  citations,
  failovers,
  error,
  isStreaming,
  cancelled,
  requestId,
  activeCitationIndex,
  onSelectCitation,
}: AnswerPaneProps) {
  const rowRefs = useRef<Record<number, HTMLDivElement | null>>({});
  const [expandedSources, setExpandedSources] = useState<Record<number, boolean>>({});

  const handleCiteClick = (index: number) => {
    onSelectCitation(index);
    const el = rowRefs.current[index];
    if (el) {
      el.scrollIntoView({ behavior: "smooth", block: "nearest" });
    }
  };

  const toggleSourceExpand = (index: number) => {
    setExpandedSources((prev) => ({ ...prev, [index]: !prev[index] }));
  };

  const lines = answer ? answer.split(/\r?\n/) : [];

  return (
    <div className="flex flex-col gap-4">
      {/* Subtle 1-line Failover Notice */}
      {failovers.length > 0 && (
        <div
          className="flex items-center gap-2 rounded-lg border border-amber-300/80 bg-amber-50 px-3.5 py-2 text-[12px] text-amber-900 shadow-[0_1px_2px_rgba(0,0,0,0.03)] dark:border-amber-500/30 dark:bg-amber-500/10 dark:text-amber-200"
          title={failovers[0].reason}
        >
          <AlertTriangle className="h-3.5 w-3.5 shrink-0 text-amber-600 dark:text-amber-400" />
          <span className="truncate font-mono text-[11px]">
            Failover ({failovers.length}x): {failovers[0].from_model} -&gt; {failovers[0].to_model}
            {failovers[0].simulated ? " · simulated" : ""}
          </span>
        </div>
      )}

      {/* Error Notice */}
      {error && (
        <div className="rounded-lg border border-rose-300/80 bg-rose-50 px-3.5 py-2.5 text-xs text-rose-900 shadow-[0_1px_2px_rgba(0,0,0,0.03)] dark:border-rose-500/35 dark:bg-rose-500/10 dark:text-rose-200">
          <span className="font-mono font-semibold">{error.code}:</span>{" "}
          {error.message}
        </div>
      )}

      {/* Boxed Grounded Answer Panel */}
      <section className="panel overflow-hidden">
        <div className="panel-header">
          <div className="flex items-center gap-2">
            <h2 className="text-[11px] font-semibold uppercase tracking-wider text-fg-secondary">
              Grounded Answer
            </h2>
            {isStreaming && (
              <Loader2 className="h-3 w-3 animate-spin text-blue-600 dark:text-blue-400" />
            )}
            {cancelled && (
              <span className="rounded border border-amber-300 bg-amber-50 px-1.5 py-0 font-mono text-[10px] text-amber-800 dark:border-amber-500/35 dark:bg-amber-500/10 dark:text-amber-300">
                cancelled
              </span>
            )}
          </div>
          {requestId && (
            <span className="font-mono text-[10.5px] tabular-nums text-fg-muted">
              {requestId}
            </span>
          )}
        </div>

        <div className="px-5 py-4">
          {!answer && !isStreaming && !error && (
            <div className="py-10">
              <p className="text-sm font-medium text-fg">
                Ready to trace a query.
              </p>
              <p className="mt-1.5 max-w-[62ch] text-[13px] leading-relaxed text-fg-muted">
                Ask a question across the live Meridian Commerce documents or pick a sample preset above.
                Each reasoning hop, ONNX rerank, and citation verification streams live into the trace waterfall on the right.
              </p>
            </div>
          )}

          {!answer && isStreaming && (
            <div className="flex items-center gap-2 py-8 font-mono text-xs text-fg-muted">
              <span className="h-1.5 w-1.5 animate-pulse rounded-full bg-blue-600 dark:bg-blue-400" />
              Running retrieval, reranking, and faithfulness audit...
            </div>
          )}

          {answer && (
            <article className="space-y-2.5 text-[14.5px] leading-[1.68] text-fg-secondary">
              {lines.map((rawLine, idx) => {
                const trimmed = rawLine.trim();
                if (!trimmed) return <div key={idx} className="h-1" />;

                if (trimmed.startsWith("### ")) {
                  return (
                    <h4 key={idx} className="pt-2 text-[14px] font-semibold text-fg">
                      {renderInlineFormatting(
                        trimmed.slice(4),
                        citations,
                        activeCitationIndex,
                        handleCiteClick,
                        `h3-${idx}-`
                      )}
                    </h4>
                  );
                }

                if (trimmed.startsWith("## ")) {
                  return (
                    <h3 key={idx} className="pt-2 text-[15px] font-semibold text-fg">
                      {renderInlineFormatting(
                        trimmed.slice(3),
                        citations,
                        activeCitationIndex,
                        handleCiteClick,
                        `h2-${idx}-`
                      )}
                    </h3>
                  );
                }

                if (trimmed.startsWith("- ") || trimmed.startsWith("* ")) {
                  return (
                    <div key={idx} className="flex gap-2.5 pl-1">
                      <span className="mt-[11px] h-1 w-1 shrink-0 rounded-full bg-fg-muted" />
                      <p className="flex-1">
                        {renderInlineFormatting(
                          trimmed.slice(2),
                          citations,
                          activeCitationIndex,
                          handleCiteClick,
                          `li-${idx}-`
                        )}
                      </p>
                    </div>
                  );
                }

                return (
                  <p key={idx}>
                    {renderInlineFormatting(
                      rawLine,
                      citations,
                      activeCitationIndex,
                      handleCiteClick,
                      `p-${idx}-`
                    )}
                  </p>
                );
              })}
              {isStreaming && (
                <span className="inline-block h-4 w-[2px] animate-pulse bg-blue-600 align-middle dark:bg-blue-400" />
              )}
            </article>
          )}
        </div>
      </section>

      {/* Separate Boxed Sources Panel */}
      {citations.length > 0 && (
        <section className="panel overflow-hidden">
          <div className="panel-header">
            <h3 className="text-[11px] font-semibold uppercase tracking-wider text-fg-secondary">
              Sources ({citations.length})
            </h3>
            {activeCitationIndex !== null && (
              <button
                type="button"
                onClick={() => onSelectCitation(null)}
                className="font-mono text-[10.5px] text-fg-muted transition-colors hover:text-fg"
              >
                clear
              </button>
            )}
          </div>

          <div className="divide-y divide-zinc-200 dark:divide-zinc-800">
            {citations.map((cite) => {
              const isActive = activeCitationIndex === cite.index;
              const isExpanded = Boolean(expandedSources[cite.index]);
              return (
                <div
                  key={cite.chunk_id}
                  ref={(el) => {
                    rowRefs.current[cite.index] = el;
                  }}
                  className={`border-l-2 px-4 py-2.5 transition-colors ${
                    isActive
                      ? "source-active border-l-blue-600 dark:border-l-blue-500"
                      : "border-l-transparent hover:bg-zinc-50/80 dark:hover:bg-zinc-900/50"
                  }`}
                >
                  <button
                    type="button"
                    onClick={() => {
                      onSelectCitation(cite.index);
                      toggleSourceExpand(cite.index);
                    }}
                    className="w-full text-left"
                  >
                    <div className="flex items-center justify-between gap-3">
                      <div className="flex min-w-0 items-center gap-2">
                        <span className="shrink-0 font-mono text-[11px] font-semibold tabular-nums text-blue-600 dark:text-blue-400">
                          [{cite.index}]
                        </span>
                        <span className="truncate font-mono text-[12px] font-medium text-fg">
                          {cite.filename}
                        </span>
                        {cite.page !== null && (
                          <span className="shrink-0 font-mono text-[10px] text-fg-muted">
                            p.{cite.page}
                          </span>
                        )}
                        {isExpanded ? (
                          <ChevronDown className="h-3 w-3 shrink-0 text-fg-muted" />
                        ) : (
                          <ChevronRight className="h-3 w-3 shrink-0 text-fg-muted" />
                        )}
                      </div>

                      <div className="flex shrink-0 items-center gap-3 font-mono text-[10.5px] tabular-nums text-fg-muted">
                        {cite.rrf_score !== null && (
                          <span>
                            RRF <span className="text-fg-secondary">{cite.rrf_score.toFixed(4)}</span>
                          </span>
                        )}
                        {cite.rerank_score !== null && (
                          <span>
                            Rerank <span className="text-fg-secondary">{cite.rerank_score.toFixed(3)}</span>
                          </span>
                        )}
                      </div>
                    </div>

                    <p
                      className={`mt-1 pl-7 text-[12px] leading-relaxed text-fg-muted ${
                        isExpanded ? "" : "line-clamp-2"
                      }`}
                    >
                      {cite.excerpt}
                    </p>

                    {isExpanded && (
                      <div className="mt-1.5 pl-7 font-mono text-[10px] text-fg-muted">
                        chunk_id: {cite.chunk_id} · path: {cite.path}
                      </div>
                    )}
                  </button>
                </div>
              );
            })}
          </div>
        </section>
      )}
    </div>
  );
}
