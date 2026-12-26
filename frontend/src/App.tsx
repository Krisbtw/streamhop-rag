import { useCallback, useEffect, useState } from "react";
import { AnswerPanel } from "./components/AnswerPanel";
import { BenchmarksView } from "./components/BenchmarksView";
import { ExecutionTrace } from "./components/ExecutionTrace";
import { HeaderBar, type AppTab } from "./components/HeaderBar";
import { LiveDocsView } from "./components/LiveDocsView";
import { QueryBar } from "./components/QueryBar";
import { TelemetryBar } from "./components/TelemetryBar";
import { useStreamQuery } from "./hooks/useStreamQuery";
import type { QueryMode, SystemHealth } from "./types/trace";

export default function App() {
  const [activeTab, setActiveTab] = useState<AppTab>("workbench");
  const [health, setHealth] = useState<SystemHealth | null>(null);
  const [healthError, setHealthError] = useState<string | null>(null);
  const [isPolling, setIsPolling] = useState(false);

  const [query, setQuery] = useState("");
  const [mode, setMode] = useState<QueryMode>("agentic");
  const [bypassCache, setBypassCache] = useState(false);
  const [simulateFailover, setSimulateFailover] = useState(false);
  const [activeCitationIndex, setActiveCitationIndex] = useState<number | null>(null);

  const { state, runQuery, cancelQuery } = useStreamQuery();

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
    <div className="min-h-screen bg-canvas text-slate-100 telemetry-grid">
      <HeaderBar
        activeTab={activeTab}
        onTabChange={setActiveTab}
        health={health}
        healthError={healthError}
        isPolling={isPolling}
        onRefresh={() => void fetchHealth()}
      />

      <main className="mx-auto max-w-[1440px] px-4 py-5 sm:px-6">
        {activeTab === "workbench" && (
          <div className="flex flex-col gap-4">
            <QueryBar
              query={query}
              onQueryChange={setQuery}
              mode={mode}
              onModeChange={setMode}
              bypassCache={bypassCache}
              onBypassCacheChange={setBypassCache}
              simulateFailover={simulateFailover}
              onSimulateFailoverChange={setSimulateFailover}
              isStreaming={state.isStreaming}
              chaosEnabled={health?.chaos_testing_enabled ?? true}
              onSubmit={handleRun}
              onCancel={cancelQuery}
            />

            <TelemetryBar
              telemetry={state.telemetry}
              route={state.route}
              cacheHit={state.cacheHit}
              cacheBypassed={state.cacheBypassed}
              cacheSimilarity={state.cacheSimilarity}
              verificationScore={state.verificationScore}
              isStreaming={state.isStreaming}
            />

            <div className="grid gap-4 lg:grid-cols-12">
              <div className="lg:col-span-7">
                <AnswerPanel
                  answer={state.streamedAnswer}
                  citations={state.citations}
                  failovers={state.failovers}
                  error={state.error}
                  isStreaming={state.isStreaming}
                  cancelled={state.cancelled}
                  requestId={state.requestId}
                  activeCitationIndex={activeCitationIndex}
                  onSelectCitation={setActiveCitationIndex}
                />
              </div>

              <div className="lg:col-span-5">
                <ExecutionTrace
                  events={state.events}
                  isStreaming={state.isStreaming}
                />
              </div>
            </div>
          </div>
        )}

        {activeTab === "docs" && (
          <LiveDocsView onIndexUpdated={() => void fetchHealth()} />
        )}

        {activeTab === "benchmarks" && <BenchmarksView />}
      </main>
    </div>
  );
}
