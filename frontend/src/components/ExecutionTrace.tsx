import {
  AlertTriangle,
  ArrowUpDown,
  CheckCircle2,
  ChevronDown,
  ChevronRight,
  Compass,
  Database,
  GitFork,
  ListTree,
  RefreshCw,
  Search,
  ShieldAlert,
  ShieldCheck,
  XCircle,
} from "lucide-react";
import { useState } from "react";
import type { SSEPayloadMap, StreamEventItem } from "../types/trace";

interface ExecutionTraceProps {
  events: StreamEventItem[];
  isStreaming: boolean;
}

function fmtMs(ms: number | undefined): string {
  if (ms === undefined) return "";
  return ms >= 1000 ? `${(ms / 1000).toFixed(2)}s` : `${ms.toFixed(0)}ms`;
}

function EventNode({ item }: { item: StreamEventItem }) {
  const [expanded, setExpanded] = useState(false);

  let icon = <CheckCircle2 className="h-3.5 w-3.5 text-slate-400" />;
  let accent = "border-border bg-surface/85";
  let title: string = item.event;
  let badge: string | null = null;
  let body = null;
  let expandableContent = null;

  switch (item.event) {
    case "cache_check": {
      const d = item.data as SSEPayloadMap["cache_check"];
      icon = <Database className={`h-3.5 w-3.5 ${d.hit ? "text-emerald-400" : "text-slate-400"}`} />;
      title = "Cache Check";
      badge = d.bypassed ? "BYPASSED" : d.hit ? "HIT" : "MISS";
      body = (
        <div className="font-mono text-[11px] text-slate-400">
          {d.similarity !== null ? `best_cos=${d.similarity.toFixed(3)} · ` : ""}
          thr={d.threshold}
          {d.index_version ? ` · v:${d.index_version}` : ""}
        </div>
      );
      break;
    }
    case "cache_hit": {
      const d = item.data as SSEPayloadMap["cache_hit"];
      icon = <Database className="h-3.5 w-3.5 text-emerald-400" />;
      accent = "border-emerald-500/40 bg-emerald-500/10";
      title = "Semantic Cache Hit";
      badge = `cos=${d.similarity.toFixed(3)}`;
      body = (
        <p className="text-[11px] text-emerald-100/80">
          Matched cached query: “{d.cached_query}”
        </p>
      );
      break;
    }
    case "route_selected": {
      const d = item.data as SSEPayloadMap["route_selected"];
      icon = <Compass className="h-3.5 w-3.5 text-cyan-400" />;
      accent = "border-cyan-500/35 bg-cyan-500/5";
      title = "Route Selected";
      badge = d.route.toUpperCase();
      body = <p className="text-[11px] text-slate-300">{d.reason}</p>;
      break;
    }
    case "plan_created": {
      const d = item.data as SSEPayloadMap["plan_created"];
      icon = <ListTree className="h-3.5 w-3.5 text-sky-400" />;
      title = "Multi-Hop Plan";
      badge = `${d.sub_queries.length} / ${d.max_hops} max`;
      body = (
        <ol className="space-y-1 text-[11px] text-slate-300">
          {d.sub_queries.map((sq, i) => (
            <li key={i} className="flex gap-1.5">
              <span className="font-mono text-sky-400">{i + 1}.</span>
              <span>{sq}</span>
            </li>
          ))}
        </ol>
      );
      break;
    }
    case "hop_started": {
      const d = item.data as SSEPayloadMap["hop_started"];
      icon = <GitFork className="h-3.5 w-3.5 text-cyan-300" />;
      title = `Hop ${d.hop} Started`;
      badge = d.attempt > 1 ? `attempt #${d.attempt}` : `hop ${d.hop}`;
      body = (
        <p className="font-mono text-[11px] text-cyan-100/90 break-words">
          {d.sub_query}
        </p>
      );
      break;
    }
    case "retrieval_complete": {
      const d = item.data as SSEPayloadMap["retrieval_complete"];
      icon = <Search className="h-3.5 w-3.5 text-sky-400" />;
      title = `Hop ${d.hop} Hybrid Retrieval`;
      badge = `${d.chunks_count} chunks · ${fmtMs(d.latency_ms)}`;
      body = (
        <p className="font-mono text-[10px] text-slate-400 truncate" title={d.query_used}>
          q: {d.query_used}
        </p>
      );
      if (d.chunks.length > 0) {
        expandableContent = (
          <div className="mt-2 space-y-1 border-t border-border/70 pt-2">
            {d.chunks.map((c) => (
              <div
                key={c.chunk_id}
                className="flex items-center justify-between gap-2 rounded bg-canvas/80 px-2 py-1 font-mono text-[10px]"
              >
                <span className="truncate text-slate-300">{c.filename}</span>
                <span className="shrink-0 text-sky-300">
                  rrf={c.rrf_score.toFixed(4)}
                </span>
              </div>
            ))}
          </div>
        );
      }
      break;
    }
    case "rerank_complete": {
      const d = item.data as SSEPayloadMap["rerank_complete"];
      icon = <ArrowUpDown className="h-3.5 w-3.5 text-emerald-400" />;
      title = `Hop ${d.hop} ONNX Rerank`;
      badge = `top ${d.top_n} · ${fmtMs(d.latency_ms)}`;
      if (d.chunks.length > 0) {
        expandableContent = (
          <div className="mt-2 space-y-1 border-t border-border/70 pt-2">
            {d.chunks.map((c, idx) => (
              <div
                key={c.chunk_id}
                className="flex items-center justify-between gap-2 rounded bg-canvas/80 px-2 py-1 font-mono text-[10px]"
              >
                <span className="truncate text-slate-300">
                  #{idx + 1} {c.filename}
                </span>
                <span className="shrink-0 text-emerald-300">
                  ce={c.rerank_score !== null ? c.rerank_score.toFixed(3) : "—"}
                </span>
              </div>
            ))}
          </div>
        );
      }
      break;
    }
    case "rewrite_triggered": {
      const d = item.data as SSEPayloadMap["rewrite_triggered"];
      icon = <RefreshCw className="h-3.5 w-3.5 text-amber-400" />;
      accent = "border-amber-500/40 bg-amber-500/10";
      title = `Hop ${d.hop} Query Rewrite`;
      badge = `rel=${d.relevance_score.toFixed(2)}`;
      body = (
        <div className="space-y-1 text-[11px]">
          <p className="text-amber-200/80 line-through">{d.original_query}</p>
          <p className="font-mono text-amber-100">→ {d.rewritten_query}</p>
          <p className="text-[10px] text-amber-200/70">{d.reason}</p>
        </div>
      );
      break;
    }
    case "llm_failover": {
      const d = item.data as SSEPayloadMap["llm_failover"];
      icon = <AlertTriangle className="h-3.5 w-3.5 text-amber-400" />;
      accent = "border-amber-500/50 bg-amber-500/10";
      title = "LLM Failover";
      badge = d.simulated ? "SIMULATED" : d.circuit_state.toUpperCase();
      body = (
        <p className="font-mono text-[11px] text-amber-100">
          {d.from_model} → {d.to_model}
        </p>
      );
      break;
    }
    case "verification_complete": {
      const d = item.data as SSEPayloadMap["verification_complete"];
      icon = d.passed ? (
        <ShieldCheck className="h-3.5 w-3.5 text-emerald-400" />
      ) : (
        <ShieldAlert className="h-3.5 w-3.5 text-amber-400" />
      );
      accent = d.passed
        ? "border-emerald-500/35 bg-emerald-500/5"
        : "border-amber-500/40 bg-amber-500/10";
      title = "Faithfulness Verifier";
      badge = `${(d.score * 100).toFixed(0)}% · ${d.revised ? "REVISED" : d.passed ? "PASSED" : "FLAGGED"}`;
      if (d.unsupported_claims.length > 0) {
        body = (
          <ul className="space-y-0.5 text-[11px] text-amber-100/85">
            {d.unsupported_claims.map((claim, i) => (
              <li key={i}>• {claim}</li>
            ))}
          </ul>
        );
      }
      break;
    }
    case "final_response": {
      const d = item.data as SSEPayloadMap["final_response"];
      icon = <CheckCircle2 className="h-3.5 w-3.5 text-emerald-400" />;
      accent = "border-emerald-500/35 bg-emerald-500/5";
      title = "Completed";
      badge = `${fmtMs(d.telemetry.total_latency_ms)} · ${d.telemetry.total_tokens} tok`;
      break;
    }
    case "error": {
      const d = item.data as SSEPayloadMap["error"];
      icon = <XCircle className="h-3.5 w-3.5 text-rose-400" />;
      accent = "border-rose-500/50 bg-rose-500/10";
      title = `Error (${d.code})`;
      body = <p className="text-[11px] text-rose-200">{d.message}</p>;
      break;
    }
    default:
      break;
  }

  return (
    <div className="relative pl-6">
      <span className="absolute left-[7px] top-3 h-2 w-2 rounded-full border border-slate-500 bg-canvas" />
      <div className={`rounded-md border px-3 py-2 ${accent}`}>
        <div className="flex items-center justify-between gap-2">
          <div className="flex items-center gap-1.5 min-w-0">
            {icon}
            <span className="truncate text-xs font-medium text-slate-100">
              {title}
            </span>
          </div>
          <div className="flex items-center gap-1.5 shrink-0">
            {badge && (
              <span className="rounded border border-slate-700/80 bg-canvas/80 px-1.5 py-0.5 font-mono text-[9px] font-medium text-slate-300">
                {badge}
              </span>
            )}
            {expandableContent && (
              <button
                type="button"
                onClick={() => setExpanded((v) => !v)}
                className="text-slate-400 hover:text-cyan-300"
                aria-label="Toggle chunk details"
              >
                {expanded ? (
                  <ChevronDown className="h-3.5 w-3.5" />
                ) : (
                  <ChevronRight className="h-3.5 w-3.5" />
                )}
              </button>
            )}
          </div>
        </div>
        {body && <div className="mt-1.5">{body}</div>}
        {expanded && expandableContent}
      </div>
    </div>
  );
}

