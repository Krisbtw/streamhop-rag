import { Moon, RefreshCw, Sun } from "lucide-react";
import type { CircuitBreakerStatus, SystemHealth } from "../types/trace";

export type AppTab = "workbench" | "docs" | "benchmarks";

interface TopBarProps {
  activeTab: AppTab;
  onTabChange: (tab: AppTab) => void;
  health: SystemHealth | null;
  healthError: string | null;
  isPolling: boolean;
  isDark: boolean;
  onToggleTheme: () => void;
  onRefresh: () => void;
}

function dotColor(ok: boolean | undefined): string {
  if (ok === undefined) return "bg-zinc-400";
  return ok ? "bg-emerald-500" : "bg-rose-500";
}

function breakerDot(cb: CircuitBreakerStatus | undefined): string {
  if (!cb) return "bg-zinc-400";
  if (cb.state === "closed") return "bg-emerald-500";
  if (cb.state === "half_open") return "bg-amber-500";
  return "bg-rose-500";
}

export function TopBar({
  activeTab,
  onTabChange,
  health,
  healthError,
  isPolling,
  isDark,
  onToggleTheme,
  onRefresh,
}: TopBarProps) {
  const pathway = health?.services.pathway;
  const redis = health?.services.redis;
  const primary = health?.services.llm_gateway?.primary;
  const fallback = health?.services.llm_gateway?.fallback;

  const tabs: Array<{ id: AppTab; label: string }> = [
    { id: "workbench", label: "Workbench" },
    { id: "docs", label: "Knowledge Base" },
    { id: "benchmarks", label: "Benchmarks" },
  ];

  return (
    <header className="sticky top-0 z-30 flex h-12 shrink-0 items-center justify-between gap-4 border-b border-zinc-300/90 bg-surface px-4 dark:border-zinc-800">
      {/* Left: Brand + Flat Underline Tabs */}
      <div className="flex h-full min-w-0 items-center gap-6">
        <div className="flex shrink-0 items-center gap-2">
          <svg
            width="18"
            height="18"
            viewBox="0 0 20 20"
            fill="none"
            className="shrink-0 text-fg"
            aria-hidden="true"
          >
            <path
              d="M2.5 13.5C5.5 13.5 6.5 6.5 10 6.5C13.5 6.5 14.5 13.5 17.5 13.5"
              stroke="currentColor"
              strokeWidth="1.75"
              strokeLinecap="round"
            />
            <circle cx="2.5" cy="13.5" r="2" fill="currentColor" />
            <circle cx="10" cy="6.5" r="2" fill="#2563eb" />
            <circle cx="17.5" cy="13.5" r="2" fill="currentColor" />
          </svg>
          <span className="text-[13px] font-semibold tracking-tight text-fg">
            StreamHop
          </span>
        </div>

        <nav className="flex h-full items-center gap-1" aria-label="Primary navigation">
          {tabs.map((tab) => {
            const active = activeTab === tab.id;
            return (
              <button
                key={tab.id}
                type="button"
                onClick={() => onTabChange(tab.id)}
                className={`relative flex h-full items-center whitespace-nowrap px-2.5 text-[13px] font-medium transition-colors ${
                  active
                    ? "text-fg"
                    : "text-fg-muted hover:text-fg"
                }`}
              >
                {tab.label}
                {active && (
                  <span className="absolute inset-x-1.5 bottom-0 h-[2px] bg-blue-600 dark:bg-blue-500" />
                )}
              </button>
            );
          })}
        </nav>
      </div>

      {/* Right: Quiet Status Indicators + Controls */}
      <div className="flex shrink-0 items-center gap-3 font-mono text-[11px] tabular-nums text-fg-muted">
        <div className="hidden items-center gap-3 md:flex">
          <span
            className="flex items-center gap-1.5"
            title={healthError ?? `Backend status: ${health?.status ?? "offline"}`}
          >
            <span className={`h-1.5 w-1.5 rounded-full ${dotColor(health ? health.status === "ok" : false)}`} />
            <span className="text-fg-secondary">API</span>
          </span>

          <span
            className="flex items-center gap-1.5"
            title={
              pathway?.index_version
                ? `Pathway index_version: ${pathway.index_version}`
                : pathway?.error || "Pathway indexer"
            }
          >
            <span className={`h-1.5 w-1.5 rounded-full ${dotColor(pathway?.status === "ok")}`} />
            <span className="text-fg-secondary">Pathway</span>
            <span>{pathway?.status === "ok" ? `${pathway.file_count}` : "err"}</span>
          </span>

          <span
            className="flex items-center gap-1.5"
            title={
              redis
                ? `Redis LRU cache: ${redis.cache_entries}/${redis.max_entries} (TTL ${redis.ttl_seconds}s, cos>=${redis.similarity_threshold})`
                : "Redis cache"
            }
          >
            <span className={`h-1.5 w-1.5 rounded-full ${dotColor(redis?.status === "ok")}`} />
            <span className="text-fg-secondary">Redis</span>
            <span>{redis?.status === "ok" ? `${redis.cache_entries}` : "err"}</span>
          </span>

          <span className="h-3.5 w-px bg-line" />

          <span
            className="flex items-center gap-1.5"
            title={
              primary
                ? `Primary: ${primary.model} | state: ${primary.state} | failures: ${primary.consecutive_failures}/${primary.failure_threshold}`
                : "Primary LLM circuit breaker"
            }
          >
            <span className={`h-1.5 w-1.5 rounded-full ${breakerDot(primary)}`} />
            <span className="text-fg-secondary">PRI</span>
            <span className="hidden xl:inline">{primary?.state ?? "n/a"}</span>
          </span>

          <span
            className="flex items-center gap-1.5"
            title={
              fallback
                ? `Fallback: ${fallback.model} | state: ${fallback.state} | failures: ${fallback.consecutive_failures}/${fallback.failure_threshold}`
                : "Fallback LLM circuit breaker"
            }
          >
            <span className={`h-1.5 w-1.5 rounded-full ${breakerDot(fallback)}`} />
            <span className="text-fg-secondary">FB</span>
            <span className="hidden xl:inline">{fallback?.state ?? "n/a"}</span>
          </span>
        </div>

        <span className="hidden h-3.5 w-px bg-line md:inline-block" />

        <div className="flex items-center gap-1">
          <button
            type="button"
            onClick={onRefresh}
            className="flex h-7 w-7 items-center justify-center rounded-md text-fg-muted transition-colors hover:bg-bg-muted hover:text-fg"
            title="Refresh system health"
            aria-label="Refresh system health"
          >
            <RefreshCw className={`h-3.5 w-3.5 ${isPolling ? "animate-spin" : ""}`} />
          </button>

          <button
            type="button"
            onClick={onToggleTheme}
            className="flex h-7 w-7 items-center justify-center rounded-md text-fg-muted transition-colors hover:bg-bg-muted hover:text-fg"
            title={isDark ? "Switch to light mode" : "Switch to dark mode"}
            aria-label={isDark ? "Switch to light mode" : "Switch to dark mode"}
          >
            {isDark ? <Sun className="h-3.5 w-3.5" /> : <Moon className="h-3.5 w-3.5" />}
          </button>
        </div>
      </div>
    </header>
  );
}
