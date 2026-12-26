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
    <div className="min-h-[calc(100vh-48px)] bg-bg">
      <div className="mx-auto flex w-full max-w-[1440px] flex-col gap-3.5 p-4">
        {/* Boxed Command Composer Panel */}
        <form onSubmit={handleForm} className="panel overflow-hidden">
          <div className="p-3.5">
            <div className="flex flex-col gap-2.5 lg:flex-row lg:items-center">
              <div className="relative flex flex-1 items-center">
                <textarea
                  id="query-input"
                  name="query"
                  ref={textareaRef}
                  value={query}
                  onChange={(e) => onQueryChange(e.target.value)}
                  onKeyDown={handleKeyDown}
                  rows={1}
                  placeholder="Ask a technical question across architecture, incidents, and changelog... (Ctrl+Enter)"
                  className="w-full resize-none overflow-y-auto rounded-md border border-zinc-300 bg-surface px-3 py-2 text-[13.5px] leading-snug text-fg placeholder:text-fg-muted focus:border-zinc-900 focus:outline-none focus:ring-2 focus:ring-zinc-900/10 dark:border-zinc-700 dark:focus:border-zinc-400 dark:focus:ring-zinc-400/15"
                />
              </div>

              <div className="flex flex-wrap items-center gap-2">
                {/* Mode Switch */}
                <div className="inline-flex rounded-md border border-zinc-200 bg-zinc-100/90 p-0.5 font-mono text-[11px] dark:border-zinc-800 dark:bg-zinc-900">
                  <button
                    type="button"
                    onClick={() => onModeChange("agentic")}
                    className={`rounded-[4px] px-2.5 py-1 transition-colors ${
                      mode === "agentic"
                        ? "bg-zinc-950 font-medium text-white shadow-sm dark:bg-zinc-100 dark:text-zinc-950"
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
                        ? "bg-zinc-950 font-medium text-white shadow-sm dark:bg-zinc-100 dark:text-zinc-950"
                        : "text-fg-muted hover:text-fg"
                    }`}
                  >
                    Naive
                  </button>
                </div>

                {/* Bypass Cache */}
                <label
                  htmlFor="bypass-cache"
                  className="flex cursor-pointer select-none items-center gap-1.5 rounded-md border border-zinc-300/90 bg-surface px-2.5 py-1.5 text-[12px] text-fg-secondary transition-colors hover:border-zinc-400 dark:border-zinc-700 dark:hover:border-zinc-600"
                >
                  <input
                    id="bypass-cache"
                    name="bypass_cache"
                    type="checkbox"
                    checked={bypassCache}
                    onChange={(e) => onBypassCacheChange(e.target.checked)}
                    className="h-3.5 w-3.5 accent-zinc-900 dark:accent-zinc-100"
                  />
                  <span>Bypass cache</span>
                </label>

                {/* Chaos Failover */}
                <label
                  htmlFor="chaos-failover"
                  className={`flex cursor-pointer select-none items-center gap-1.5 rounded-md border px-2.5 py-1.5 text-[12px] transition-colors ${
                    simulateFailover
                      ? "border-amber-400 bg-amber-50 text-amber-900 dark:border-amber-500/50 dark:bg-amber-500/15 dark:text-amber-200"
                      : "border-zinc-300/90 bg-surface text-fg-secondary hover:border-zinc-400 dark:border-zinc-700 dark:hover:border-zinc-600"
                  }`}
                  title={
                    chaosEnabled
                      ? "Simulate primary LLM failure (does not poison breaker or pollute cache)"
                      : "ENABLE_CHAOS_TESTING=false on backend"
                  }
                >
                  <input
                    id="chaos-failover"
                    name="simulate_primary_failure"
                    type="checkbox"
                    checked={simulateFailover}
                    onChange={(e) => onSimulateFailoverChange(e.target.checked)}
                    className="h-3.5 w-3.5 accent-amber-500"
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
                    className="inline-flex h-[34px] items-center gap-1.5 rounded-md bg-zinc-950 px-3.5 text-[12px] font-medium text-white transition-colors hover:bg-zinc-800 disabled:cursor-not-allowed disabled:opacity-40 dark:bg-zinc-100 dark:text-zinc-950 dark:hover:bg-zinc-200"
                  >
                    Run
                    <ArrowRight className="h-3.5 w-3.5" />
                  </button>
                )}
              </div>
            </div>
          </div>

          {/* Sample Presets Footer Bar */}
          <div className="flex flex-wrap items-center gap-1.5 border-t border-zinc-200/80 bg-zinc-50/75 px-3.5 py-2 dark:border-zinc-800 dark:bg-zinc-900/50">
            <span className="mr-1 font-mono text-[10px] uppercase tracking-wider text-fg-muted">
              Samples
            </span>
            {SAMPLE_CHIPS.map((chip) => (
              <button
                key={chip.label}
                type="button"
                onClick={() => onQueryChange(chip.query)}
                className="inline-flex items-center gap-1.5 rounded-md border border-zinc-200 bg-surface px-2 py-0.5 text-[11px] text-fg-secondary transition-colors hover:border-zinc-300 hover:text-fg dark:border-zinc-700/80 dark:hover:border-zinc-600"
              >
                <span className="font-mono text-[9.5px] uppercase text-fg-muted">
                  {chip.kind}
                </span>
                <span className="text-zinc-300 dark:text-zinc-700">/</span>
                <span>{chip.label}</span>
              </button>
            ))}
          </div>
        </form>

        {/* Boxed 6-Column Telemetry Strip Panel */}
        <div className="panel overflow-hidden">
          <div className="grid grid-cols-2 divide-zinc-200 font-mono tabular-nums dark:divide-zinc-800 sm:grid-cols-3 lg:grid-cols-6 lg:divide-x">
            <div className="border-b border-r border-zinc-200 px-3.5 py-2.5 dark:border-zinc-800 lg:border-b-0 lg:border-r-0">
              <div className="text-[10px] uppercase tracking-wider text-fg-muted">
                Latency
              </div>
              <div className="mt-0.5 text-[13px] font-semibold text-fg">
                {telemetry ? fmtMs(telemetry.total_latency_ms) : isStreaming ? "live..." : "—"}
              </div>
              <div className="mt-0.5 truncate text-[10px] text-fg-muted">
                {telemetry
                  ? `R:${fmtMs(telemetry.retrieval_latency_ms)} · X:${fmtMs(telemetry.rerank_latency_ms)} · L:${fmtMs(telemetry.llm_latency_ms)}`
                  : "total elapsed"}
              </div>
            </div>

            <div className="border-b border-zinc-200 px-3.5 py-2.5 dark:border-zinc-800 sm:border-r lg:border-b-0 lg:border-r-0">
              <div className="text-[10px] uppercase tracking-wider text-fg-muted">
                Route
              </div>
              <div className="mt-0.5 flex items-baseline gap-1.5 text-[13px] font-semibold uppercase text-fg">
                <span>{activeRoute ?? "—"}</span>
              </div>
              <div className="mt-0.5 truncate text-[10px] text-fg-muted">
                {telemetry
                  ? `${telemetry.hops_executed} hop${telemetry.hops_executed === 1 ? "" : "s"} · ${telemetry.rewrites_executed} rewrite${telemetry.rewrites_executed === 1 ? "" : "s"}`
                  : "adaptive router"}
              </div>
            </div>

            <div className="border-b border-r border-zinc-200 px-3.5 py-2.5 dark:border-zinc-800 sm:border-r-0 lg:border-b-0">
              <div className="text-[10px] uppercase tracking-wider text-fg-muted">
                Cache
              </div>
              <div
                className={`mt-0.5 text-[13px] font-semibold ${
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
              </div>
              <div className="mt-0.5 truncate text-[10px] text-fg-muted">
                {sim !== null
                  ? `cos=${sim.toFixed(3)}`
                  : isBypassed
                    ? "skipped lookup"
                    : "semantic lru"}
              </div>
            </div>

            <div className="border-b border-zinc-200 px-3.5 py-2.5 dark:border-zinc-800 sm:border-b-0 sm:border-r lg:border-r-0">
              <div className="text-[10px] uppercase tracking-wider text-fg-muted">
                Tokens
              </div>
              <div className="mt-0.5 text-[13px] font-semibold text-fg">
                {telemetry ? telemetry.total_tokens.toLocaleString() : "—"}
              </div>
              <div className="mt-0.5 truncate text-[10px] text-fg-muted">
                {telemetry
                  ? `in:${telemetry.prompt_tokens.toLocaleString()} · out:${telemetry.completion_tokens.toLocaleString()}`
                  : "prompt + completion"}
              </div>
            </div>

            <div className="border-r border-zinc-200 px-3.5 py-2.5 dark:border-zinc-800 lg:border-r-0">
              <div className="text-[10px] uppercase tracking-wider text-fg-muted">
                Verifier
              </div>
              <div
                className={`mt-0.5 text-[13px] font-semibold ${
                  faith === null
                    ? "text-fg-muted"
                    : faith >= 0.75
                      ? "text-emerald-600 dark:text-emerald-400"
                      : "text-amber-600 dark:text-amber-400"
                }`}
              >
                {faith !== null ? `${(faith * 100).toFixed(0)}%` : "—"}
              </div>
              <div className="mt-0.5 truncate text-[10px] text-fg-muted">
                {telemetry?.mode === "naive"
                  ? "skipped (naive)"
                  : faith !== null
                    ? faith >= 0.75
                      ? "grounded · passed"
                      : "revised draft"
                    : "faithfulness audit"}
              </div>
            </div>

            <div className="px-3.5 py-2.5">
              <div className="text-[10px] uppercase tracking-wider text-fg-muted">
                Model
              </div>
              <div
                className="mt-0.5 truncate text-[13px] font-semibold text-fg"
                title={telemetry?.active_model ?? undefined}
              >
                {telemetry?.active_model ? telemetry.active_model.split("/").pop() : "—"}
              </div>
              <div className="mt-0.5 flex items-center gap-1.5 truncate text-[10px] uppercase text-fg-muted">
                <span>{telemetry?.active_provider ?? "circuit breaker"}</span>
                {telemetry?.failover_occurred && (
                  <span className="rounded bg-amber-100 px-1 py-0 text-[9px] font-medium text-amber-800 dark:bg-amber-500/20 dark:text-amber-300">
                    failover
                  </span>
                )}
              </div>
            </div>
          </div>
        </div>

        {/* 2-Column Structured Panel Workspace */}
        <div className="grid grid-cols-1 items-start gap-4 lg:grid-cols-12">
          <div className="min-w-0 lg:col-span-7">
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
          </div>

          <div className="min-w-0 lg:col-span-5">
            <TraceWaterfall
              spans={streamState.spans}
              isStreaming={streamState.isStreaming}
              elapsedMs={streamState.elapsedMs}
              startedAtMs={streamState.startedAtMs}
            />
          </div>
        </div>
      </div>
    </div>
  );
}
