import { useMemo } from "react";
import type { Analysis } from "../api/client";
import { money } from "../lib/decision";
import { axisStyle, Chart, tooltipStyle, useTokens } from "./Chart";

/** Expected loss (y) by preparation quantity (x), with the recommendation, median and capacity marked. */
export function CostCurve({ a, capacity, unit }: { a: Analysis; capacity: number | null; unit: string }) {
  const t = useTokens();
  const option = useMemo(() => {
    const [lo, hi] = [a.distribution.values[0], a.distribution.values[a.distribution.values.length - 1]];
    const xmin = Math.max(0, Math.floor(lo * 0.6));
    const xmax = Math.ceil(Math.max(hi * 1.25, capacity ?? 0, a.chosen_qty + 5));
    const data = a.curve.filter(([q]) => q >= xmin && q <= xmax);
    const median = a.alternatives.find((x) => x.policy === "median_forecast")?.qty;
    const v = (x: number, name: string, color: string, type = "solid") => ({
      xAxis: x,
      name,
      lineStyle: { color, type, width: color === t.decision ? 2.5 : 1.5 },
      label: { formatter: `${name} ${x}`, color: t.ink2, fontSize: 11, position: "insideEndTop" },
    });
    const marks = [v(a.recommended_qty, "recommended", t.decision)];
    if (median !== undefined && median !== a.recommended_qty)
      marks.push(v(median, "median", t.ink3, "dashed"));
    if (a.chosen_qty !== a.recommended_qty) marks.push(v(a.chosen_qty, "chosen", t.ink, "dotted"));
    if (capacity != null) marks.push(v(capacity, "capacity", t.warn, "dashed"));
    return {
      grid: { left: 64, right: 16, top: 24, bottom: 36 },
      xAxis: {
        type: "value",
        min: xmin,
        max: xmax,
        name: `prepared (${unit})`,
        nameLocation: "middle",
        nameGap: 24,
        ...axisStyle(t),
      },
      yAxis: {
        type: "value",
        name: "expected loss",
        ...axisStyle(t),
        axisLabel: { ...axisStyle(t).axisLabel, formatter: (x: number) => money(x) },
      },
      tooltip: {
        trigger: "axis",
        ...tooltipStyle(t),
        formatter: (ps: { data: [number, number] }[]) =>
          `Prepare <b>${ps[0].data[0]}</b> ${unit}<br/>Expected loss ${money(ps[0].data[1])}`,
      },
      series: [
        {
          type: "line",
          data,
          symbol: "none",
          lineStyle: { color: t.forecast, width: 2 },
          markArea:
            capacity != null && capacity < xmax
              ? {
                  silent: true,
                  itemStyle: { color: t.warn, opacity: 0.08 },
                  data: [[{ xAxis: capacity }, { xAxis: xmax }]],
                }
              : undefined,
          markLine: { silent: true, symbol: "none", data: marks },
        },
      ],
    };
  }, [a, capacity, unit, t]);
  return (
    <Chart
      option={option}
      height={300}
      label={`Expected loss by quantity. Minimum at ${a.recommended_qty} ${unit} with expected loss ${money(a.expected_loss)}.`}
    />
  );
}
