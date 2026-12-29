import { useMemo } from "react";
import { fmt } from "../lib/decision";
import { axisStyle, Chart, tooltipStyle, useTokens } from "./Chart";

type Point = [string | number, number | null];
export interface LineSpec {
  name: string;
  data: Point[];
  tone: "observed" | "forecast" | "warn" | "ink3" | "ink";
  dashed?: boolean;
  dots?: "diamond" | "triangle";
}

/** Dates (or numbers) on x, one unit on y. Gaps stay gaps. */
export function LinePlot({
  lines,
  unit,
  label,
  height = 260,
  time = true,
  threshold,
  zoom,
  mark,
}: {
  lines: LineSpec[];
  unit: string;
  label: string;
  height?: number;
  time?: boolean;
  threshold?: { value: number; name: string };
  zoom?: boolean;
  mark?: { at: string; name: string };
}) {
  const t = useTokens();
  const option = useMemo(
    () => ({
      grid: { left: 52, right: 20, top: 24, bottom: 28 },
      xAxis: { type: time ? "time" : "value", ...axisStyle(t), splitLine: { show: false } },
      yAxis: { type: "value", name: unit, scale: true, ...axisStyle(t) },
      dataZoom: zoom ? [{ type: "inside", zoomOnMouseWheel: "ctrl" }] : undefined,
      tooltip: {
        trigger: "axis",
        ...tooltipStyle(t),
        valueFormatter: (v: unknown) => (typeof v === "number" ? fmt(v, 2) : "—"),
      },
      series: lines.map((l, i) => ({
        name: l.name,
        type: "line",
        data: l.data,
        connectNulls: false,
        lineStyle: { color: t[l.tone], width: l.dots ? 0 : 2, type: l.dashed ? "dashed" : "solid" },
        itemStyle: { color: t[l.tone] },
        symbol: l.dots ?? "none",
        symbolSize: 8,
        markLine:
          i === 0 && (threshold || mark)
            ? {
                silent: true,
                symbol: "none",
                label: { color: t.ink3, fontSize: 11, position: "insideEndTop", formatter: "{b}" },
                lineStyle: { color: t.warn, type: "dotted", width: 1.5 },
                data: [
                  ...(threshold ? [{ yAxis: threshold.value, name: threshold.name }] : []),
                  ...(mark ? [{ xAxis: mark.at, name: mark.name }] : []),
                ],
              }
            : undefined,
      })),
    }),
    [t, lines, unit, time, threshold, zoom, mark],
  );
  return (
    <>
      <div className="legend" aria-hidden="true">
        {lines.map((l) => (
          <span key={l.name}>
            {l.dots ? (
              <i className={l.dots} style={{ background: t[l.tone] }} />
            ) : (
              <i style={{ borderColor: t[l.tone], borderTopStyle: l.dashed ? "dashed" : "solid" }} />
            )}
            {l.name}
          </span>
        ))}
      </div>
      <Chart option={option} label={label} height={height} />
    </>
  );
}

/** Correlation by lag with the white-noise bound. */
export function LagPlot({ values, bound, name }: { values: (number | null)[]; bound: number; name: string }) {
  const t = useTokens();
  const option = useMemo(
    () => ({
      grid: { left: 44, right: 12, top: 16, bottom: 36 },
      xAxis: {
        type: "category",
        data: values.map((_, i) => i + 1),
        name: "lag (days)",
        nameLocation: "middle",
        nameGap: 24,
        ...axisStyle(t),
      },
      yAxis: { type: "value", min: -1, max: 1, ...axisStyle(t) },
      tooltip: { trigger: "axis", ...tooltipStyle(t) },
      series: [
        {
          name,
          type: "bar",
          barWidth: 4,
          data: values,
          itemStyle: { color: t.observed },
          markLine: {
            silent: true,
            symbol: "none",
            label: { show: false },
            lineStyle: { color: t.warn, type: "dotted" },
            data: [{ yAxis: bound }, { yAxis: -bound }],
          },
        },
      ],
    }),
    [t, values, bound, name],
  );
  const top = values.map((v, i) => [Math.abs(v ?? 0), i + 1, v] as const).sort((a, b) => b[0] - a[0])[0];
  return (
    <Chart
      option={option}
      height={200}
      label={`${name} for lags 1 to ${values.length}. Strongest at lag ${top?.[1]}: ${fmt(top?.[2], 2)}. Values beyond ±${fmt(bound, 2)} exceed the white-noise bound.`}
    />
  );
}

