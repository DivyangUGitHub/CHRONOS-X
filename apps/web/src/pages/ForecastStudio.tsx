import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useEffect, useMemo, useState } from "react";
import {
  ApiError,
  api,
  type HistoryPoint,
  type Me,
  type Metric,
  type Points,
  type Registry,
  post,
  type Run,
  type RunEvent,
  type SeriesItem,
  type Snapshot,
} from "../api/client";
import { axisStyle, Chart, tooltipStyle, useTokens } from "../components/Chart";
import { ForecastFan } from "../components/ForecastFan";
import { RunBadge } from "../components/RunBadge";
import { ErrorNote } from "../components/ui";
import { fmt } from "../lib/decision";
import { modelLabel } from "../lib/models";
import { TERMINAL, useExport, useRun, useRuns } from "../api/hooks";
import { Leaderboard } from "../components/Leaderboard";
import { TableRegion } from "../components/TableRegion";
import { Link, useParam } from "../router";

/** Live progress over SSE; the browser resumes with Last-Event-ID after a reconnect. */
function useRunEvents(runId: string | null, active: boolean) {
  // Keyed by run so switching runs never shows another run's log.
  const [log, setLog] = useState<{ runId: string | null; events: RunEvent[] }>({ runId: null, events: [] });
  useEffect(() => {
    if (!runId) return;
    if (!active) {
      api<{ events: RunEvent[] }>(`/runs/${runId}/events`).then(
        (r) => setLog({ runId, events: r.events }),
        () => undefined,
      );
      return;
    }
    const es = new EventSource(`/api/v1/runs/${runId}/events`);
    const on = (e: MessageEvent) => {
      const ev = JSON.parse(e.data) as RunEvent;
      setLog((l) => {
        const xs = l.runId === runId ? l.events : [];
        return { runId, events: xs.some((x) => x.id === ev.id) ? xs : [...xs, ev] };
      });
    };
    for (const t of [
      "queued",
      "running",
      "progress",
      "interrupted",
      "succeeded",
      "failed",
      "cancelled",
      "cancel",
    ])
      es.addEventListener(t, on);
    es.addEventListener("end", () => es.close());
    es.addEventListener("revoked", () => es.close());
    return () => es.close();
  }, [runId, active]);
  return log.runId === runId ? log.events : [];
}

function LeadError({ metrics }: { metrics: Metric[] }) {
  const t = useTokens();
  const option = useMemo(() => {
    const color: Record<string, string> = { gbt_quantile: t.forecast, seasonal_naive: t.ink3 };
    const models = [...new Set(metrics.map((m) => m.model))].filter((m) => !m.endsWith("+cqr"));
    return {
      grid: { left: 48, right: 110, top: 16, bottom: 36 },
      xAxis: {
        type: "value",
        name: "lead (days after origin)",
        nameLocation: "middle",
        nameGap: 24,
        min: 1,
        minInterval: 1,
        ...axisStyle(t),
      },
      yAxis: { type: "value", name: "MAE", min: 0, ...axisStyle(t) },
      tooltip: { trigger: "axis", ...tooltipStyle(t) },
      series: models.map((m) => ({
        name: m,
        type: "line",
        data: metrics
          .filter((x) => x.model === m && x.series === null && x.metric === "mae" && x.lead !== null)
          .sort((a, b) => a.lead! - b.lead!)
          .map((x) => [x.lead, x.value]),
        lineStyle: { color: color[m] ?? t.ink2, width: 2, type: m === "seasonal_naive" ? "dashed" : "solid" },
        itemStyle: { color: color[m] ?? t.ink2 },
        symbolSize: 8,
        endLabel: {
          show: true,
          formatter: m === "seasonal_naive" ? "baseline" : m.replaceAll("_", " "),
          color: t.ink2,
          fontSize: 11,
        },
      })),
    };
  }, [metrics, t]);
  return (
    <Chart
      option={option}
      height={240}
      label="Mean absolute error by forecast lead for each model, pooled over series and backtest origins."
    />
  );
}

