import { BarChart, LineChart } from "echarts/charts";
import {
  DataZoomInsideComponent,
  GridComponent,
  MarkAreaComponent,
  MarkLineComponent,
  TooltipComponent,
} from "echarts/components";
import { type ECharts, type EChartsCoreOption, init, use as registerECharts } from "echarts/core";
import { SVGRenderer } from "echarts/renderers";
import { useContext, useEffect, useMemo, useRef } from "react";
import { type Theme, ThemeContext } from "./theme";

registerECharts([
  BarChart,
  LineChart,
  DataZoomInsideComponent,
  GridComponent,
  TooltipComponent,
  MarkLineComponent,
  MarkAreaComponent,
  SVGRenderer,
]);

/** Resolved design tokens for chart code (ECharts cannot read CSS variables itself). */
export function useTokens() {
  const theme = useContext(ThemeContext);
  return useMemo(() => readTokens(theme), [theme]);
}

function readTokens(theme: Theme) {
  const css = getComputedStyle(document.documentElement);
  const v = (name: string) => css.getPropertyValue(name).trim();
  return {
    theme,
    ink: v("--ink"),
    ink2: v("--ink-2"),
    ink3: v("--ink-3"),
    rule: v("--rule"),
    paper: v("--paper-raised"),
    observed: v("--observed"),
    forecast: v("--forecast"),
    band: v("--forecast-band"),
    bandOuter: v("--forecast-band-outer"),
    decision: v("--decision"),
    warn: v("--warn"),
    sans: v("--font-sans"),
  };
}
export type Tokens = ReturnType<typeof useTokens>;

export function axisStyle(t: Tokens) {
  return {
    axisLine: { lineStyle: { color: t.rule } },
    axisTick: { show: false },
    axisLabel: { color: t.ink3, fontSize: 11, hideOverlap: true },
    splitLine: { lineStyle: { color: t.rule, opacity: 0.6 } },
    nameTextStyle: { color: t.ink3, fontSize: 11 },
  };
}

export function tooltipStyle(t: Tokens) {
  return {
    backgroundColor: t.paper,
    borderColor: t.rule,
    textStyle: { color: t.ink, fontFamily: t.sans, fontSize: 12 },
    extraCssText: "border-radius:8px;box-shadow:0 18px 36px -18px rgb(3 22 29 / 0.5);",
  };
}

const reducedMotion = () => window.matchMedia("(prefers-reduced-motion: reduce)").matches;

export function Chart({
  option,
  label,
  height = 300,
}: {
  option: EChartsCoreOption;
  label: string;
  height?: number;
}) {
  const ref = useRef<HTMLDivElement>(null);
  const chart = useRef<ECharts | null>(null);
  const entered = useRef(false);

  useEffect(() => {
    const el = ref.current!;
    const c = init(el, undefined, { renderer: "svg" });
    chart.current = c;
    entered.current = false;
    const ro = new ResizeObserver(() => c.resize());
    ro.observe(el);
    return () => {
      ro.disconnect();
      c.dispose();
      chart.current = null;
    };
  }, []);

  useEffect(() => {
    // Draw once, left to right in time. Later updates are instant, so a slider never replays it.
    const animation = !entered.current && !reducedMotion();
    entered.current = true;
    chart.current?.setOption(
      {
        textStyle: { fontFamily: getComputedStyle(ref.current!).fontFamily },
        animation,
        animationDuration: 1000,
        animationEasing: "cubicInOut",
        ...option,
      },
      true,
    );
  }, [option]);

  return <div ref={ref} className="chart" role="img" aria-label={label} style={{ height }} />;
}
