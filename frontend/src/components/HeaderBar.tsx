import {
  Activity,
  BarChart3,
  Database,
  FileCode2,
  RefreshCw,
  ShieldAlert,
  ShieldCheck,
  Terminal,
} from "lucide-react";
import type { CircuitBreakerStatus, SystemHealth } from "../types/trace";

export type AppTab = "workbench" | "docs" | "benchmarks";

interface HeaderBarProps {
  activeTab: AppTab;
  onTabChange: (tab: AppTab) => void;
  health: SystemHealth | null;
  healthError: string | null;
  isPolling: boolean;
  onRefresh: () => void;
}

function shortModel(model: string | undefined): string {
  if (!model) return "n/a";
  const parts = model.split("/");
  return parts[parts.length - 1];
}

function breakerTone(cb: CircuitBreakerStatus | undefined): string {
  if (!cb) return "border-slate-700 bg-slate-900/70 text-slate-400";
  if (cb.state === "closed") return "border-emerald-500/30 bg-emerald-500/10 text-emerald-300";
  if (cb.state === "half_open") return "border-amber-500/40 bg-amber-500/10 text-amber-300";
  return "border-rose-500/40 bg-rose-500/10 text-rose-300";
}

function statusDot(ok: boolean | undefined): string {
  if (ok === undefined) return "bg-slate-500";
  return ok ? "bg-emerald-400 shadow-[0_0_8px_rgba(52,211,153,0.75)]" : "bg-rose-400 shadow-[0_0_8px_rgba(251,113,133,0.75)]";
}

