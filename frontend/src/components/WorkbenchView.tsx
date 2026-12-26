import { ArrowRight, Square } from "lucide-react";
import { type FormEvent, type KeyboardEvent, useEffect, useRef } from "react";
import type { StreamQueryState } from "../hooks/useStreamQuery";
import type { QueryMode } from "../types/trace";
import { AnswerPane } from "./AnswerPane";
import { TraceWaterfall } from "./TraceWaterfall";

interface WorkbenchViewProps {
  query: string;
  onQueryChange: (val: string) => void;
  mode: QueryMode;
  onModeChange: (mode: QueryMode) => void;
  bypassCache: boolean;
  onBypassCacheChange: (val: boolean) => void;
  simulateFailover: boolean;
  onSimulateFailoverChange: (val: boolean) => void;
  chaosEnabled: boolean;
  activeCitationIndex: number | null;
  onSelectCitation: (idx: number | null) => void;
  streamState: StreamQueryState;
  onSubmit: () => void;
  onCancel: () => void;
}

const SAMPLE_CHIPS: Array<{ label: string; kind: string; query: string }> = [
  {
    label: "RRF formula",
    kind: "general",
    query: "What is the Reciprocal Rank Fusion (RRF) formula used to merge multiple ranked retrieval lists?",
  },
  {
    label: "keyforge-auth port & channel",
    kind: "direct",
    query: "Which runtime, port, and on-call channel belong to keyforge-auth?",
  },
  {
    label: "Team Orion 503 fix chain",
    kind: "multi-hop",
    query:
      "Which release fixed the SEV-1 HTTP 503 incident affecting the service owned by Team Orion, and what database pool parameter delta did that release apply?",
  },
  {
    label: "Nonexistent INC-2026-099",
    kind: "unanswerable",
    query: "What caused incident INC-2026-099 and which engineer mitigated it?",
  },
];

function fmtMs(ms: number | undefined): string {
  if (ms === undefined) return "—";
  return ms >= 1000 ? `${(ms / 1000).toFixed(2)}s` : `${Math.round(ms)}ms`;
}

