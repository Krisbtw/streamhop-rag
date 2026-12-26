import { ChevronDown, ChevronRight } from "lucide-react";
import { useEffect, useState } from "react";
import type { SpanKind, WaterfallSpan } from "../types/trace";

interface TraceWaterfallProps {
  spans: WaterfallSpan[];
  isStreaming: boolean;
  elapsedMs: number;
  startedAtMs: number | null;
}

const BAR_CLASS: Record<SpanKind, string> = {
  control: "bg-zinc-500 dark:bg-zinc-400",
  retrieve: "bg-blue-600 dark:bg-blue-500",
  amber: "bg-amber-500 dark:bg-amber-400",
  success: "bg-emerald-600 dark:bg-emerald-500",
  error: "bg-rose-500 dark:bg-rose-400",
};

const DOT_CLASS: Record<SpanKind, string> = {
  control: "bg-zinc-400",
  retrieve: "bg-blue-600 dark:bg-blue-400",
  amber: "bg-amber-500 dark:bg-amber-400",
  success: "bg-emerald-600 dark:bg-emerald-400",
  error: "bg-rose-500 dark:bg-rose-400",
};

function fmtDuration(ms: number): string {
  if (ms >= 10000) return `${(ms / 1000).toFixed(2)}s`;
  return `${Math.round(ms)}ms`;
}

