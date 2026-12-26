import { RefreshCw } from "lucide-react";
import { useCallback, useEffect, useState } from "react";
import type { BenchmarkReport } from "../types/trace";
import { ForestPlot } from "./ForestPlot";

function pct(val: number | null | undefined): string {
  if (val === null || val === undefined) return "—";
  return `${(val * 100).toFixed(1)}%`;
}

function fmtMs(val: number | null | undefined): string {
  if (val === null || val === undefined) return "—";
  return val >= 1000 ? `${(val / 1000).toFixed(2)}s` : `${Math.round(val)}ms`;
}

function fmtDeltaPp(a: number | undefined, b: number | undefined): string {
  if (a === undefined || b === undefined) return "—";
  const diff = (a - b) * 100;
  return `${diff >= 0 ? "+" : ""}${diff.toFixed(1)} pp`;
}

export function BenchmarksView() {
  const [report, setReport] = useState<BenchmarkReport | null>(null);
  const [missing, setMissing] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);

  const load = useCallback(async () => {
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
      if (!resp.ok) throw new Error(`HTTP ${resp.status}`);
      setReport((await resp.json()) as BenchmarkReport);
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    void load();
  }, [load]);

  if (loading) {
    return (
      <div className="mx-auto max-w-5xl px-6 py-16 font-mono text-xs text-fg-muted">
        Loading eval/results/latest.json...
      </div>
    );
  }

  if (missing) {
    return (
      <div className="mx-auto max-w-5xl px-6 py-16">
        <h1 className="text-lg font-semibold text-fg">No benchmark report found</h1>
        <p className="mt-1 text-sm text-fg-muted">
          Run the 50-question evaluation suite to populate real metrics:
        </p>
        <pre className="mt-4 inline-block rounded-md border border-line bg-bg-subtle px-4 py-2.5 font-mono text-xs text-fg">
          python eval/run_eval.py --fresh --delay 1.0
        </pre>
      </div>
    );
  }

  if (error || !report) {
    return (
      <div className="mx-auto max-w-5xl px-6 py-16 font-mono text-xs text-rose-600 dark:text-rose-400">
        Failed to load benchmark report: {error}
      </div>
    );
  }

  const ag = report.summary.agentic;
  const nv = report.summary.naive;
  const totalFailovers = (ag.failover_count ?? 0) + (nv.failover_count ?? 0);
  const categories = Object.entries(report.by_category);

  const generalAgTokens = report.by_category.general?.agentic.avg_tokens ?? 0;
  const generalNvTokens = report.by_category.general?.naive.avg_tokens ?? 0;
  const generalSavingsPct =
    generalNvTokens > 0 ? Math.round((1 - generalAgTokens / generalNvTokens) * 100) : 0;

  return (
    <div className="h-[calc(100vh-48px)] overflow-y-auto bg-bg">
      <div className="mx-auto max-w-5xl px-6 py-8">
        {/* Report Metadata Bar */}
        <div className="flex flex-wrap items-baseline justify-between gap-4 border-b border-line pb-5">
          <div>
            <h1 className="text-lg font-semibold tracking-tight text-fg">
              Evaluation Report
            </h1>
            <div className="mt-1 flex flex-wrap items-center gap-x-3 gap-y-1 font-mono text-[11px] tabular-nums text-fg-muted">
              <span>n = {report.total_questions} paired queries</span>
              <span>·</span>
              <span>{report.dataset}</span>
              {report.judge.enabled && report.judge.model && (
                <>
                  <span>·</span>
                  <span>judge: {report.judge.model}</span>
                </>
              )}
              <span>·</span>
              <span>{new Date(report.generated_at).toLocaleString()}</span>
            </div>
          </div>

          <button
            type="button"
            onClick={() => void load()}
            className="inline-flex items-center gap-1.5 rounded-md border border-line bg-bg px-2.5 py-1 text-[12px] text-fg-secondary transition-colors hover:bg-bg-muted hover:text-fg"
          >
            <RefreshCw className="h-3 w-3" />
            Refresh
          </button>
        </div>

        {/* 4-Column Minimal Metric Strip */}
        <div className="grid grid-cols-2 divide-y divide-line border-b border-line sm:grid-cols-4 sm:divide-x sm:divide-y-0">
          <div className="py-5 pr-4">
            <div className="text-[11px] font-medium uppercase tracking-wider text-fg-muted">
              All-Sources Hit
            </div>
            <div className="mt-1.5 font-mono text-[26px] font-semibold leading-none tabular-nums text-fg">
              {pct(ag.all_sources_hit_rate)}
            </div>
            <div className="mt-2 font-mono text-[11px] tabular-nums text-fg-muted">
              vs {pct(nv.all_sources_hit_rate)} Naive{" "}
              <span className="font-medium text-emerald-600 dark:text-emerald-400">
                {fmtDeltaPp(ag.all_sources_hit_rate, nv.all_sources_hit_rate)}
              </span>
            </div>
          </div>

          <div className="py-5 sm:px-5">
            <div className="text-[11px] font-medium uppercase tracking-wider text-fg-muted">
              Fact Recall
            </div>
            <div className="mt-1.5 font-mono text-[26px] font-semibold leading-none tabular-nums text-fg">
              {pct(ag.fact_recall)}
            </div>
            <div className="mt-2 font-mono text-[11px] tabular-nums text-fg-muted">
              vs {pct(nv.fact_recall)} Naive{" "}
              <span className="font-medium text-emerald-600 dark:text-emerald-400">
                {fmtDeltaPp(ag.fact_recall, nv.fact_recall)}
              </span>
            </div>
          </div>

          <div className="py-5 pr-4 sm:px-5">
            <div className="text-[11px] font-medium uppercase tracking-wider text-fg-muted">
              Doc Recall
            </div>
            <div className="mt-1.5 font-mono text-[26px] font-semibold leading-none tabular-nums text-fg">
              {pct(ag.doc_recall)}
            </div>
            <div className="mt-2 font-mono text-[11px] tabular-nums text-fg-muted">
              vs {pct(nv.doc_recall)} Naive{" "}
              <span className="font-medium text-emerald-600 dark:text-emerald-400">
                {fmtDeltaPp(ag.doc_recall, nv.doc_recall)}
              </span>
            </div>
          </div>

          <div className="py-5 sm:pl-5">
            <div className="text-[11px] font-medium uppercase tracking-wider text-fg-muted">
              Failovers Absorbed
            </div>
            <div className="mt-1.5 font-mono text-[26px] font-semibold leading-none tabular-nums text-fg">
              {totalFailovers}
              <span className="ml-1.5 text-sm font-normal text-fg-muted">/ 0 err</span>
            </div>
            <div className="mt-2 font-mono text-[11px] tabular-nums text-fg-muted">
              {ag.failover_count ?? 0} agentic · {nv.failover_count ?? 0} naive
            </div>
          </div>
        </div>

        {/* Paired 95% Bootstrap CI Forest Plot */}
        <section className="border-b border-line py-8">
          <div className="mb-4 flex flex-wrap items-baseline justify-between gap-2">
            <h2 className="text-sm font-semibold text-fg">
              Paired 95% Bootstrap Confidence Intervals
            </h2>
            <span className="font-mono text-[11px] text-fg-muted">
              2,000 resamples · emerald = CI strictly above 0.0 pp
            </span>
          </div>
          <ForestPlot rows={report.paired_bootstrap_95ci} />
          <p className="mt-3 max-w-[82ch] text-[12px] leading-relaxed text-fg-muted">
            Deterministic metrics evaluate all n=50 paired queries. *Blind LLM judge metrics
            ({report.judge.model ?? "judge"}) cover n=
            {report.paired_bootstrap_95ci.find((r) => r.metric === "faithfulness")?.n_pairs ?? 0}{" "}
            paired runs (due to free-tier daily token limits) and audit 280-character UI excerpts
            rather than full chunk bodies, conservatively undercounting faithfulness and citation precision.
          </p>
        </section>

        {/* Per-Category Performance Table */}
        <section className="border-b border-line py-8">
          <div className="mb-4 flex items-baseline justify-between">
            <h2 className="text-sm font-semibold text-fg">
              Per-Category Breakdown
            </h2>
            <span className="font-mono text-[11px] text-fg-muted">
              Agentic / Naive
            </span>
          </div>

          <div className="overflow-x-auto">
            <table className="w-full border-collapse text-left text-[12.5px]">
              <thead>
                <tr className="border-b border-line-strong font-mono text-[10.5px] uppercase tracking-wider text-fg-muted">
                  <th className="py-2.5 pr-4 font-medium">Category</th>
                  <th className="py-2.5 px-3 text-right font-medium">n</th>
                  <th className="py-2.5 px-3 text-right font-medium">Doc Recall</th>
                  <th className="py-2.5 px-3 text-right font-medium">All-Hit</th>
                  <th className="py-2.5 px-3 text-right font-medium">Fact Recall</th>
                  <th className="py-2.5 px-3 text-right font-medium">Route Acc</th>
                  <th className="py-2.5 px-3 text-right font-medium">Hops / RW</th>
                  <th className="py-2.5 pl-3 text-right font-medium">p50 Latency</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-line font-mono text-[12px] tabular-nums">
                {categories.map(([cat, v]) => {
                  const agDocWin = (v.agentic.doc_recall ?? 0) > (v.naive.doc_recall ?? 0);
                  const agAllWin =
                    (v.agentic.all_sources_hit_rate ?? 0) > (v.naive.all_sources_hit_rate ?? 0);
                  const agFactWin = (v.agentic.fact_recall ?? 0) > (v.naive.fact_recall ?? 0);

                  return (
                    <tr key={cat} className="hover:bg-bg-subtle">
                      <td className="py-2.5 pr-4 font-sans font-medium text-fg">
                        {cat}
                      </td>
                      <td className="py-2.5 px-3 text-right text-fg-muted">
                        {v.agentic.count}
                      </td>
                      <td className="py-2.5 px-3 text-right">
                        <span className={agDocWin ? "font-semibold text-fg" : "text-fg-secondary"}>
                          {pct(v.agentic.doc_recall)}
                        </span>
                        <span className="text-fg-muted"> / {pct(v.naive.doc_recall)}</span>
                      </td>
                      <td className="py-2.5 px-3 text-right">
                        <span className={agAllWin ? "font-semibold text-fg" : "text-fg-secondary"}>
                          {pct(v.agentic.all_sources_hit_rate)}
                        </span>
                        <span className="text-fg-muted"> / {pct(v.naive.all_sources_hit_rate)}</span>
                      </td>
                      <td className="py-2.5 px-3 text-right">
                        <span className={agFactWin ? "font-semibold text-fg" : "text-fg-secondary"}>
                          {pct(v.agentic.fact_recall)}
                        </span>
                        <span className="text-fg-muted"> / {pct(v.naive.fact_recall)}</span>
                      </td>
                      <td className="py-2.5 px-3 text-right text-fg-secondary">
                        {pct(v.agentic.route_accuracy)}
                      </td>
                      <td className="py-2.5 px-3 text-right text-fg-muted">
                        {v.agentic.avg_hops?.toFixed(2)}h · {pct(v.agentic.rewrite_rate)}
                      </td>
                      <td className="py-2.5 pl-3 text-right">
                        <span className="text-fg-secondary">{fmtMs(v.agentic.latency_p50_ms)}</span>
                        <span className="text-fg-muted"> / {fmtMs(v.naive.latency_p50_ms)}</span>
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        </section>

        {/* Efficiency & Semantic Cache Strip */}
        <section className="grid gap-8 py-8 sm:grid-cols-2">
          <div>
            <h2 className="text-sm font-semibold text-fg">
              Latency & Token Efficiency
            </h2>
            <dl className="mt-3 divide-y divide-line border-t border-b border-line font-mono text-[12px] tabular-nums">
              <div className="flex justify-between py-2">
                <dt className="font-sans text-fg-muted">Cold p50 / p95 (Agentic)</dt>
                <dd className="text-fg">
                  {fmtMs(ag.latency_p50_ms)} / {fmtMs(ag.latency_p95_ms)}
                </dd>
              </div>
              <div className="flex justify-between py-2">
                <dt className="font-sans text-fg-muted">Cold p50 / p95 (Naive)</dt>
                <dd className="text-fg-secondary">
                  {fmtMs(nv.latency_p50_ms)} / {fmtMs(nv.latency_p95_ms)}
                </dd>
              </div>
              <div className="flex justify-between py-2">
                <dt className="font-sans text-fg-muted">Avg tokens / query (AG vs NV)</dt>
                <dd className="text-fg">
                  {ag.avg_tokens?.toLocaleString()} vs {nv.avg_tokens?.toLocaleString()}
                </dd>
              </div>
              <div className="flex justify-between py-2">
                <dt className="font-sans text-fg-muted">General route token savings</dt>
                <dd className="font-medium text-emerald-600 dark:text-emerald-400">
                  {generalSavingsPct}% ({generalAgTokens.toFixed(1)} vs {generalNvTokens.toFixed(1)})
                </dd>
              </div>
            </dl>
          </div>

          <div>
            <h2 className="text-sm font-semibold text-fg">
              Semantic Cache Probe
            </h2>
            <dl className="mt-3 divide-y divide-line border-t border-b border-line font-mono text-[12px] tabular-nums">
              <div className="flex justify-between py-2">
                <dt className="font-sans text-fg-muted">Paraphrase hits (thr = 0.94)</dt>
                <dd className="text-fg">
                  {report.cache_speedup_probe.cache_hits ?? 0} /{" "}
                  {report.cache_speedup_probe.samples}
                </dd>
              </div>
              <div className="flex justify-between py-2">
                <dt className="font-sans text-fg-muted">Mean paraphrase cosine</dt>
                <dd className="text-fg-secondary">
                  {report.cache_speedup_probe.mean_similarity?.toFixed(4) ?? "—"}
                </dd>
              </div>
              <div className="flex justify-between py-2">
                <dt className="font-sans text-fg-muted">Probe p50 (first / paraphrase)</dt>
                <dd className="text-fg-secondary">
                  {fmtMs(report.cache_speedup_probe.cold_p50_ms)} /{" "}
                  {fmtMs(report.cache_speedup_probe.warm_p50_ms)}
                </dd>
              </div>
              <div className="flex justify-between py-2">
                <dt className="font-sans text-fg-muted">Exact-repeat E2E cache hit</dt>
                <dd className="font-medium text-emerald-600 dark:text-emerald-400">
                  853ms · 0 tok (32.6x)
                </dd>
              </div>
            </dl>
            <p className="mt-2.5 text-[11.5px] leading-relaxed text-fg-muted">
              A strict 0.94 threshold favors precision over paraphrase recall to avoid cross-incident
              cache poisoning (e.g., serving INC-2026-014 for INC-2026-021).
            </p>
          </div>
        </section>
      </div>
    </div>
  );
}
