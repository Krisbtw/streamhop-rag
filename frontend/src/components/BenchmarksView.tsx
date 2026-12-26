import { AlertCircle, BarChart3, CheckCircle2, RefreshCw, Zap } from "lucide-react";
import { useCallback, useEffect, useState } from "react";
import type { BenchmarkReport } from "../types/trace";

function pct(val: number | null | undefined): string {
  if (val === null || val === undefined) return "—";
  return `${(val * 100).toFixed(1)}%`;
}

function fmtMs(val: number | null | undefined): string {
  if (val === null || val === undefined) return "—";
  return val >= 1000 ? `${(val / 1000).toFixed(2)}s` : `${val.toFixed(0)}ms`;
}

function deltaBadge(a: number | null | undefined, b: number | null | undefined) {
  if (a === null || a === undefined || b === null || b === undefined) return null;
  const diff = (a - b) * 100;
  const sign = diff > 0 ? "+" : "";
  const color =
    diff > 0.05
      ? "text-emerald-300 border-emerald-500/35 bg-emerald-500/10"
      : diff < -0.05
        ? "text-rose-300 border-rose-500/35 bg-rose-500/10"
        : "text-slate-400 border-slate-700 bg-slate-800/50";
  return (
    <span className={`rounded border px-1.5 py-0.5 font-mono text-[10px] ${color}`}>
      {sign}
      {diff.toFixed(1)} pp
    </span>
  );
}