export function HeaderBar({
  activeTab,
  onTabChange,
  health,
  healthError,
  isPolling,
  onRefresh,
}: HeaderBarProps) {
  const pathway = health?.services.pathway;
  const redis = health?.services.redis;
  const primary = health?.services.llm_gateway?.primary;
  const fallback = health?.services.llm_gateway?.fallback;

  const tabs: Array<{ id: AppTab; label: string; icon: typeof Terminal }> = [
    { id: "workbench", label: "Query Workbench", icon: Terminal },
    { id: "docs", label: "Live Knowledge Base", icon: FileCode2 },
    { id: "benchmarks", label: "Benchmarks", icon: BarChart3 },
  ];

  return (
    <header className="sticky top-0 z-30 border-b border-border bg-canvas/95 backdrop-blur-md">
      <div className="mx-auto max-w-[1440px] px-4 sm:px-6">
        <div className="flex flex-wrap items-center justify-between gap-3 py-3">
          {/* Brand */}
          <div className="flex items-center gap-3">
            <div className="flex h-8 w-8 items-center justify-center rounded-md border border-cyan-500/40 bg-cyan-500/10 text-cyan-300">
              <Activity className="h-4 w-4" />
            </div>
            <div>
              <div className="flex items-center gap-2">
                <span className="text-sm font-semibold tracking-tight text-slate-100">
                  StreamHop
                </span>
                <span className="rounded border border-cyan-500/30 bg-cyan-500/10 px-1.5 py-0.5 font-mono text-[10px] font-medium uppercase tracking-wider text-cyan-300">
                  Observability
                </span>
              </div>
              <p className="font-mono text-[11px] text-slate-400">
                Live-streaming multi-hop Agentic RAG engine
              </p>
            </div>
          </div>

          {/* System Health Pills */}
          <div className="flex flex-wrap items-center gap-2 font-mono text-[11px]">
            <div
              className="flex items-center gap-1.5 rounded border border-border bg-surface px-2 py-1 text-slate-300"
              title={healthError ?? "FastAPI backend status"}
            >
              <span className={`h-1.5 w-1.5 rounded-full ${statusDot(health ? health.services.fastapi.status === "ok" : false)}`} />
              <span className="text-slate-400">API</span>
              <span className="text-slate-100">{health ? health.status.toUpperCase() : "OFFLINE"}</span>
            </div>

            <div
              className="flex items-center gap-1.5 rounded border border-border bg-surface px-2 py-1 text-slate-300"
              title={pathway?.index_version ? `index_version: ${pathway.index_version}` : pathway?.error || "Pathway indexer"}
            >
              <span className={`h-1.5 w-1.5 rounded-full ${statusDot(pathway?.status === "ok")}`} />
              <span className="text-slate-400">Pathway</span>
              <span className="text-slate-100">
                {pathway?.status === "ok" ? `${pathway.file_count} docs` : "ERR"}
              </span>
              {pathway?.index_version && (
                <span className="hidden text-slate-500 xl:inline">
                  v:{pathway.index_version}
                </span>
              )}
            </div>

            <div
              className="flex items-center gap-1.5 rounded border border-border bg-surface px-2 py-1 text-slate-300"
              title={redis ? `TTL ${redis.ttl_seconds}s | threshold ${redis.similarity_threshold}` : "Redis semantic cache"}
            >
              <Database className="h-3 w-3 text-slate-400" />
              <span className={`h-1.5 w-1.5 rounded-full ${statusDot(redis?.status === "ok")}`} />
              <span className="text-slate-400">Redis</span>
              <span className="text-slate-100">
                {redis?.status === "ok" ? `${redis.cache_entries}/${redis.max_entries}` : "ERR"}
              </span>
            </div>

            <div
              className={`flex items-center gap-1.5 rounded border px-2 py-1 ${breakerTone(primary)}`}
              title={primary ? `Primary (${primary.model}) — failures: ${primary.consecutive_failures}/${primary.failure_threshold}` : "Primary LLM breaker"}
            >
              {primary?.state === "closed" ? (
                <ShieldCheck className="h-3 w-3" />
              ) : (
                <ShieldAlert className="h-3 w-3" />
              )}
              <span className="opacity-75">PRI</span>
              <span className="hidden sm:inline">{shortModel(primary?.model)}</span>
              <span className="font-semibold uppercase">{primary?.state ?? "n/a"}</span>
            </div>

            <div
              className={`flex items-center gap-1.5 rounded border px-2 py-1 ${breakerTone(fallback)}`}
              title={fallback ? `Fallback (${fallback.model}) — failures: ${fallback.consecutive_failures}/${fallback.failure_threshold}` : "Fallback LLM breaker"}
            >
              {fallback?.state === "closed" ? (
                <ShieldCheck className="h-3 w-3" />
              ) : (
                <ShieldAlert className="h-3 w-3" />
              )}
              <span className="opacity-75">FB</span>
              <span className="hidden sm:inline">{shortModel(fallback?.model)}</span>
              <span className="font-semibold uppercase">{fallback?.state ?? "n/a"}</span>
            </div>

            <button
              type="button"
              onClick={onRefresh}
              className="flex h-7 w-7 items-center justify-center rounded border border-border bg-surface text-slate-400 transition hover:border-cyan-500/40 hover:text-cyan-300"
              title="Refresh system health"
              aria-label="Refresh system health"
            >
              <RefreshCw className={`h-3.5 w-3.5 ${isPolling ? "animate-spin" : ""}`} />
            </button>
          </div>
        </div>

        {/* Navigation Tabs */}
        <nav className="-mb-px flex items-center gap-1 overflow-x-auto" aria-label="Primary tabs">
          {tabs.map((tab) => {
            const Icon = tab.icon;
            const active = activeTab === tab.id;
            return (
              <button
                key={tab.id}
                type="button"
                onClick={() => onTabChange(tab.id)}
                className={`flex items-center gap-2 whitespace-nowrap border-b-2 px-3 py-2 text-xs font-medium transition ${
                  active
                    ? "border-cyan-400 text-cyan-200"
                    : "border-transparent text-slate-400 hover:border-slate-700 hover:text-slate-200"
                }`}
              >
                <Icon className="h-3.5 w-3.5" />
                {tab.label}
              </button>
            );
          })}
        </nav>
      </div>
    </header>
  );
}
