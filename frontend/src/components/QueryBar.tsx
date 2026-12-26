import { Play, Square, Zap } from "lucide-react";
import type { FormEvent, KeyboardEvent } from "react";
import type { QueryMode } from "../types/trace";

interface SampleQuery {
  label: string;
  tag: "GENERAL" | "DIRECT" | "MULTI-HOP" | "UNANSWERABLE";
  query: string;
}

const SAMPLE_QUERIES: SampleQuery[] = [
  {
    label: "RRF formula",
    tag: "GENERAL",
    query: "What is the Reciprocal Rank Fusion (RRF) formula used to merge multiple ranked retrieval lists?",
  },
  {
    label: "keyforge-auth port & SLO",
    tag: "DIRECT",
    query: "Which runtime, port, and on-call channel belong to keyforge-auth?",
  },
  {
    label: "Team Orion 503 fix chain",
    tag: "MULTI-HOP",
    query:
      "Which release fixed the SEV-1 HTTP 503 incident affecting the service owned by Team Orion, and what database pool parameter delta did that release apply?",
  },
  {
    label: "Nonexistent INC-2026-099",
    tag: "UNANSWERABLE",
    query: "What caused incident INC-2026-099 and which engineer mitigated it?",
  },
];

const TAG_STYLE: Record<SampleQuery["tag"], string> = {
  GENERAL: "border-slate-600/60 bg-slate-800/70 text-slate-300",
  DIRECT: "border-sky-500/35 bg-sky-500/10 text-sky-300",
  "MULTI-HOP": "border-cyan-500/35 bg-cyan-500/10 text-cyan-300",
  UNANSWERABLE: "border-amber-500/35 bg-amber-500/10 text-amber-300",
};

interface QueryBarProps {
  query: string;
  onQueryChange: (val: string) => void;
  mode: QueryMode;
  onModeChange: (mode: QueryMode) => void;
  bypassCache: boolean;
  onBypassCacheChange: (val: boolean) => void;
  simulateFailover: boolean;
  onSimulateFailoverChange: (val: boolean) => void;
  isStreaming: boolean;
  chaosEnabled: boolean;
  onSubmit: () => void;
  onCancel: () => void;
}

