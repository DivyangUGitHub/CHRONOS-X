import { useMemo } from "react";
import type { ForecastRow, HistoryPoint } from "../api/client";
import { fmt } from "../lib/decision";
import { axisStyle, Chart, tooltipStyle, useTokens } from "./Chart";

interface Props {
  model: string;
  history: HistoryPoint[];
  rows: ForecastRow[];
  unit: string;
  origin: string;
  yMax: number;
}

/** Observed history (solid) + forecast median (dashed) with P10–P90 and P05–P95 bands. */
export function ForecastFan({ model, history, rows, unit, origin, yMax }: Props) {
  const t = useTokens();
  const option = useMemo(() => {
    const q = (r: ForecastRow, k: string) => r.q[k];
    const band = (lo: string, hi: string, color: string, stack: string) => [
      {
        type: "line",
        stack,
        data: rows.map((r) => [r.target_date, q(r, lo)]),
        lineStyle: { opacity: 0 },
        symbol: "none",
        silent: true,
        tooltip: { show: false },
      },
      {
        type: "line",
        stack,
        data: rows.map((r) => [r.target_date, q(r, hi) - q(r, lo)]),
        lineStyle: { opacity: 0 },
        areaStyle: { color, opacity: 1 },
        symbol: "none",
        silent: true,
        tooltip: { show: false },
      },
    ];
    const byDate = new Map(rows.map((r) => [r.target_date, r]));
    const obs = new Map(history.map((h) => [h.period, h]));
    return {
      grid: { left: 48, right: 16, top: 16, bottom: 28 },
      xAxis: { type: "time", ...axisStyle(t), splitLine: { show: false } },
      yAxis: { type: "value", min: 0, max: yMax, name: unit, ...axisStyle(t) },
      tooltip: {
        trigger: "axis",
        ...tooltipStyle(t),
        formatter: (ps: { axisValue: number }[]) => {
          const d = new Date(ps[0].axisValue).toISOString().slice(0, 10);
          const r = byDate.get(d);
          const h = obs.get(d);
          const lines = [`<b>${d}</b>`];
          if (h)
            lines.push(`Observed ${fmt(h.value, 0)} ${unit}${h.censored ? " (sold out: lower bound)" : ""}`);
          if (r)
            lines.push(
              `Lead ${r.lead} · P50 ${fmt(r.q["0.5"], 0)}`,
              `P10–P90 ${fmt(r.q["0.1"], 0)}–${fmt(r.q["0.9"], 0)}`,
              `P05–P95 ${fmt(r.q["0.05"], 0)}–${fmt(r.q["0.95"], 0)}`,
            );
          return lines.join("<br/>");
        },
      },
      series: [
        ...band("0.05", "0.95", t.bandOuter, "outer"),
        ...band("0.1", "0.9", t.band, "inner"),
        {
          name: "Observed",
          type: "line",
          data: history.map((h) => [h.period, h.value]),
          lineStyle: { color: t.observed, width: 2.5 },
          itemStyle: { color: t.observed },
          symbol: (_: unknown, p: { dataIndex: number }) =>
            history[p.dataIndex]?.censored ? "triangle" : "none",
          symbolSize: 8,
          markLine: {
            silent: true,
            symbol: "none",
            label: { formatter: "origin", color: t.ink3, fontSize: 11, position: "insideEndTop" },
            lineStyle: { color: t.ink3, type: "dotted", width: 1 },
            data: [{ xAxis: origin }],
          },
        },
        {
          name: "Forecast P50",
          type: "line",
          data: rows.map((r) => [r.target_date, q(r, "0.5")]),
          lineStyle: { color: t.forecast, width: 2.5, type: "dashed" },
          itemStyle: { color: t.forecast },
          symbol: "circle",
          symbolSize: 6,
        },
      ],
    };
  }, [t, history, rows, unit, origin, yMax]);

  const last = rows[rows.length - 1];
  const label =
    `${model}: forecast from ${origin} for ${rows.length} days. ` +
    (last
      ? `Final day median ${fmt(last.q["0.5"], 0)} ${unit}, 80% interval ${fmt(last.q["0.1"], 0)} to ${fmt(last.q["0.9"], 0)}.`
      : "");
  return <Chart option={option} label={label} height={280} />;
}
