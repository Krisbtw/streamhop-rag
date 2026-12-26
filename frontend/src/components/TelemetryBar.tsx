import { Clock, Cpu, Database, GitBranch, RefreshCw, ShieldCheck } from "lucide-react";
import type { RouteType, Telemetry } from "../types/trace";

interface TelemetryBarProps {
  telemetry: Telemetry | null;
  route: RouteType | null;
  cacheHit: boolean;
  cacheBypassed: boolean;
  cacheSimilarity: number | null;
  verificationScore: number | null;
  isStreaming: boolean;
}

function fmtMs(ms: number | undefined): string {
  if (ms === undefined || ms === null) return "—";
  if (ms >= 1000) return `${(ms / 1000).toFixed(2)}s`;
  return `${ms.toFixed(0)}ms`;
}

export function TelemetryBar({
  telemetry,
  route,
  cacheHit,
  cacheBypassed,
  cacheSimilarity,
  verificationScore,
  isStreaming,
}: TelemetryBarProps) {
  const activeRoute = telemetry?.route ?? route;
  const isHit = telemetry?.cache_hit ?? cacheHit;
  const isBypassed = !isHit && cacheBypassed;
  const sim = telemetry?.cache_similarity ?? cacheSimilarity;
  const faith = telemetry?.faithfulness_score ?? verificationScore;

  return (
    <div className="grid grid-cols-2 gap-2 sm:grid-cols-3 lg:grid-cols-6 font-mono text-[11px]">
      <div className="rounded border border-border bg-surface/90 px-2.5 py-2">
        <div className="flex items-center gap-1 text-[10px] uppercase tracking-wider text-slate-500">
          <Clock className="h-3 w-3" /> Total
        </div>
        <div className="mt-0.5 text-slate-100">
          {telemetry ? fmtMs(telemetry.total_latency_ms) : isStreaming ? "streaming…" : "—"}
        </div>
        {telemetry && (
          <div className="mt-0.5 text-[9px] text-slate-500">
            R:{fmtMs(telemetry.retrieval_latency_ms)} · X:{fmtMs(telemetry.rerank_latency_ms)} · L:{fmtMs(telemetry.llm_latency_ms)}
          </div>
        )}
      </div>

      <div className="rounded border border-border bg-surface/90 px-2.5 py-2">
        <div className="flex items-center gap-1 text-[10px] uppercase tracking-wider text-slate-500">
          <GitBranch className="h-3 w-3" /> Route / Hops
        </div>
        <div className="mt-0.5 flex items-center gap-1.5 text-slate-100">
          <span className="uppercase">{activeRoute ?? "—"}</span>
          {telemetry && (
            <span className="text-cyan-300">{telemetry.hops_executed}h</span>
          )}
        </div>
        {telemetry && (
          <div className="mt-0.5 flex items-center gap-1 text-[9px] text-slate-500">
            <RefreshCw className="h-2.5 w-2.5" /> {telemetry.rewrites_executed} rewrite(s)
          </div>
        )}
      </div>

      <div className="rounded border border-border bg-surface/90 px-2.5 py-2">
        <div className="flex items-center gap-1 text-[10px] uppercase tracking-wider text-slate-500">
          <Database className="h-3 w-3" /> Cache
        </div>
        <div
          className={`mt-0.5 font-semibold ${
            isHit
              ? "text-emerald-300"
              : isBypassed
                ? "text-amber-300"
                : "text-slate-300"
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
        {sim !== null && (
          <div className="mt-0.5 text-[9px] text-slate-500">
            cos={sim.toFixed(3)}
          </div>
        )}
      </div>

      <div className="rounded border border-border bg-surface/90 px-2.5 py-2">
        <div className="flex items-center gap-1 text-[10px] uppercase tracking-wider text-slate-500">
          <Cpu className="h-3 w-3" /> Tokens
        </div>
        <div className="mt-0.5 text-slate-100">
          {telemetry ? telemetry.total_tokens.toLocaleString() : "—"}
        </div>
        {telemetry && (
          <div className="mt-0.5 text-[9px] text-slate-500">
            in:{telemetry.prompt_tokens} · out:{telemetry.completion_tokens}
          </div>
        )}
      </div>

      <div className="rounded border border-border bg-surface/90 px-2.5 py-2">
        <div className="flex items-center gap-1 text-[10px] uppercase tracking-wider text-slate-500">
          <ShieldCheck className="h-3 w-3" /> Verifier
        </div>
        <div
          className={`mt-0.5 font-semibold ${
            faith === null
              ? "text-slate-400"
              : faith >= 0.75
                ? "text-emerald-300"
                : "text-amber-300"
          }`}
        >
          {faith !== null ? `${(faith * 100).toFixed(0)}%` : "—"}
        </div>
        {telemetry?.mode === "naive" && (
          <div className="mt-0.5 text-[9px] text-slate-500">skipped (naive)</div>
        )}
      </div>

      <div className="rounded border border-border bg-surface/90 px-2.5 py-2">
        <div className="text-[10px] uppercase tracking-wider text-slate-500">
          Active Model
        </div>
        <div
          className="mt-0.5 truncate text-slate-100"
          title={telemetry?.active_model ?? undefined}
        >
          {telemetry?.active_model ? telemetry.active_model.split("/").pop() : "—"}
        </div>
        {telemetry?.active_provider && (
          <div
            className={`mt-0.5 text-[9px] uppercase ${
              telemetry.failover_occurred ? "text-amber-300" : "text-slate-500"
            }`}
          >
            {telemetry.active_provider}
            {telemetry.failover_occurred ? " · failover" : ""}
          </div>
        )}
      </div>
    </div>
  );
}