export function QueryBar({
  query,
  onQueryChange,
  mode,
  onModeChange,
  bypassCache,
  onBypassCacheChange,
  simulateFailover,
  onSimulateFailoverChange,
  isStreaming,
  chaosEnabled,
  onSubmit,
  onCancel,
}: QueryBarProps) {
  const handleFormSubmit = (e: FormEvent) => {
    e.preventDefault();
    if (isStreaming) {
      onCancel();
      return;
    }
    if (query.trim()) onSubmit();
  };

  const handleKeyDown = (e: KeyboardEvent<HTMLTextAreaElement>) => {
    if ((e.metaKey || e.ctrlKey) && e.key === "Enter") {
      e.preventDefault();
      if (!isStreaming && query.trim()) onSubmit();
    }
  };

  return (
    <form onSubmit={handleFormSubmit} className="panel-card rounded-lg p-4">
      <div className="flex flex-col gap-3">
        <div className="flex flex-col gap-2 sm:flex-row sm:items-start">
          <textarea
            value={query}
            onChange={(e) => onQueryChange(e.target.value)}
            onKeyDown={handleKeyDown}
            rows={2}
            placeholder="Ask a technical question across Meridian Commerce architecture, incidents, and changelog… (Ctrl+Enter to run)"
            className="w-full resize-none rounded-md border border-border bg-canvas px-3 py-2.5 text-sm text-slate-100 placeholder-slate-500 focus:border-cyan-500/60 focus:outline-none focus:ring-1 focus:ring-cyan-500/40"
          />

          {isStreaming ? (
            <button
              type="button"
              onClick={onCancel}
              className="flex shrink-0 items-center justify-center gap-2 rounded-md border border-rose-500/50 bg-rose-500/15 px-4 py-2.5 text-xs font-semibold text-rose-200 transition hover:bg-rose-500/25 sm:h-[62px] sm:w-28"
            >
              <Square className="h-3.5 w-3.5 fill-current" />
              Cancel
            </button>
          ) : (
            <button
              type="submit"
              disabled={!query.trim()}
              className="flex shrink-0 items-center justify-center gap-2 rounded-md border border-cyan-400/50 bg-cyan-500/20 px-4 py-2.5 text-xs font-semibold text-cyan-100 transition hover:bg-cyan-500/30 disabled:cursor-not-allowed disabled:opacity-40 sm:h-[62px] sm:w-28"
            >
              <Play className="h-3.5 w-3.5 fill-current" />
              Run Query
            </button>
          )}
        </div>

        {/* Mode & Flags Bar */}
        <div className="flex flex-wrap items-center justify-between gap-3 border-t border-border/80 pt-3">
          <div className="flex flex-wrap items-center gap-3">
            {/* Agentic vs Naive Toggle */}
            <div className="inline-flex rounded-md border border-border bg-canvas p-0.5 font-mono text-[11px]">
              <button
                type="button"
                onClick={() => onModeChange("agentic")}
                className={`rounded px-2.5 py-1 transition ${
                  mode === "agentic"
                    ? "bg-cyan-500/20 text-cyan-200 shadow-sm"
                    : "text-slate-400 hover:text-slate-200"
                }`}
              >
                Agentic
              </button>
              <button
                type="button"
                onClick={() => onModeChange("naive")}
                className={`rounded px-2.5 py-1 transition ${
                  mode === "naive"
                    ? "bg-slate-700 text-slate-100 shadow-sm"
                    : "text-slate-400 hover:text-slate-200"
                }`}
              >
                Naive
              </button>
            </div>

            {/* Bypass Cache Toggle */}
            <label className="flex cursor-pointer items-center gap-2 text-xs text-slate-300 select-none">
              <input
                type="checkbox"
                checked={bypassCache}
                onChange={(e) => onBypassCacheChange(e.target.checked)}
                className="h-3.5 w-3.5 rounded border-slate-600 bg-canvas text-cyan-500 focus:ring-cyan-500/30"
              />
              <span>Bypass Cache</span>
            </label>

            {/* Chaos Failover Toggle */}
            <label
              className={`flex cursor-pointer items-center gap-2 rounded border px-2 py-0.5 text-xs transition select-none ${
                simulateFailover
                  ? "border-amber-500/50 bg-amber-500/10 text-amber-200"
                  : "border-transparent text-slate-300 hover:text-slate-100"
              }`}
              title={
                chaosEnabled
                  ? "Forces deterministic failover from primary to fallback without poisoning the circuit breaker"
                  : "ENABLE_CHAOS_TESTING=false on backend; flag will be ignored"
              }
            >
              <input
                type="checkbox"
                checked={simulateFailover}
                onChange={(e) => onSimulateFailoverChange(e.target.checked)}
                className="h-3.5 w-3.5 rounded border-amber-600 bg-canvas text-amber-500 focus:ring-amber-500/30"
              />
              <Zap className="h-3 w-3 text-amber-400" />
              <span>Simulate Primary Failure</span>
            </label>
          </div>

          <span className="font-mono text-[10px] text-slate-500">
            SSE stream: POST /api/v1/query/stream
          </span>
        </div>

        {/* Sample Query Chips */}
        <div className="flex flex-wrap items-center gap-2">
          <span className="font-mono text-[10px] uppercase tracking-wider text-slate-500">
            Samples:
          </span>
          {SAMPLE_QUERIES.map((sample) => (
            <button
              key={sample.label}
              type="button"
              onClick={() => onQueryChange(sample.query)}
              className="group flex items-center gap-1.5 rounded-full border border-border bg-surface px-2.5 py-1 text-[11px] text-slate-300 transition hover:border-cyan-500/40 hover:text-slate-100"
            >
              <span
                className={`rounded border px-1 py-0.2 font-mono text-[9px] font-medium ${TAG_STYLE[sample.tag]}`}
              >
                {sample.tag}
              </span>
              <span>{sample.label}</span>
            </button>
          ))}
        </div>
      </div>
    </form>
  );
}