const DAYS = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"];

/** Weeks across, weekdays down. Shade is demand; glyphs mark missing, revised and sold-out days. */
export function CalendarHeat({
  firstMonday,
  value,
  status,
  unit,
}: {
  firstMonday: string;
  value: (number | null)[][];
  status: number[][];
  unit: string;
}) {
  const all = value.flat().filter((v): v is number => v !== null);
  const [lo, hi] = [Math.min(...all), Math.max(...all)];
  const base = Date.parse(firstMonday);
  const day = (w: number, d: number) => new Date(base + (w * 7 + d) * 864e5).toISOString().slice(0, 10);
  const glyph: Record<number, string> = { 0: "×", 2: "•", 3: "▴" };
  const kind: Record<number, string> = { 0: "missing", 1: "reported", 2: "revised", 3: "sold out" };
  const count = (k: number) => status.flat().filter((s) => s === k).length;
  return (
    <div className="table-wrap" role="region" aria-label="Demand calendar" tabIndex={0}>
      <svg
        role="img"
        aria-label={`Demand calendar, ${value.length} weeks. ${count(0)} missing, ${count(2)} revised and ${count(3)} sold-out days.`}
        width={40 + value.length * 14}
        height={7 * 14 + 22}
        style={{ display: "block" }}
      >
        {DAYS.map((d, i) => (
          <text key={d} x={4} y={i * 14 + 11} className="axis-text">
            {d}
          </text>
        ))}
        {value.map((week, w) =>
          week.map((v, d) => {
            const s = status[w][d];
            if (s === -1) return null;
            return (
              <g key={`${w}-${d}`} transform={`translate(${38 + w * 14} ${d * 14})`}>
                <rect
                  width={13}
                  height={13}
                  fill={v === null ? "transparent" : "var(--observed)"}
                  fillOpacity={v === null ? 1 : 0.08 + (0.62 * (v - lo)) / (hi - lo || 1)}
                  stroke={v === null ? "var(--warn)" : "none"}
                >
                  <title>{`${day(w, d)}: ${v === null ? "no report" : `${v} ${unit}`} (${kind[s]})`}</title>
                </rect>
                {glyph[s] && (
                  <text x={6.5} y={10} textAnchor="middle" className="cell-text" pointerEvents="none">
                    {glyph[s]}
                  </text>
                )}
              </g>
            );
          }),
        )}
        {value.map((_, w) =>
          w % 8 === 0 ? (
            <text key={w} x={38 + w * 14} y={7 * 14 + 14} className="axis-text">
              {day(w, 0).slice(0, 7)}
            </text>
          ) : null,
        )}
      </svg>
    </div>
  );
}

/** Estimates with intervals on one shared scale; zero is always visible. */
export function IntervalPlot({
  rows,
  unit,
}: {
  rows: { name: string; value: number; low: number; high: number }[];
  unit: string;
}) {
  const lo = Math.min(0, ...rows.map((r) => r.low));
  const hi = Math.max(0, ...rows.map((r) => r.high));
  const pad = (hi - lo) * 0.06 || 1;
  const x = (v: number) => `${((v - lo + pad) / (hi - lo + 2 * pad)) * 100}%`;
  return (
    <ul className="intervals">
      {rows.map((r) => (
        <li key={r.name}>
          <span>{r.name}</span>
          <svg height={20} width="100%" aria-hidden="true">
            <line x1={x(0)} x2={x(0)} y1={0} y2={20} stroke="var(--ink-3)" strokeDasharray="2 3" />
            <line x1={x(r.low)} x2={x(r.high)} y1={10} y2={10} stroke="var(--forecast)" strokeWidth={2} />
            <circle cx={x(r.value)} cy={10} r={4} fill="var(--forecast)" />
          </svg>
          <span className="num">
            {fmt(r.value, 1)} [{fmt(r.low, 1)}, {fmt(r.high, 1)}] {unit}
          </span>
        </li>
      ))}
    </ul>
  );
}
