import { useQuery } from "@tanstack/react-query";
import { type CSSProperties, useMemo } from "react";
import {
  api,
  type HistoryPoint,
  type ImportSummary,
  type Me,
  type Profile,
  type Run,
  type SeriesItem,
} from "../api/client";
import { fmt } from "../lib/decision";
import { Link } from "../router";
import { axisStyle, Chart, tooltipStyle, useTokens } from "./Chart";
import { RunBadge } from "./RunBadge";
import { when } from "./ui";

const DAYS = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"];
const TICKS = 33;

/** Half-circle of ticks: the share of rows in one import that passed every check. */
function Accepted({ imported }: { imported: ImportSummary }) {
  const share = imported.rows_total ? imported.rows_accepted / imported.rows_total : 0;
  const text = `${fmt(Math.floor(share * 1000) / 10)}%`; // rounded down: 100% must mean every row
  return (
    <svg className="gauge" viewBox="0 0 200 112" role="img" aria-label={`${text} of rows accepted`}>
      {Array.from({ length: TICKS }, (_, i) => {
        const a = Math.PI * (1 - i / (TICKS - 1));
        const at = (r: number) => [100 + Math.cos(a) * r, 100 - Math.sin(a) * r];
        const [[x1, y1], [x2, y2]] = [at(72), at(92)];
        return (
          <line key={i} x1={x1} y1={y1} x2={x2} y2={y2} className={i < share * TICKS ? "on" : undefined} />
        );
      })}
      <text x={100} y={98} textAnchor="middle">
        {text}
      </text>
    </svg>
  );
}

function RecentDemand({ points, unit }: { points: HistoryPoint[]; unit: string }) {
  const t = useTokens();
  const option = useMemo(
    () => ({
      grid: { left: 44, right: 12, top: 28, bottom: 26 },
      xAxis: { type: "time", ...axisStyle(t), splitLine: { show: false } },
      yAxis: { type: "value", name: unit, ...axisStyle(t) },
      tooltip: { trigger: "axis", ...tooltipStyle(t) },
      series: [
        {
          name: "Demand",
          type: "line",
          smooth: 0.25,
          symbol: "none",
          data: points.map((p) => [p.period, p.value]),
          lineStyle: { color: t.observed, width: 3 },
          itemStyle: { color: t.observed },
          areaStyle: {
            color: {
              type: "linear",
              x: 0,
              y: 0,
              x2: 0,
              y2: 1,
              colorStops: [
                { offset: 0, color: `${t.observed}66` },
                { offset: 1, color: `${t.observed}00` },
              ],
            },
          },
        },
      ],
    }),
    [t, points, unit],
  );
  const last = points[points.length - 1];
  return (
    <Chart
      option={option}
      height={230}
      label={`Demand over the last ${points.length} known days, ending ${last.period} at ${fmt(last.value, 0)} ${unit}`}
    />
  );
}

/** The workspace at a glance: recent demand, data quality, the weekly rhythm and the latest work. */
export default function Glance({
  me,
  series,
  imported,
}: {
  me: Me;
  series: SeriesItem;
  imported?: ImportSummary;
}) {
  // Same keys as Series explorer and Run history, so moving between the pages costs no second request.
  const history = useQuery({
    queryKey: ["history", series.id, null],
    queryFn: () => api<{ points: HistoryPoint[] }>(`/series/${series.id}/history`),
    enabled: me.permissions.includes("read_raw"),
  });
  const week = useQuery({
    queryKey: ["profile", series.id, null],
    queryFn: () => api<Profile>(`/series/${series.id}/profile`),
  }).data?.weekday_mean;
  const runs = useQuery({
    queryKey: ["runs", "all"],
    queryFn: () => api<{ items: Run<unknown, unknown>[] }>("/runs?limit=50"),
  }).data?.items;
  const points = useMemo(() => history.data?.points.slice(-56) ?? [], [history.data]);
  const top = Math.max(...(week ?? [1]));

  return (
    <section className="section bento" aria-label="At a glance">
      {points.length > 0 && (
        <div className="panel wide">
          <header>
            <h2>Latest demand</h2>
            <Link to={`/series?series=${series.id}`}>{series.key}</Link>
          </header>
          <RecentDemand points={points} unit={series.unit} />
        </div>
      )}
      {imported && (
        <div className="panel">
          <h2>Rows accepted</h2>
          <Accepted imported={imported} />
          <p className="muted" style={{ fontSize: "var(--text-xs)", textAlign: "center" }}>
            {fmt(imported.rows_accepted, 0)} of {fmt(imported.rows_total, 0)} in {imported.filename}
          </p>
        </div>
      )}
      {week && (
        <div className="panel half">
          <header>
            <h2>Weekly rhythm</h2>
            <span className="muted">
              mean {series.unit} per day, {series.key}
            </span>
          </header>
          <ul className="week">
            {week.map((v, i) => (
              <li key={DAYS[i]} className={v === top ? "peak" : undefined}>
                <span className="num">{fmt(v, 0)}</span>
                <i style={{ height: `${(v / top) * 100}%`, "--i": i } as CSSProperties} />
                <span>{DAYS[i]}</span>
              </li>
            ))}
          </ul>
        </div>
      )}
      <div className="panel half">
        <header>
          <h2>Latest work</h2>
          <Link to="/runs">All runs</Link>
        </header>
        {runs?.length ? (
          <ul className="recent">
            {runs.slice(0, 4).map((r) => (
              <li key={r.id}>
                <b>{r.kind}</b>
                <span className="num muted">{when(r.created_at)}</span>
                <RunBadge state={r.state} />
              </li>
            ))}
          </ul>
        ) : (
          <p className="muted">No runs yet. Start with a forecast.</p>
        )}
      </div>
    </section>
  );
}