export function WorkbenchView({
  query,
  onQueryChange,
  mode,
  onModeChange,
  bypassCache,
  onBypassCacheChange,
  simulateFailover,
  onSimulateFailoverChange,
  chaosEnabled,
  activeCitationIndex,
  onSelectCitation,
  streamState,
  onSubmit,
  onCancel,
}: WorkbenchViewProps) {
  const {
    isStreaming,
    telemetry,
    route,
    cacheHit,
    cacheBypassed,
    cacheSimilarity,
    verificationScore,
  } = streamState;

  const textareaRef = useRef<HTMLTextAreaElement | null>(null);
  useEffect(() => {
    const el = textareaRef.current;
    if (!el) return;
    el.style.height = "auto";
    el.style.height = `${Math.min(el.scrollHeight, 108)}px`;
  }, [query]);

  const activeRoute = telemetry?.route ?? route;
  const isHit = telemetry?.cache_hit ?? cacheHit;
  const isBypassed = !isHit && cacheBypassed;
  const sim = telemetry?.cache_similarity ?? cacheSimilarity;
  const faith = telemetry?.faithfulness_score ?? verificationScore;

  const handleForm = (e: FormEvent) => {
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
    <div className="flex h-[calc(100vh-48px)] flex-col overflow-hidden">
      {/* Docked Command Strip */}
      <form
        onSubmit={handleForm}
        className="shrink-0 border-b border-line bg-bg-subtle px-4 py-3"
      >
        <div className="flex flex-col gap-2.5 lg:flex-row lg:items-center">
          <div className="relative flex flex-1 items-center">
            <textarea
              ref={textareaRef}
              value={query}
              onChange={(e) => onQueryChange(e.target.value)}
              onKeyDown={handleKeyDown}
              rows={1}
              placeholder="Ask a technical question across architecture, incidents, and changelog... (Ctrl+Enter)"
              className="w-full resize-none overflow-y-auto rounded-md border border-line-strong bg-bg px-3 py-2 text-[13.5px] leading-snug text-fg placeholder:text-fg-muted focus:border-blue-500 focus:outline-none focus:ring-2 focus:ring-blue-500/15"
            />
          </div>

          <div className="flex flex-wrap items-center gap-2">
            {/* Mode Switch */}
            <div className="inline-flex rounded-md border border-line bg-bg p-0.5 font-mono text-[11px]">
              <button
                type="button"
                onClick={() => onModeChange("agentic")}
                className={`rounded-[4px] px-2.5 py-1 transition-colors ${
                  mode === "agentic"
                    ? "bg-fg text-bg font-medium"
                    : "text-fg-muted hover:text-fg"
                }`}
              >
                Agentic
              </button>
              <button
                type="button"
                onClick={() => onModeChange("naive")}
                className={`rounded-[4px] px-2.5 py-1 transition-colors ${
                  mode === "naive"
                    ? "bg-fg text-bg font-medium"
                    : "text-fg-muted hover:text-fg"
                }`}
              >
                Naive
              </button>
            </div>

            {/* Bypass Cache */}
            <label className="flex cursor-pointer items-center gap-1.5 rounded-md border border-line bg-bg px-2.5 py-1.5 text-[12px] text-fg-secondary hover:border-line-strong select-none">
              <input
                type="checkbox"
                checked={bypassCache}
                onChange={(e) => onBypassCacheChange(e.target.checked)}
                className="h-3 w-3 accent-blue-600"
              />
              <span>Bypass cache</span>
            </label>

            {/* Chaos Failover */}
            <label
              className={`flex cursor-pointer items-center gap-1.5 rounded-md border px-2.5 py-1.5 text-[12px] transition-colors select-none ${
                simulateFailover
                  ? "border-amber-400 bg-amber-50 text-amber-900 dark:border-amber-500/50 dark:bg-amber-500/15 dark:text-amber-200"
                  : "border-line bg-bg text-fg-secondary hover:border-line-strong"
              }`}
              title={
                chaosEnabled
                  ? "Simulate primary LLM failure (does not poison breaker or pollute cache)"
                  : "ENABLE_CHAOS_TESTING=false on backend"
              }
            >
              <input
                type="checkbox"
                checked={simulateFailover}
                onChange={(e) => onSimulateFailoverChange(e.target.checked)}
                className="h-3 w-3 accent-amber-500"
              />
              <span>Chaos failover</span>
            </label>

            {/* Run / Cancel */}
            {isStreaming ? (
              <button
                type="button"
                onClick={onCancel}
                className="inline-flex h-[34px] items-center gap-1.5 rounded-md bg-rose-600 px-3.5 text-[12px] font-medium text-white transition-colors hover:bg-rose-700"
              >
                <Square className="h-3 w-3 fill-current" />
                Cancel
              </button>
            ) : (
              <button
                type="submit"
                disabled={!query.trim()}
                className="inline-flex h-[34px] items-center gap-1.5 rounded-md bg-blue-600 px-3.5 text-[12px] font-medium text-white transition-colors hover:bg-blue-700 disabled:cursor-not-allowed disabled:opacity-40 dark:bg-blue-500 dark:hover:bg-blue-600"
              >
                Run
                <ArrowRight className="h-3.5 w-3.5" />
              </button>
            )}
          </div>
        </div>

        {/* Sample Chips */}
        <div className="mt-2 flex flex-wrap items-center gap-1.5">
          <span className="mr-1 font-mono text-[10px] uppercase tracking-wider text-fg-muted">
            Samples
          </span>
          {SAMPLE_CHIPS.map((chip) => (
            <button
              key={chip.label}
              type="button"
              onClick={() => onQueryChange(chip.query)}
              className="inline-flex items-center gap-1.5 rounded-md border border-line bg-bg px-2 py-0.5 text-[11px] text-fg-secondary transition-colors hover:border-line-strong hover:text-fg"
            >
              <span className="font-mono text-[9.5px] uppercase text-fg-muted">
                {chip.kind}
              </span>
              <span className="text-line-strong">/</span>
              <span>{chip.label}</span>
            </button>
          ))}
        </div>
      </form>

      {/* Flat Hairline Telemetry Strip */}
      <div className="flex shrink-0 flex-wrap items-center gap-x-6 gap-y-1.5 border-b border-line bg-bg px-4 py-2 font-mono text-[11px] tabular-nums">
        <div className="flex items-center gap-1.5">
          <span className="text-fg-muted">Latency</span>
          <span className="font-medium text-fg">
            {telemetry ? fmtMs(telemetry.total_latency_ms) : isStreaming ? "live" : "—"}
          </span>
          {telemetry && (
            <span className="text-[10px] text-fg-muted">
              (R:{fmtMs(telemetry.retrieval_latency_ms)} X:{fmtMs(telemetry.rerank_latency_ms)} L:{fmtMs(telemetry.llm_latency_ms)})
            </span>
          )}
        </div>

        <div className="flex items-center gap-1.5">
          <span className="text-fg-muted">Route</span>
          <span className="font-medium uppercase text-fg">{activeRoute ?? "—"}</span>
          {telemetry && (
            <span className="text-fg-muted">
              {telemetry.hops_executed}h · {telemetry.rewrites_executed}rw
            </span>
          )}
        </div>

        <div className="flex items-center gap-1.5">
          <span className="text-fg-muted">Cache</span>
          <span
            className={`font-medium ${
              isHit
                ? "text-emerald-600 dark:text-emerald-400"
                : isBypassed
                  ? "text-amber-600 dark:text-amber-400"
                  : "text-fg"
            }`}
          >
            {isHit
              ? "HIT"
              : isBypassed
                ? "BYPASSED"
                : telemetry || sim !== null
                  ? "MISS"
                  : "—"}
          </span>
          {sim !== null && (
            <span className="text-[10px] text-fg-muted">cos={sim.toFixed(3)}</span>
          )}
        </div>

        <div className="flex items-center gap-1.5">
          <span className="text-fg-muted">Tokens</span>
          <span className="font-medium text-fg">
            {telemetry ? telemetry.total_tokens.toLocaleString() : "—"}
          </span>
        </div>

        <div className="flex items-center gap-1.5">
          <span className="text-fg-muted">Verifier</span>
          <span
            className={`font-medium ${
              faith === null
                ? "text-fg-muted"
                : faith >= 0.75
                  ? "text-emerald-600 dark:text-emerald-400"
                  : "text-amber-600 dark:text-amber-400"
            }`}
          >
            {faith !== null ? `${(faith * 100).toFixed(0)}%` : "—"}
          </span>
        </div>

        <div className="flex items-center gap-1.5">
          <span className="text-fg-muted">Model</span>
          <span className="font-medium text-fg">
            {telemetry?.active_model ? telemetry.active_model.split("/").pop() : "—"}
          </span>
          {telemetry?.failover_occurred && (
            <span className="rounded bg-amber-100 px-1.5 py-0 font-mono text-[9.5px] font-medium uppercase text-amber-800 dark:bg-amber-500/20 dark:text-amber-300">
              failover
            </span>
          )}
        </div>
      </div>

      {/* 2-Column Full-Bleed Split Workspace */}
      <div className="grid min-h-0 flex-1 grid-cols-1 divide-y divide-line overflow-y-auto lg:grid-cols-[minmax(0,58%)_minmax(0,42%)] lg:divide-x lg:divide-y-0 lg:overflow-hidden">
        <AnswerPane
          answer={streamState.streamedAnswer}
          citations={streamState.citations}
          failovers={streamState.failovers}
          error={streamState.error}
          isStreaming={streamState.isStreaming}
          cancelled={streamState.cancelled}
          requestId={streamState.requestId}
          activeCitationIndex={activeCitationIndex}
          onSelectCitation={onSelectCitation}
        />

        <TraceWaterfall
          spans={streamState.spans}
          isStreaming={streamState.isStreaming}
          elapsedMs={streamState.elapsedMs}
          startedAtMs={streamState.startedAtMs}
        />
      </div>
    </div>
  );
}
