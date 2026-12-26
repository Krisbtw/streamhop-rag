import { useCallback, useEffect, useState } from "react";
import { BenchmarksView } from "./components/BenchmarksView";
import { KnowledgeBaseView } from "./components/KnowledgeBaseView";
import { TopBar, type AppTab } from "./components/TopBar";
import { WorkbenchView } from "./components/WorkbenchView";
import { useStreamQuery } from "./hooks/useStreamQuery";
import type { QueryMode, SystemHealth } from "./types/trace";

export default function App() {
  const [activeTab, setActiveTab] = useState<AppTab>("workbench");
  const [isDark, setIsDark] = useState<boolean>(() => {
    try {
      return localStorage.getItem("streamhop-theme") === "dark";
    } catch {
      return false;
    }
  });

  const [health, setHealth] = useState<SystemHealth | null>(null);
  const [healthError, setHealthError] = useState<string | null>(null);
  const [isPolling, setIsPolling] = useState(false);

  const [query, setQuery] = useState("");
  const [mode, setMode] = useState<QueryMode>("agentic");
  const [bypassCache, setBypassCache] = useState(false);
  const [simulateFailover, setSimulateFailover] = useState(false);
  const [activeCitationIndex, setActiveCitationIndex] = useState<number | null>(null);

  const { state, runQuery, cancelQuery } = useStreamQuery();

  useEffect(() => {
    const root = document.documentElement;
    if (isDark) {
      root.classList.add("dark");
    } else {
      root.classList.remove("dark");
    }
    try {
      localStorage.setItem("streamhop-theme", isDark ? "dark" : "light");
    } catch {
      // ignore storage errors
    }
  }, [isDark]);

  const fetchHealth = useCallback(async () => {
    setIsPolling(true);
    try {
      const resp = await fetch("/api/v1/system/health");
      if (!resp.ok) throw new Error(`HTTP ${resp.status}`);
      const data = (await resp.json()) as SystemHealth;
      setHealth(data);
      setHealthError(null);
    } catch (err) {
      setHealthError(err instanceof Error ? err.message : String(err));
    } finally {
      setIsPolling(false);
    }
  }, []);

  useEffect(() => {
    void fetchHealth();
    const timer = window.setInterval(() => {
      void fetchHealth();
    }, 10000);
    return () => window.clearInterval(timer);
  }, [fetchHealth]);

  const handleRun = useCallback(() => {
    if (!query.trim()) return;
    setActiveCitationIndex(null);
    void runQuery({
      query: query.trim(),
      mode,
      bypass_cache: bypassCache,
      simulate_primary_failure: simulateFailover,
    }).finally(() => {
      void fetchHealth();
    });
  }, [query, mode, bypassCache, simulateFailover, runQuery, fetchHealth]);

  return (
    <div className="flex min-h-screen flex-col bg-bg text-fg">
      <TopBar
        activeTab={activeTab}
        onTabChange={setActiveTab}
        health={health}
        healthError={healthError}
        isPolling={isPolling}
        isDark={isDark}
        onToggleTheme={() => setIsDark((v) => !v)}
        onRefresh={() => void fetchHealth()}
      />

      <main className="min-h-0 flex-1">
        {activeTab === "workbench" && (
          <WorkbenchView
            query={query}
            onQueryChange={setQuery}
            mode={mode}
            onModeChange={setMode}
            bypassCache={bypassCache}
            onBypassCacheChange={setBypassCache}
            simulateFailover={simulateFailover}
            onSimulateFailoverChange={setSimulateFailover}
            chaosEnabled={health?.chaos_testing_enabled ?? true}
            activeCitationIndex={activeCitationIndex}
            onSelectCitation={setActiveCitationIndex}
            streamState={state}
            onSubmit={handleRun}
            onCancel={cancelQuery}
          />
        )}

        {activeTab === "docs" && (
          <KnowledgeBaseView onIndexUpdated={() => void fetchHealth()} />
        )}

        {activeTab === "benchmarks" && <BenchmarksView />}
      </main>
    </div>
  );
}