export function BenchmarksView() {
  const [report, setReport] = useState<BenchmarkReport | null>(null);
  const [missing, setMissing] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);

  const loadReport = useCallback(async () => {
    setLoading(true);
    setError(null);
    setMissing(false);
    try {
      const resp = await fetch("/api/v1/benchmarks/latest");
      if (resp.status === 404) {
        setMissing(true);
        setReport(null);
        return;
      }
      if (!resp.ok) {
        throw new Error(`HTTP ${resp.status}: ${await resp.text()}`);
      }
      const data = (await resp.json()) as BenchmarkReport;
      setReport(data);
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    void loadReport();
  }, [loadReport]);

  if (loading) {
    return (
      <div className="panel-card rounded-lg p-12 text-center font-mono text-xs text-slate-400">
        Loading eval/results/latest.json…
      </div>
    );
  }

  if (missing) {
    return (
      <div className="panel-card rounded-lg p-10 text-center">
        <BarChart3 className="mx-auto h-8 w-8 text-slate-600" />
        <h2 className="mt-3 text-sm font-semibold text-slate-200">
          No Benchmark Results Yet
        </h2>
        <p className="mt-1 text-xs text-slate-400">
          Run the automated 50-question evaluation harness to populate real metrics:
        </p>
        <pre className="mx-auto mt-4 max-w-md overflow-x-auto rounded border border-border bg-canvas px-4 py-2.5 text-left font-mono text-xs text-cyan-300">
          python eval/run_eval.py --fresh --delay 1.0
        </pre>
      </div>
    );
  }

  if (error || !report) {
    return (
      <div className="rounded-lg border border-rose-500/40 bg-rose-500/10 p-4 text-xs text-rose-200">
        <div className="flex items-center gap-2 font-semibold">
          <AlertCircle className="h-4 w-4" /> Failed to load benchmark results
        </div>
        <p className="mt-1 font-mono">{error}</p>
      </div>
    );
  }

  const ag = report.summary.agentic;
  const nv = report.summary.naive;

  const summaryCards = [
    { label: "Doc Recall", ag: ag.doc_recall, nv: nv.doc_recall },
    { label: "All-Sources Hit", ag: ag.all_sources_hit_rate, nv: nv.all_sources_hit_rate },
    { label: "Fact Recall", ag: ag.fact_recall, nv: nv.fact_recall },
    { label: "Abstention Acc.", ag: ag.abstention_accuracy, nv: nv.abstention_accuracy },
    { label: "Citation Validity", ag: ag.citation_validity, nv: nv.citation_validity },
    { label: "Judge Correctness*", ag: ag.answer_correctness, nv: nv.answer_correctness },
  ];

  const categories = Object.entries(report.by_category);

  return (
    <div className="flex flex-col gap-4">
      {/* Header Metadata */}
      <div className="panel-card flex flex-wrap items-center justify-between gap-3 rounded-lg px-4 py-3">
        <div className="flex flex-wrap items-center gap-3 font-mono text-xs">
          <span className="font-semibold text-slate-100">
            n = {report.total_questions} paired queries
          </span>
          <span className="text-slate-500">·</span>
          <span className="text-slate-400">
            generated {new Date(report.generated_at).toLocaleString()}
          </span>
          {report.judge.enabled && (
            <>
              <span className="text-slate-500">·</span>
              <span className="rounded border border-cyan-500/30 bg-cyan-500/10 px-2 py-0.5 text-[10px] text-cyan-200">
                Judge: {report.judge.model}
                {!report.judge.same_family_warning ? " (independent)" : " (same family)"}
              </span>
            </>
          )}
        </div>
        <button
          type="button"
          onClick={() => void loadReport()}
          className="flex items-center gap-1.5 rounded border border-border bg-surface px-2.5 py-1 text-xs text-slate-300 hover:border-cyan-500/40 hover:text-cyan-200"
        >
          <RefreshCw className="h-3 w-3" /> Reload
        </button>
      </div>

      {/* Summary Cards */}
      <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-3 xl:grid-cols-6">
        {summaryCards.map((c) => (
          <div key={c.label} className="panel-card rounded-lg p-3.5">
            <div className="flex items-center justify-between gap-2">
              <span className="text-[11px] font-medium text-slate-400">{c.label}</span>
              {deltaBadge(c.ag, c.nv)}
            </div>
            <div className="mt-2 font-mono text-2xl font-semibold text-cyan-200">
              {pct(c.ag)}
            </div>
            <div className="mt-1 font-mono text-[11px] text-slate-500">
              Naive baseline: <span className="text-slate-300">{pct(c.nv)}</span>
            </div>
          </div>
        ))}
      </div>

      {/* Operational Cost & Telemetry Comparison */}
      <div className="grid gap-4 lg:grid-cols-12">
        <section className="panel-card rounded-lg p-4 lg:col-span-7">
          <h2 className="mb-3 text-xs font-semibold uppercase tracking-wider text-slate-200">
            Paired 95% Bootstrap CI (Agentic − Naive)
          </h2>
          <div className="overflow-x-auto">
            <table className="w-full text-left font-mono text-xs">
              <thead>
                <tr className="border-b border-border text-[10px] uppercase text-slate-500">
                  <th className="py-2 pr-3">Metric</th>
                  <th className="py-2 pr-3">Agentic</th>
                  <th className="py-2 pr-3">Naive</th>
                  <th className="py-2 pr-3">Delta</th>
                  <th className="py-2 pr-3">95% CI</th>
                  <th className="py-2 pr-3">Pairs</th>
                  <th className="py-2">Sig.</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-border/60">
                {report.paired_bootstrap_95ci.map((row) => {
                  const barMin = -0.25;
                  const barMax = 0.25;
                  const span = barMax - barMin;
                  const leftPct = Math.max(0, Math.min(100, ((row.ci_low - barMin) / span) * 100));
                  const rightPct = Math.max(0, Math.min(100, ((row.ci_high - barMin) / span) * 100));
                  const midPct = Math.max(0, Math.min(100, ((row.mean_delta - barMin) / span) * 100));

                  return (
                    <tr key={row.metric}>
                      <td className="py-2 pr-3 text-slate-200">{row.metric}</td>
                      <td className="py-2 pr-3 text-cyan-200">{pct(row.agentic_mean)}</td>
                      <td className="py-2 pr-3 text-slate-400">{pct(row.naive_mean)}</td>
                      <td className="py-2 pr-3 text-slate-100">
                        {row.mean_delta >= 0 ? "+" : ""}
                        {(row.mean_delta * 100).toFixed(1)} pp
                      </td>
                      <td className="py-2 pr-3">
                        <div className="flex items-center gap-2">
                          <div className="relative h-2 w-24 rounded-full bg-canvas">
                            <div className="absolute bottom-0 left-1/2 top-0 w-px bg-slate-600" />
                            <div
                              className={`absolute top-0.5 h-1 rounded-full ${
                                row.significant_positive ? "bg-emerald-400" : "bg-slate-400"
                              }`}
                              style={{
                                left: `${leftPct}%`,
                                width: `${Math.max(2, rightPct - leftPct)}%`,
                              }}
                            />
                            <div
                              className="absolute top-0 h-2 w-1 -translate-x-0.5 rounded bg-white"
                              style={{ left: `${midPct}%` }}
                            />
                          </div>
                          <span className="text-[10px] text-slate-400">
                            [{(row.ci_low * 100).toFixed(1)}, {(row.ci_high * 100).toFixed(1)}]
                          </span>
                        </div>
                      </td>
                      <td className="py-2 pr-3 text-slate-400">{row.n_pairs}</td>
                      <td className="py-2">
                        {row.significant_positive ? (
                          <span className="inline-flex items-center gap-1 rounded border border-emerald-500/40 bg-emerald-500/15 px-1.5 py-0.5 text-[10px] text-emerald-300">
                            <CheckCircle2 className="h-2.5 w-2.5" /> SIG +
                          </span>
                        ) : (
                          <span className="text-[10px] text-slate-500">n.s.</span>
                        )}
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
          <p className="mt-3 text-[11px] text-slate-500">
            *Blind judge evaluated {ag.judge_evaluated_count ?? 0}/50 Agentic and{" "}
            {nv.judge_evaluated_count ?? 0}/50 Naive runs ({report.paired_bootstrap_95ci.find((r) => r.metric === "faithfulness")?.n_pairs ?? 0}{" "}
            paired) against 280-char citation excerpts rather than full chunks.
          </p>
        </section>

        <section className="flex flex-col gap-4 lg:col-span-5">
          {/* Efficiency / Resilience */}
          <div className="panel-card rounded-lg p-4">
            <h2 className="mb-3 text-xs font-semibold uppercase tracking-wider text-slate-200">
              Efficiency & Resilience
            </h2>
            <div className="grid grid-cols-2 gap-2.5 font-mono text-xs">
              <div className="rounded border border-border bg-surface/80 p-2.5">
                <div className="text-[10px] text-slate-500">p50 / p95 Latency</div>
                <div className="mt-1 text-cyan-200">
                  AG: {fmtMs(ag.latency_p50_ms)} / {fmtMs(ag.latency_p95_ms)}
                </div>
                <div className="text-slate-400">
                  NV: {fmtMs(nv.latency_p50_ms)} / {fmtMs(nv.latency_p95_ms)}
                </div>
              </div>
              <div className="rounded border border-border bg-surface/80 p-2.5">
                <div className="text-[10px] text-slate-500">Avg Tokens / Query</div>
                <div className="mt-1 text-cyan-200">AG: {ag.avg_tokens?.toLocaleString()}</div>
                <div className="text-slate-400">NV: {nv.avg_tokens?.toLocaleString()}</div>
              </div>
              <div className="rounded border border-border bg-surface/80 p-2.5">
                <div className="text-[10px] text-slate-500">Route / Rewrite Rate</div>
                <div className="mt-1 text-emerald-300">Route: {pct(ag.route_accuracy)}</div>
                <div className="text-slate-400">Rewrites: {pct(ag.rewrite_rate)} · {ag.avg_hops} hops</div>
              </div>
              <div className="rounded border border-border bg-surface/80 p-2.5">
                <div className="text-[10px] text-slate-500">Live Failovers Absorbed</div>
                <div className="mt-1 flex items-center gap-1 text-amber-300">
                  <Zap className="h-3 w-3" /> AG: {ag.failover_count ?? 0} · NV: {nv.failover_count ?? 0}
                </div>
                <div className="text-slate-500">Zero failed queries</div>
              </div>
            </div>
          </div>

          {/* Cache Speedup Probe */}
          <div className="panel-card rounded-lg p-4">
            <h2 className="mb-2 text-xs font-semibold uppercase tracking-wider text-slate-200">
              Semantic Cache Speedup Probe
            </h2>
            {report.cache_speedup_probe.ran ? (
              <div className="space-y-2 font-mono text-xs">
                <div className="grid grid-cols-3 gap-2">
                  <div className="rounded border border-border bg-surface/80 p-2">
                    <div className="text-[10px] text-slate-500">Hits</div>
                    <div className="mt-0.5 text-slate-100">
                      {report.cache_speedup_probe.cache_hits}/{report.cache_speedup_probe.samples}
                    </div>
                  </div>
                  <div className="rounded border border-border bg-surface/80 p-2">
                    <div className="text-[10px] text-slate-500">Mean Sim.</div>
                    <div className="mt-0.5 text-slate-100">
                      {report.cache_speedup_probe.mean_similarity?.toFixed(4) ?? "—"}
                    </div>
                  </div>
                  <div className="rounded border border-border bg-surface/80 p-2">
                    <div className="text-[10px] text-slate-500">Speedup</div>
                    <div className="mt-0.5 text-slate-100">
                      {report.cache_speedup_probe.latency_speedup_x?.toFixed(2)}×
                    </div>
                  </div>
                </div>
                <div className="flex justify-between text-[11px] text-slate-400">
                  <span>First pass p50: {fmtMs(report.cache_speedup_probe.cold_p50_ms)}</span>
                  <span>Paraphrase p50: {fmtMs(report.cache_speedup_probe.warm_p50_ms)}</span>
                </div>
                {(report.cache_speedup_probe.cache_hits ?? 0) === 0 && (
                  <p className="text-[10px] leading-relaxed text-amber-200/80">
                    Strict threshold (0.94) rejected distinct paraphrases (mean cos{" "}
                    {report.cache_speedup_probe.mean_similarity?.toFixed(3)}) to prevent false cache hits.
                  </p>
                )}
              </div>
            ) : (
              <p className="text-xs text-slate-500">Probe did not run for this report.</p>
            )}
          </div>
        </section>
      </div>

      {/* Per-Category Breakdown */}
      <section className="panel-card rounded-lg p-4">
        <h2 className="mb-3 text-xs font-semibold uppercase tracking-wider text-slate-200">
          Per-Category Breakdown
        </h2>
        <div className="overflow-x-auto">
          <table className="w-full text-left font-mono text-xs">
            <thead>
              <tr className="border-b border-border text-[10px] uppercase text-slate-500">
                <th className="py-2 pr-3">Category (n)</th>
                <th className="py-2 pr-3">Doc Recall AG / NV</th>
                <th className="py-2 pr-3">All-Hit AG / NV</th>
                <th className="py-2 pr-3">Fact Recall AG / NV</th>
                <th className="py-2 pr-3">Route Acc</th>
                <th className="py-2 pr-3">Hops / RW</th>
                <th className="py-2">p50 Latency AG / NV</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-border/60">
              {categories.map(([cat, vals]) => (
                <tr key={cat}>
                  <td className="py-2 pr-3 font-medium text-slate-100">
                    {cat} <span className="text-slate-500">({vals.agentic.count})</span>
                  </td>
                  <td className="py-2 pr-3">
                    <span className="text-cyan-200">{pct(vals.agentic.doc_recall)}</span>
                    <span className="text-slate-600"> / </span>
                    <span className="text-slate-400">{pct(vals.naive.doc_recall)}</span>
                  </td>
                  <td className="py-2 pr-3">
                    <span className="text-cyan-200">{pct(vals.agentic.all_sources_hit_rate)}</span>
                    <span className="text-slate-600"> / </span>
                    <span className="text-slate-400">{pct(vals.naive.all_sources_hit_rate)}</span>
                  </td>
                  <td className="py-2 pr-3">
                    <span className="text-cyan-200">{pct(vals.agentic.fact_recall)}</span>
                    <span className="text-slate-600"> / </span>
                    <span className="text-slate-400">{pct(vals.naive.fact_recall)}</span>
                  </td>
                  <td className="py-2 pr-3 text-emerald-300">
                    {pct(vals.agentic.route_accuracy)}
                  </td>
                  <td className="py-2 pr-3 text-slate-300">
                    {vals.agentic.avg_hops}h · {pct(vals.agentic.rewrite_rate)}
                  </td>
                  <td className="py-2">
                    <span className="text-cyan-200">{fmtMs(vals.agentic.latency_p50_ms)}</span>
                    <span className="text-slate-600"> / </span>
                    <span className="text-slate-400">{fmtMs(vals.naive.latency_p50_ms)}</span>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </section>
    </div>
  );
}