export function TraceWaterfall({
  spans,
  isStreaming,
  elapsedMs,
  startedAtMs,
}: TraceWaterfallProps) {
  const [expandedId, setExpandedId] = useState<string | null>(null);
  const [liveClockMs, setLiveClockMs] = useState(0);

  useEffect(() => {
    if (!isStreaming || startedAtMs === null) return;
    setLiveClockMs(Date.now() - startedAtMs);
    const id = window.setInterval(() => {
      setLiveClockMs(Date.now() - startedAtMs);
    }, 100);
    return () => window.clearInterval(id);
  }, [isStreaming, startedAtMs]);

  const maxTimelineMs = Math.max(
    isStreaming ? liveClockMs : elapsedMs,
    ...spans.map((s) => s.offsetMs + s.durationMs),
    100
  );

  const displayedClock = isStreaming ? liveClockMs : elapsedMs;

  return (
    <aside className="panel flex flex-col overflow-hidden">
      {/* Crisp 36px Header */}
      <div className="panel-header">
        <h2 className="text-[11px] font-semibold uppercase tracking-wider text-fg-secondary">
          Execution Trace
        </h2>

        <div className="flex items-center gap-2 font-mono text-[10.5px] tabular-nums text-fg-muted">
          {isStreaming && (
            <span className="h-1.5 w-1.5 animate-pulse rounded-full bg-blue-600 dark:bg-blue-400" />
          )}
          <span>
            {spans.length} {spans.length === 1 ? "span" : "spans"}
            {spans.length > 0 || isStreaming ? ` · ${fmtDuration(displayedClock)}` : ""}
          </span>
        </div>
      </div>

      {/* Column Subheader */}
      <div className="grid shrink-0 grid-cols-[minmax(130px,42%)_1fr_58px] items-center gap-2 border-b border-zinc-200 bg-surface px-4 py-1.5 font-mono text-[10px] uppercase tracking-wider text-fg-muted dark:border-zinc-800">
        <span>Span</span>
        <div className="flex items-center justify-between">
          <span>0ms</span>
          <span>{fmtDuration(maxTimelineMs / 2)}</span>
          <span>{fmtDuration(maxTimelineMs)}</span>
        </div>
        <span className="text-right">Dur</span>
      </div>

      {/* Waterfall Rows */}
      {spans.length === 0 ? (
        <div className="flex flex-col items-center justify-center px-6 py-14 text-center">
          <p className="text-[13px] font-medium text-fg-secondary">
            No spans recorded yet
          </p>
          <p className="mt-1 font-mono text-[11px] text-fg-muted">
            cache_check · route · plan · retrieve · rerank · verify
          </p>
        </div>
      ) : (
        <div className="divide-y divide-zinc-200/80 dark:divide-zinc-800/80">
          {spans.map((span) => {
            const leftPct = Math.max(0, Math.min(97, (span.offsetMs / maxTimelineMs) * 100));
            const rawWidth = (span.durationMs / maxTimelineMs) * 100;
            const widthPct = Math.max(1.5, Math.min(100 - leftPct, rawWidth));
            const isExpanded = expandedId === span.id;

            return (
              <div key={span.id} className="bg-surface">
                <button
                  type="button"
                  onClick={() => setExpandedId(isExpanded ? null : span.id)}
                  className={`grid h-8 w-full grid-cols-[minmax(130px,42%)_1fr_58px] items-center gap-2 px-4 text-left transition-colors ${
                    isExpanded
                      ? "bg-zinc-50 dark:bg-zinc-900/70"
                      : "hover:bg-zinc-50/80 dark:hover:bg-zinc-900/50"
                  }`}
                >
                  {/* Left: Span Label */}
                  <div className="flex min-w-0 items-center gap-1.5">
                    {isExpanded ? (
                      <ChevronDown className="h-3 w-3 shrink-0 text-fg-muted" />
                    ) : (
                      <ChevronRight className="h-3 w-3 shrink-0 text-fg-muted" />
                    )}
                    <span className={`h-1.5 w-1.5 shrink-0 rounded-full ${DOT_CLASS[span.kind]}`} />
                    <span className="truncate font-mono text-[11px] text-fg">
                      {span.label}
                    </span>
                    {span.badge && (
                      <span className="hidden shrink-0 rounded border border-zinc-200 bg-zinc-100 px-1 py-0 font-mono text-[9.5px] text-fg-muted dark:border-zinc-700 dark:bg-zinc-800 sm:inline">
                        {span.badge}
                      </span>
                    )}
                  </div>

                  {/* Middle: Timing Track */}
                  <div className="relative h-2.5 w-full rounded-[2px] bg-zinc-100 dark:bg-zinc-800">
                    <div
                      className={`absolute bottom-0 top-0 rounded-[2px] transition-all duration-150 ${BAR_CLASS[span.kind]}`}
                      style={{
                        left: `${leftPct}%`,
                        width: `${widthPct}%`,
                      }}
                    />
                  </div>

                  {/* Right: Duration */}
                  <span className="text-right font-mono text-[11px] tabular-nums text-fg-secondary">
                    {fmtDuration(span.durationMs)}
                  </span>
                </button>

                {/* Recessed Monospace Inspector */}
                {isExpanded && (
                  <div className="border-t border-zinc-200 bg-zinc-50/90 px-4 py-3 dark:border-zinc-800 dark:bg-zinc-900/60">
                    <p className="mb-2 text-[11.5px] font-medium text-fg-secondary">
                      {span.summary}
                    </p>
                    <pre className="max-h-72 overflow-auto whitespace-pre-wrap break-words rounded-md border border-zinc-200 bg-surface p-2.5 font-mono text-[10.5px] leading-relaxed text-fg-secondary dark:border-zinc-800">
                      {JSON.stringify(span.details, null, 2)}
                    </pre>
                  </div>
                )}
              </div>
            );
          })}
        </div>
      )}

      {/* Anchored Color Key Footer */}
      <div className="flex shrink-0 flex-wrap items-center gap-x-4 gap-y-1 rounded-b-lg border-t border-zinc-200 bg-zinc-50/80 px-4 py-2 font-mono text-[10px] text-fg-muted dark:border-zinc-800 dark:bg-zinc-900/60">
        <span className="flex items-center gap-1.5">
          <span className="h-2 w-2 rounded-[1px] bg-zinc-500 dark:bg-zinc-400" /> control
        </span>
        <span className="flex items-center gap-1.5">
          <span className="h-2 w-2 rounded-[1px] bg-blue-600 dark:bg-blue-500" /> retrieve
        </span>
        <span className="flex items-center gap-1.5">
          <span className="h-2 w-2 rounded-[1px] bg-amber-500 dark:bg-amber-400" /> rerank / rewrite / failover
        </span>
        <span className="flex items-center gap-1.5">
          <span className="h-2 w-2 rounded-[1px] bg-emerald-600 dark:bg-emerald-500" /> cache hit / verify
        </span>
      </div>
    </aside>
  );
}
