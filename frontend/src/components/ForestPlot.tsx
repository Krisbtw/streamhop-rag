import type { PairedDeltaCI } from "../types/trace";

interface ForestPlotProps {
  rows: PairedDeltaCI[];
}

const DETERMINISTIC_METRICS = new Set([
  "doc_recall",
  "all_sources_hit",
  "fact_recall",
  "citation_validity",
]);

const LABEL_MAP: Record<string, string> = {
  all_sources_hit: "All-Sources Hit Rate",
  fact_recall: "Fact Recall",
  doc_recall: "Doc Recall",
  citation_validity: "Citation Validity",
  citation_precision: "Citation Precision*",
  faithfulness: "Faithfulness*",
  answer_correctness: "Answer Correctness*",
};

export function ForestPlot({ rows }: ForestPlotProps) {
  const minPp = -15;
  const maxPp = 25;
  const span = maxPp - minPp;

  const plotX = 195;
  const plotWidth = 370;
  const labelRightX = plotX + plotWidth + 16;
  const svgWidth = 760;
  const rowHeight = 36;
  const topPad = 28;

  const ordered = [
    ...rows.filter((r) => DETERMINISTIC_METRICS.has(r.metric)),
    ...rows.filter((r) => !DETERMINISTIC_METRICS.has(r.metric)),
  ];

  const svgHeight = topPad + ordered.length * rowHeight + 34;

  const xScale = (pp: number) =>
    plotX + ((Math.max(minPp, Math.min(maxPp, pp)) - minPp) / span) * plotWidth;

  const ticks = [-10, 0, 10, 20];
  const zeroX = xScale(0);

  return (
    <div className="w-full overflow-x-auto">
      <svg
        viewBox={`0 0 ${svgWidth} ${svgHeight}`}
        className="w-full min-w-[640px]"
        role="img"
        aria-label="Paired 95 percent bootstrap confidence interval forest plot"
      >
        {/* Vertical Grid Ticks */}
        {ticks.map((tick) => {
          const tx = xScale(tick);
          const isZero = tick === 0;
          return (
            <g key={tick}>
              <line
                x1={tx}
                y1={topPad - 6}
                x2={tx}
                y2={topPad + ordered.length * rowHeight}
                stroke="currentColor"
                className={
                  isZero
                    ? "text-zinc-400 dark:text-zinc-500"
                    : "text-zinc-200 dark:text-zinc-800"
                }
                strokeWidth={isZero ? 1.25 : 1}
                strokeDasharray={isZero ? "4 3" : undefined}
              />
              <text
                x={tx}
                y={topPad + ordered.length * rowHeight + 18}
                textAnchor="middle"
                className="fill-zinc-500 font-mono text-[10px] dark:fill-zinc-400"
              >
                {tick > 0 ? `+${tick}` : tick} pp
              </text>
            </g>
          );
        })}

        {/* Header */}
        <text
          x={0}
          y={14}
          className="fill-zinc-500 font-mono text-[10px] uppercase tracking-wider dark:fill-zinc-400"
        >
          Metric
        </text>
        <text
          x={zeroX}
          y={14}
          textAnchor="middle"
          className="fill-zinc-500 font-mono text-[10px] uppercase tracking-wider dark:fill-zinc-400"
        >
          Agentic - Naive (95% CI)
        </text>
        <text
          x={svgWidth - 4}
          y={14}
          textAnchor="end"
          className="fill-zinc-500 font-mono text-[10px] uppercase tracking-wider dark:fill-zinc-400"
        >
          Delta [low, high]
        </text>

        {/* Data Rows */}
        {ordered.map((row, i) => {
          const cy = topPad + i * rowHeight + rowHeight / 2;
          const isDet = DETERMINISTIC_METRICS.has(row.metric);
          const loX = xScale(row.ci_low * 100);
          const hiX = xScale(row.ci_high * 100);
          const meanX = xScale(row.mean_delta * 100);

          const isFirstJudgeRow =
            !isDet && i > 0 && DETERMINISTIC_METRICS.has(ordered[i - 1].metric);

          const deltaPp = row.mean_delta * 100;
          const loPp = row.ci_low * 100;
          const hiPp = row.ci_high * 100;
          const fmtSigned = (v: number) => `${v >= 0 ? "+" : ""}${v.toFixed(1)}`;

          const strokeColor = row.significant_positive
            ? "#059669"
            : "#71717a";

          return (
            <g key={row.metric}>
              {isFirstJudgeRow && (
                <line
                  x1={0}
                  y1={topPad + i * rowHeight}
                  x2={svgWidth}
                  y2={topPad + i * rowHeight}
                  stroke="currentColor"
                  strokeDasharray="2 3"
                  className="text-zinc-300 dark:text-zinc-700"
                />
              )}

              {/* Subtle Hover-safe baseline */}
              <line
                x1={0}
                y1={topPad + (i + 1) * rowHeight}
                x2={svgWidth}
                y2={topPad + (i + 1) * rowHeight}
                stroke="currentColor"
                className="text-zinc-100 dark:text-zinc-800/70"
              />

              {/* Label + n */}
              <text
                x={0}
                y={cy + 3}
                className="fill-zinc-900 font-sans text-[12px] font-medium dark:fill-zinc-100"
              >
                {LABEL_MAP[row.metric] ?? row.metric}
              </text>
              <text
                x={plotX - 12}
                y={cy + 3}
                textAnchor="end"
                className="fill-zinc-400 font-mono text-[10px] dark:fill-zinc-500"
              >
                n={row.n_pairs}
              </text>

              {/* Whisker bar */}
              <line
                x1={loX}
                y1={cy}
                x2={hiX}
                y2={cy}
                stroke={strokeColor}
                strokeWidth={2}
              />
              {/* End ticks */}
              <line x1={loX} y1={cy - 5} x2={loX} y2={cy + 5} stroke={strokeColor} strokeWidth={1.5} />
              <line x1={hiX} y1={cy - 5} x2={hiX} y2={cy + 5} stroke={strokeColor} strokeWidth={1.5} />

              {/* Mean dot */}
              <circle
                cx={meanX}
                cy={cy}
                r={4.5}
                fill={strokeColor}
                stroke="var(--surface)"
                strokeWidth={1.5}
              />

              {/* Numeric readout */}
              <text
                x={labelRightX}
                y={cy + 3.5}
                className={`font-mono text-[11px] tabular-nums ${
                  row.significant_positive
                    ? "fill-emerald-700 font-medium dark:fill-emerald-400"
                    : "fill-zinc-600 dark:fill-zinc-400"
                }`}
              >
                {fmtSigned(deltaPp)} pp [{fmtSigned(loPp)}, {fmtSigned(hiPp)}]
              </text>
            </g>
          );
        })}
      </svg>
    </div>
  );
}
