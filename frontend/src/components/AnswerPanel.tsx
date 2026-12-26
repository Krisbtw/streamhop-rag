import { AlertTriangle, FileText, Loader2, Sparkles } from "lucide-react";
import { Fragment, type ReactNode, useRef } from "react";
import type {
  Citation,
  ErrorPayload,
  LLMFailoverPayload,
} from "../types/trace";

interface AnswerPanelProps {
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
          className={`mx-0.5 inline-flex items-center rounded px-1.5 py-0 font-mono text-[11px] font-semibold leading-5 transition ${
            isActive
              ? "border border-cyan-300 bg-cyan-400/30 text-cyan-100 shadow-[0_0_10px_rgba(34,211,238,0.35)]"
              : exists
                ? "border border-cyan-500/40 bg-cyan-500/15 text-cyan-300 hover:bg-cyan-500/25"
                : "border border-rose-500/40 bg-rose-500/10 text-rose-300"
          }`}
          title={exists ? `Inspect citation [${citeNum}]` : `Out-of-bounds citation [${citeNum}]`}
        >
          [{citeNum}]
        </button>
      );
    }

    if (part.startsWith("`") && part.endsWith("`") && part.length >= 2) {
      return (
        <code
          key={key}
          className="rounded border border-slate-700/80 bg-canvas px-1 py-0.5 font-mono text-[12px] text-cyan-200"
        >
          {part.slice(1, -1)}
        </code>
      );
    }

    if (part.startsWith("**") && part.endsWith("**") && part.length > 4) {
      return (
        <strong key={key} className="font-semibold text-slate-50">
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

export function AnswerPanel({
  answer,
  citations,
  failovers,
  error,
  isStreaming,
  cancelled,
  requestId,
  activeCitationIndex,
  onSelectCitation,
}: AnswerPanelProps) {
  const cardRefs = useRef<Record<number, HTMLDivElement | null>>({});

  const handleCiteClick = (index: number) => {
    onSelectCitation(index);
    const el = cardRefs.current[index];
    if (el) {
      el.scrollIntoView({ behavior: "smooth", block: "nearest" });
    }
  };

  const lines = answer ? answer.split(/\r?\n/) : [];

  return (
    <div className="flex flex-col gap-4">
      {/* Failover Banner */}
      {failovers.length > 0 && (
        <div className="rounded-lg border border-amber-500/45 bg-amber-500/10 px-3.5 py-2.5">
          <div className="flex items-start gap-2.5">
            <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0 text-amber-400" />
            <div className="min-w-0 flex-1 text-xs">
              <div className="flex flex-wrap items-center gap-2 font-semibold text-amber-200">
                <span>LLM Failover Triggered ({failovers.length}×)</span>
                {failovers[0].simulated && (
                  <span className="rounded border border-amber-400/50 bg-amber-400/15 px-1.5 py-0.5 font-mono text-[10px] uppercase">
                    Chaos Simulated
                  </span>
                )}
              </div>
              <p className="mt-1 font-mono text-[11px] text-amber-100/85">
                {failovers[0].from_provider} ({failovers[0].from_model}) →{" "}
                {failovers[0].to_provider} ({failovers[0].to_model}) · state:{" "}
                <span className="uppercase">{failovers[0].circuit_state}</span>
              </p>
              <p className="mt-0.5 truncate text-[11px] text-amber-200/75">
                {failovers[0].reason}
              </p>
            </div>
          </div>
        </div>
      )}

      {/* Error Banner */}
      {error && (
        <div className="rounded-lg border border-rose-500/45 bg-rose-500/10 px-3.5 py-2.5 text-xs text-rose-200">
          <div className="font-mono font-semibold">ERROR: {error.code}</div>
          <p className="mt-1 text-rose-100/90">{error.message}</p>
        </div>
      )}

      {/* Grounded Answer Card */}
      <section className="panel-card rounded-lg p-4">
        <div className="mb-3 flex items-center justify-between gap-2 border-b border-border/80 pb-2.5">
          <div className="flex items-center gap-2">
            {isStreaming ? (
              <Loader2 className="h-4 w-4 animate-spin text-cyan-400" />
            ) : (
              <Sparkles className="h-4 w-4 text-cyan-400" />
            )}
            <h2 className="text-xs font-semibold uppercase tracking-wider text-slate-200">
              Grounded Answer
            </h2>
            {cancelled && (
              <span className="rounded border border-amber-500/40 bg-amber-500/10 px-1.5 py-0.5 font-mono text-[10px] text-amber-300">
                CANCELLED
              </span>
            )}
          </div>
          {requestId && (
            <span className="font-mono text-[10px] text-slate-500">
              {requestId}
            </span>
          )}
        </div>

        {!answer && !isStreaming && !error && (
          <div className="py-10 text-center">
            <p className="text-sm text-slate-400">
              Submit a query or select one of the sample chips above to stream a grounded trace.
            </p>
            <p className="mt-1 font-mono text-[11px] text-slate-600">
              Adaptive routing · Hybrid BM25 + Cosine KNN · ONNX Cross-Encoder · Faithfulness Verifier
            </p>
          </div>
        )}

        {!answer && isStreaming && (
          <div className="flex items-center gap-2 py-8 font-mono text-xs text-slate-400">
            <span className="h-2 w-2 animate-pulse rounded-full bg-cyan-400" />
            Executing retrieval, reranking, and grounding checks…
          </div>
        )}

        {answer && (
          <div className="space-y-2 text-sm leading-relaxed text-slate-200">
            {lines.map((rawLine, idx) => {
              const trimmed = rawLine.trim();
              if (!trimmed) return <div key={idx} className="h-1" />;
              if (trimmed.startsWith("- ") || trimmed.startsWith("* ")) {
                return (
                  <div key={idx} className="flex gap-2 pl-2">
                    <span className="mt-2 h-1.5 w-1.5 shrink-0 rounded-full bg-cyan-400/80" />
                    <p>
                      {renderInlineFormatting(
                        trimmed.slice(2),
                        citations,
                        activeCitationIndex,
                        handleCiteClick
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
                    handleCiteClick
                  )}
                </p>
              );
            })}
            {isStreaming && (
              <span className="inline-block h-4 w-1.5 animate-pulse bg-cyan-400 align-middle" />
            )}
          </div>
        )}
      </section>

      {/* Source Citations */}
      {citations.length > 0 && (
        <section className="panel-card rounded-lg p-4">
          <div className="mb-3 flex items-center justify-between border-b border-border/80 pb-2">
            <div className="flex items-center gap-2">
              <FileText className="h-4 w-4 text-emerald-400" />
              <h3 className="text-xs font-semibold uppercase tracking-wider text-slate-200">
                Source Citations ({citations.length})
              </h3>
            </div>
            {activeCitationIndex !== null && (
              <button
                type="button"
                onClick={() => onSelectCitation(null)}
                className="font-mono text-[10px] text-slate-400 hover:text-slate-200"
              >
                Clear highlight
              </button>
            )}
          </div>

          <div className="grid gap-2.5 sm:grid-cols-2">
            {citations.map((cite) => {
              const selected = activeCitationIndex === cite.index;
              return (
                <div
                  key={cite.chunk_id}
                  ref={(el) => {
                    cardRefs.current[cite.index] = el;
                  }}
                  onClick={() => onSelectCitation(selected ? null : cite.index)}
                  className={`cursor-pointer rounded-md border p-3 transition ${
                    selected
                      ? "citation-flash border-cyan-400 bg-cyan-500/10"
                      : "border-border bg-surface/80 hover:border-slate-600"
                  }`}
                >
                  <div className="flex items-start justify-between gap-2">
                    <div className="flex items-center gap-2 min-w-0">
                      <span className="inline-flex h-5 min-w-[24px] items-center justify-center rounded border border-cyan-500/40 bg-cyan-500/15 px-1 font-mono text-[11px] font-semibold text-cyan-300">
                        [{cite.index}]
                      </span>
                      <span className="truncate font-mono text-xs font-medium text-slate-100">
                        {cite.filename}
                      </span>
                    </div>
                    {cite.page !== null && (
                      <span className="shrink-0 font-mono text-[10px] text-slate-500">
                        p.{cite.page}
                      </span>
                    )}
                  </div>

                  <div className="mt-2 flex flex-wrap gap-1.5 font-mono text-[10px]">
                    <span className="rounded border border-slate-700/80 bg-canvas px-1.5 py-0.5 text-slate-400">
                      id:{cite.chunk_id}
                    </span>
                    {cite.rrf_score !== null && (
                      <span className="rounded border border-sky-500/25 bg-sky-500/10 px-1.5 py-0.5 text-sky-300">
                        rrf:{cite.rrf_score.toFixed(4)}
                      </span>
                    )}
                    {cite.rerank_score !== null && (
                      <span className="rounded border border-emerald-500/25 bg-emerald-500/10 px-1.5 py-0.5 text-emerald-300">
                        rerank:{cite.rerank_score.toFixed(3)}
                      </span>
                    )}
                  </div>

                  <p className="mt-2 line-clamp-4 text-[11px] leading-relaxed text-slate-400">
                    {cite.excerpt}
                  </p>
                </div>
              );
            })}
          </div>
        </section>
      )}
    </div>
  );
}