export function ForecastStudio({ me }: { me: Me }) {
  const qc = useQueryClient();
  const canForecast = me.permissions.includes("forecast");
  const canRaw = me.permissions.includes("read_raw");
  const [seriesParam, setSeries] = useParam("series");
  const [runParam, setRun] = useParam("run");
  const [horizon, setHorizon] = useState(7);
  const [origins, setOrigins] = useState(6);
  const [calibrated, setCalibrated] = useState(true);

  const series = useQuery({ queryKey: ["series"], queryFn: () => api<{ items: SeriesItem[] }>("/series") });
  const items = series.data?.items.filter((s) => s.periods > 0) ?? [];
  const seriesId = seriesParam ?? items[0]?.id ?? null;
  const current = items.find((s) => s.id === seriesId);
  const runs = useRuns("forecast");
  const save = useExport();
  const registry = useQuery({ queryKey: ["models"], queryFn: () => api<Registry>("/models") });
  const [champion, setChampion] = useState(true);
  const hasChampion = !!registry.data?.champion_id;
  const runId = runParam ?? runs.data?.items.find((r) => r.state === "SUCCEEDED")?.id ?? null;
  const run = useRun(runId);
  const r = run.data;
  const events = useRunEvents(runId, !!r && !TERMINAL.includes(r.state));
  const ok = r?.state === "SUCCEEDED" && !!seriesId && r.params.series_ids.includes(seriesId);

  const history = useQuery({
    queryKey: ["history", seriesId, r?.result?.origin],
    queryFn: () => api<{ points: HistoryPoint[] }>(`/series/${seriesId}/history`),
    enabled: ok && canRaw,
  });
  const points = useQuery({
    queryKey: ["points", runId, seriesId],
    queryFn: () => api<Points>(`/forecasts/${runId}/points?series_id=${seriesId}`),
    enabled: ok,
  });
  const metrics = useQuery({
    queryKey: ["metrics", runId],
    queryFn: () => api<{ metrics: Metric[] }>(`/runs/${runId}/metrics`),
    enabled: r?.state === "SUCCEEDED",
  });

  const submit = useMutation({
    mutationFn: async () => {
      const snap = await post<Snapshot>("/snapshots", {});
      return post<Run>(
        "/forecasts",
        {
          snapshot_id: snap.id,
          horizon_days: horizon,
          backtest_origins: origins,
          champion: hasChampion && champion,
        },
        crypto.randomUUID(),
      );
    },
    onSuccess: (run) => {
      setRun(run.id);
      qc.invalidateQueries({ queryKey: ["runs"] });
    },
  });

  const origin = r?.result?.origin ?? "";
  const hist = (history.data?.points ?? []).filter((p) => p.period <= origin).slice(-28);
  const all = points.data?.models ?? {};
  const hasCalibrated = Object.keys(all).some((m) => m.endsWith("+cqr"));
  const showCalibrated = calibrated && hasCalibrated;
  // One chart per base model; the toggle swaps in its conformally calibrated intervals.
  const models = Object.keys(all)
    .filter((m) => !m.endsWith("+cqr"))
    .map((m) => [m, showCalibrated && all[`${m}+cqr`] ? `${m}+cqr` : m] as const)
    .map(([base, shown]) => [base, all[shown], shown] as const);
  const yMax = useMemo(() => {
    const vals = [...hist.map((h) => h.value), ...models.flatMap(([, rows]) => rows.map((x) => x.q["0.95"]))];
    return vals.length ? Math.ceil((Math.max(...vals) * 1.08) / 10) * 10 : 100;
  }, [hist, models]);

  return (
    <>
      <div className="page-head">
        <div>
          <h1>Forecast studio</h1>
          <p>
            Each run freezes an as-of snapshot, backtests on earlier point-in-time origins, then forecasts
            forward.
          </p>
        </div>
        {ok && (
          <Link to={`/decide?run=${runId}&series=${seriesId}`} className="btn primary">
            Plan preparation
          </Link>
        )}
      </div>

      <div className="toolbar" role="group" aria-label="Forecast settings">
        <label className="field">
          <span>Series</span>
          <select value={seriesId ?? ""} onChange={(e) => setSeries(e.target.value)}>
            {items.map((s) => (
              <option key={s.id} value={s.id}>
                {s.key}
              </option>
            ))}
          </select>
        </label>
        <label className="field">
          <span>Horizon</span>
          <select value={horizon} onChange={(e) => setHorizon(Number(e.target.value))}>
            {[7, 14, 30].map((h) => (
              <option key={h} value={h}>
                {h} days
              </option>
            ))}
          </select>
        </label>
        <label className="field">
          <span>Backtest origins</span>
          <select value={origins} onChange={(e) => setOrigins(Number(e.target.value))}>
            {[2, 4, 6, 8].map((h) => (
              <option key={h} value={h}>
                {h} weekly
              </option>
            ))}
          </select>
        </label>
        {hasChampion && (
          <label className="check">
            <input type="checkbox" checked={champion} onChange={(e) => setChampion(e.target.checked)} />{" "}
            Include the approved champion
          </label>
        )}
        <button
          className="btn primary"
          disabled={!canForecast || submit.isPending || !items.length}
          onClick={() => submit.mutate()}
        >
          {submit.isPending ? "Submitting…" : "Freeze snapshot & run"}
        </button>
        <label className="field">
          <span>Run</span>
          <select value={runId ?? ""} onChange={(e) => setRun(e.target.value)}>
            {runs.data?.items.map((x) => (
              <option key={x.id} value={x.id}>
                {x.created_at.slice(0, 19).replace("T", " ")} · {x.state} · {x.params.horizon_days}d
              </option>
            ))}
          </select>
        </label>
        {!canForecast && <span className="tag info">Role {me.role}: view only</span>}
      </div>
      {submit.error && (
        <p className="callout bad" role="alert">
          {(submit.error as ApiError).message}
        </p>
      )}

      {!items.length && !series.isPending && (
        <div className="empty">
          <strong>No visible data.</strong>
          <Link to="/">Import demand first</Link>
        </div>
      )}
      {!!items.length && runs.isSuccess && !runId && (
        <div className="empty">
          <strong>No forecast yet.</strong>
          <span>Freeze a snapshot and run to compare models and see the forecast.</span>
        </div>
      )}

      {r && (
        <section className="section" aria-labelledby="run-h">
          <header>
            <h2 id="run-h">
              Run <span className="num">{r.id.slice(0, 8)}</span> <RunBadge state={r.state} />
            </h2>
            {!TERMINAL.includes(r.state) && canForecast && (
              <button className="btn" onClick={() => post(`/runs/${r.id}/cancel`).then(() => run.refetch())}>
                Cancel run
              </button>
            )}
          </header>
          {r.error && <p className="callout bad">{r.error}</p>}
          <ol className="log" aria-live="polite" aria-label="Run progress" tabIndex={0}>
            {events.map((e) => (
              <li key={e.id}>
                {e.created_at.slice(11, 19)} {e.type.padEnd(11)} {e.message}
              </li>
            ))}
          </ol>
        </section>
      )}

      {ok && r.result && (
        <>
          <section className="section" aria-labelledby="fan-h">
            <header>
              <h2 id="fan-h">
                {current?.key} · forecast from {origin}
              </h2>
              <span className="label">{points.data?.unit} · last 28 days observed</span>
            </header>
            {me.permissions.includes("export") && (
              <button
                className="btn quiet"
                disabled={save.isPending}
                onClick={() => save.mutate({ run_id: r.id, kind: "forecasts" })}
              >
                Export forecast CSV
              </button>
            )}
            <ErrorNote error={save.error} />
            <div className="legend" aria-hidden="true">
              <span>
                <i style={{ borderColor: "var(--observed)" }} />
                Observed (▲ sold out)
              </span>
              <span>
                <i style={{ borderColor: "var(--forecast)", borderTopStyle: "dashed" }} />
                Forecast median
              </span>
              <span>
                <i className="band" style={{ background: "var(--forecast-band)" }} />
                80% interval (P10–P90)
              </span>
              <span>
                <i className="band" style={{ background: "var(--forecast-band-outer)" }} />
                90% interval (P05–P95)
              </span>
            </div>
            {hasCalibrated && (
              <label style={{ display: "inline-flex", gap: 8, marginBottom: 12, fontSize: "var(--text-sm)" }}>
                <input
                  type="checkbox"
                  checked={calibrated}
                  onChange={(e) => setCalibrated(e.target.checked)}
                />
                Conformally calibrated intervals (CQR from earlier matured backtest errors)
              </label>
            )}
            {!canRaw && <p className="callout">Your role sees forecasts without the raw observed history.</p>}
            <div className="grid-2">
              {models.map(([m, rows, shown]) => (
                <figure className="chart-frame panel" key={m}>
                  <h3>
                    {modelLabel(shown)}
                    {r.result?.selected_by_backtest_wis === shown && (
                      <span className="tag good" style={{ marginLeft: 8 }}>
                        lowest backtest WIS
                      </span>
                    )}
                  </h3>
                  <ForecastFan
                    model={shown}
                    history={hist}
                    rows={rows}
                    unit={points.data!.unit}
                    origin={origin}
                    yMax={yMax}
                  />
                  <details className="data-view">
                    <summary>Show forecast table</summary>
                    <TableRegion label="Forecast quantiles">
                      <table>
                        <thead>
                          <tr>
                            <th>Date</th>
                            <th className="n">Lead</th>
                            {["P05", "P10", "P25", "P50", "P75", "P90", "P95"].map((k) => (
                              <th className="n" key={k}>
                                {k}
                              </th>
                            ))}
                          </tr>
                        </thead>
                        <tbody>
                          {rows.map((x) => (
                            <tr key={x.target_date}>
                              <td className="num">{x.target_date}</td>
                              <td className="n">{x.lead}</td>
                              {["0.05", "0.1", "0.25", "0.5", "0.75", "0.9", "0.95"].map((k) => (
                                <td className="n" key={k}>
                                  {fmt(x.q[k], 1)}
                                </td>
                              ))}
                            </tr>
                          ))}
                        </tbody>
                      </table>
                    </TableRegion>
                  </details>
                </figure>
              ))}
            </div>
          </section>

          <section className="section" aria-labelledby="bt-h">
            <header>
              <h2 id="bt-h">Backtest leaderboard</h2>
              <span className="label">
                {r.result.backtest_origins.length} origins · {r.result.backtest_origins[0]} →{" "}
                {r.result.backtest_origins.at(-1)} · all series pooled
              </span>
            </header>
            <Leaderboard result={r.result} />
          </section>

          <div className="grid-2 section">
            <figure className="chart-frame panel">
              <h3>Error by lead</h3>
              <div className="legend" aria-hidden="true">
                <span>
                  <i style={{ borderColor: "var(--forecast)" }} />
                  Gradient-boosted trees
                </span>
                <span>
                  <i style={{ borderColor: "var(--ink-3)", borderTopStyle: "dashed" }} />
                  Seasonal naive baseline
                </span>
              </div>
              {metrics.data && <LeadError metrics={metrics.data.metrics} />}
              <figcaption>Pooled MAE per lead day across series and origins.</figcaption>
            </figure>
            <div className="panel">
              <h3>Lineage</h3>
              <dl
                className="num"
                style={{
                  fontSize: "var(--text-xs)",
                  display: "grid",
                  gridTemplateColumns: "auto 1fr",
                  gap: "4px 16px",
                }}
              >
                <dt className="muted">Snapshot digest</dt>
                <dd style={{ margin: 0, overflowWrap: "anywhere", whiteSpace: "normal" }}>
                  {r.result.snapshot_digest}
                </dd>
                <dt className="muted">Origin</dt>
                <dd style={{ margin: 0 }}>{origin} 20:00 UTC</dd>
                <dt className="muted">Features</dt>
                <dd style={{ margin: 0 }}>version {r.result.feature_version ?? "1"}</dd>
                <dt className="muted">Seed</dt>
                <dd style={{ margin: 0 }}>{r.params.seed}</dd>
                <dt className="muted">Attempts</dt>
                <dd style={{ margin: 0 }}>{r.attempts}</dd>
              </dl>
              {[...r.result.failures, ...r.result.notes].length > 0 && (
                <ul style={{ fontSize: "var(--text-xs)" }}>
                  {[...r.result.failures, ...r.result.notes].map((n) => (
                    <li key={n}>{n}</li>
                  ))}
                </ul>
              )}
            </div>
          </div>
        </>
      )}
    </>
  );
}