export function ExecutionTrace({ events, isStreaming }: ExecutionTraceProps) {
  return (
    <aside className="panel-card flex h-full flex-col rounded-lg p-4">
      <div className="mb-3 flex items-center justify-between border-b border-border/80 pb-2.5">
        <h2 className="text-xs font-semibold uppercase tracking-wider text-slate-200">
          Reasoning Trace Timeline
        </h2>
        <span className="font-mono text-[10px] text-slate-500">
          {events.length} event{events.length === 1 ? "" : "s"}
          {isStreaming ? " · live" : ""}
        </span>
      </div>

      {events.length === 0 ? (
        <div className="flex flex-1 flex-col items-center justify-center py-12 text-center">
          <p className="text-xs text-slate-500">
            Live SSE events appear here as each hop executes.
          </p>
          <p className="mt-1 font-mono text-[10px] text-slate-600">
            cache_check → route → plan → retrieve → rerank → grade → verify
          </p>
        </div>
      ) : (
        <div className="relative space-y-2.5 overflow-y-auto pr-1 max-h-[680px]">
          <div className="absolute bottom-2 left-[10.5px] top-2 w-px bg-border" />
          {events.map((item) => (
            <EventNode key={item.id} item={item} />
          ))}
        </div>
      )}
    </aside>
  );
}
