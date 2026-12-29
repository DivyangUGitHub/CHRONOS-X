import { useQuery } from "@tanstack/react-query";
import { useMemo, useState } from "react";
import { api, type Diagnostics, type HistoryPoint, type Me, type Profile } from "../api/client";
import { useSeries } from "../api/hooks";
import { CalendarHeat, LagPlot, LinePlot } from "../components/plots";
import { TableRegion } from "../components/TableRegion";
import { ErrorNote, PageHead, Section, when } from "../components/ui";
import { addDays, dayRange, fmt, pct } from "../lib/decision";
import { Link, useParam } from "../router";

const WINDOWS = { "4 weeks": 28, "13 weeks": 91, "1 year": 365, All: 100_000 } as const;
type WindowName = keyof typeof WINDOWS;

export function Explorer({ me }: { me: Me }) {
  const raw = me.permissions.includes("read_raw");
  const [seriesParam, setSeries] = useParam("series");
  const [asOf, setAsOf] = useParam("as_of");
  const [span, setSpan] = useState<WindowName>("1 year");
  const items = useSeries().data?.items.filter((s) => s.periods > 0) ?? [];
  const id = seriesParam ?? items[0]?.id ?? null;
  // The evening instant of the chosen day: the same rule the server uses for origins.
  const q = asOf ? `?as_of=${asOf}T20:00:00Z` : "";
  const get = <T,>(what: string, enabled: boolean) => ({
    queryKey: [what, id, asOf],
    queryFn: () => api<T>(`/series/${id}/${what}${q}`),
    enabled: !!id && enabled,
  });
  const profile = useQuery(get<Profile>("profile", true));
  const history = useQuery(get<{ points: HistoryPoint[] }>("history", raw));
  const diag = useQuery(get<Diagnostics>("diagnostics", raw));
  const p = profile.data;
  const d = diag.data;

  const view = useMemo(() => {
    const pts = history.data?.points ?? [];
    if (!pts.length) return null;
    const by = new Map(pts.map((x) => [x.period, x]));
    const last = pts[pts.length - 1].period;
    const from = addDays(last, 1 - WINDOWS[span]);
    const days = dayRange(from > pts[0].period ? from : pts[0].period, last);
    const trend = new Map(d?.stl ? dayRange(d.start, d.end).map((x, i) => [x, d.stl.trend[i]]) : []);
    return {
      missing: days.filter((x) => !by.has(x)).length,
      lines: [
        {
          name: "Latest known value",
          tone: "observed" as const,
          data: days.map((x) => [x, by.get(x)?.value ?? null] as [string, number | null]),
        },
        {
          name: "STL trend",
          tone: "ink3" as const,
          dashed: true,
          data: days.map((x) => [x, trend.get(x) ?? null] as [string, number | null]),
        },
        {
          name: "First report, later corrected",
          tone: "warn" as const,
          dots: "diamond" as const,
          data: days.map((x) => [x, by.get(x)?.first_value ?? null] as [string, number | null]),
        },
        {
          name: "Sold out (lower bound)",
          tone: "ink" as const,
          dots: "triangle" as const,
          data: days.map(
            (x) => [x, by.get(x)?.censored ? by.get(x)!.value : null] as [string, number | null],
          ),
        },
      ],
      revised: days
        .map((x) => by.get(x))
        .filter((x) => x && x.first_value !== null)
        .reverse() as HistoryPoint[],
    };
  }, [history.data, d, span]);

  return (
    <>
      <PageHead
        title="Series explorer"
        action={
          id && (
            <Link to={`/forecast?series=${id}`} className="btn primary">
              Forecast this series
            </Link>
          )
        }
      >
        What was known on a chosen evening: gaps, sold-out days, corrections and seasonality. Exploration
        never feeds model selection.
      </PageHead>
      <div className="toolbar" role="group" aria-label="Series and time">
        <label className="field">
          <span>Series</span>
          <select value={id ?? ""} onChange={(e) => setSeries(e.target.value)}>
            {items.map((s) => (
              <option key={s.id} value={s.id}>
                {s.key}
              </option>
            ))}
          </select>
        </label>
        <label className="field">
          <span>Known on the evening of</span>
          <input
            type="date"
            value={asOf ?? me.workspace.sim_date}
            max={me.workspace.sim_date}
            onChange={(e) => setAsOf(e.target.value || null)}
          />
        </label>
        <label className="field">
          <span>Show</span>
          <select value={span} onChange={(e) => setSpan(e.target.value as WindowName)}>
            {Object.keys(WINDOWS).map((w) => (
              <option key={w}>{w}</option>
            ))}
          </select>
        </label>
        {asOf && (
          <button className="btn quiet" onClick={() => setAsOf(null)}>
            Back to the workspace cutoff
          </button>
        )}
      </div>
      <ErrorNote error={profile.error ?? history.error ?? diag.error} />
      {!items.length && (
        <div className="empty">
          No visible data. <Link to="/">Import demand first</Link>
        </div>
      )}

      {p && p.days > 0 && (
        <div className="figures section">
          {[
            ["Days", fmt(p.days, 0)],
            ["Missing", fmt(p.missing, 0)],
            ["Sold out", fmt(p.censored, 0)],
            ["Mean", fmt(p.mean)],
            ["P05 – P95", `${fmt(p.quantiles.p05, 0)} – ${fmt(p.quantiles.p95, 0)}`],
          ].map(([k, v]) => (
            <div className="figure" key={k}>
              <div className="label">{k}</div>
              <div className="value">{v}</div>
            </div>
          ))}
        </div>
      )}
      {!raw && (
        <p className="callout">
          Your role sees aggregates only. Raw values, corrections and diagnostics need raw-data access.
        </p>
      )}

      {view && p && (
        <Section id="hist-h" title="History" note={`as of ${when(p.as_of)} UTC`}>
          <LinePlot
            lines={view.lines}
            unit={p.unit}
            zoom
            height={300}
            label={`Daily demand from ${view.lines[0].data[0][0]} to ${p.last}: ${view.missing} missing days, ${view.revised.length} corrected days. Ctrl and mouse wheel zooms; the Show control does the same from the keyboard.`}
          />
          <details className="data-view">
            <summary>Corrected days ({view.revised.length})</summary>
            <TableRegion label="Corrected days">
              <table>
                <thead>
                  <tr>
                    <th>Day</th>
                    <th className="n">First report</th>
                    <th className="n">Now known</th>
                    <th className="n">Revision</th>
                  </tr>
                </thead>
                <tbody>
                  {view.revised.map((x) => (
                    <tr key={x.period}>
                      <td className="num">{x.period}</td>
                      <td className="n">{x.first_value}</td>
                      <td className="n">{x.value}</td>
                      <td className="n">{x.revision}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </TableRegion>
          </details>
        </Section>
      )}
      {d?.insufficient && <p className="callout warn">Diagnostics unavailable: {d.insufficient}.</p>}
      {diag.isLoading && <p className="loading">Computing diagnostics…</p>}
      {d?.stl && p && (
        <>
          <Section
            id="cal-h"
            title="Calendar"
            note="stronger colour = more demand · × missing · • revised · ▴ sold out"
          >
            <CalendarHeat
              firstMonday={d.calendar.first_monday}
              value={d.calendar.value}
              status={d.calendar.status}
              unit={p.unit}
            />
          </Section>
          <div className="grid-2 section">
            <figure className="chart-frame panel">
              <h3>Autocorrelation</h3>
              <LagPlot values={d.acf} bound={d.white_noise_bound} name="Autocorrelation" />
              <figcaption>Pairs with a missing day are skipped.</figcaption>
            </figure>
            <figure className="chart-frame panel">
              <h3>Partial autocorrelation</h3>
              <LagPlot values={d.pacf} bound={d.white_noise_bound} name="Partial autocorrelation" />
              <figcaption>Computed on linearly interpolated gaps.</figcaption>
            </figure>
          </div>
          <Section
            id="st-h"
            title="Structure"
            note={`trend strength ${fmt(d.stl.trend_strength, 2)} · weekly strength ${fmt(d.stl.seasonal_strength, 2)}`}
          >
            {d.stationarity.adf && d.stationarity.kpss ? (
              <TableRegion label="Stationarity tests">
                <table>
                  <caption>{d.stationarity.limits}</caption>
                  <thead>
                    <tr>
                      <th>Test</th>
                      <th>Null hypothesis</th>
                      <th className="n">Statistic</th>
                      <th className="n">p</th>
                      <th>At 5%</th>
                    </tr>
                  </thead>
                  <tbody>
                    {(["adf", "kpss"] as const).map((k) => {
                      const t = d.stationarity[k]!;
                      return (
                        <tr key={k}>
                          <td>{k.toUpperCase()}</td>
                          <td>{t.null}</td>
                          <td className="n">{fmt(t.statistic, 2)}</td>
                          <td className="n">{fmt(t.p, 3)}</td>
                          <td>{t.reject_5pct ? "rejected" : "not rejected"}</td>
                        </tr>
                      );
                    })}
                  </tbody>
                </table>
              </TableRegion>
            ) : (
              <p className="muted">Unit-root tests skipped: {d.stationarity.skipped}.</p>
            )}
          </Section>
          <div className="grid-2 section">
            <div>
              <h3>Mean by weekday</h3>
              <TableRegion label="Mean by weekday">
                <table>
                  <tbody>
                    {["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"].map((x, i) => (
                      <tr key={x}>
                        <th scope="row">{x}</th>
                        <td style={{ width: "100%" }}>
                          <span
                            className="bar"
                            style={{ width: pct(p.weekday_mean[i] / Math.max(...p.weekday_mean)) }}
                          />
                        </td>
                        <td className="n">{fmt(p.weekday_mean[i])}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </TableRegion>
            </div>
            <div>
              <h3>Unusual days kept for review</h3>
              {d.outliers.length ? (
                <TableRegion label="Outliers">
                  <table>
                    <thead>
                      <tr>
                        <th>Day</th>
                        <th className="n">Value</th>
                        <th className="n">Robust z</th>
                      </tr>
                    </thead>
                    <tbody>
                      {d.outliers.map((o) => (
                        <tr key={o.period}>
                          <td className="num">{o.period}</td>
                          <td className="n">{fmt(o.value, 0)}</td>
                          <td className="n">{fmt(o.robust_z)}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </TableRegion>
              ) : (
                <p className="muted">No STL residual exceeds five robust standard deviations.</p>
              )}
            </div>
          </div>
        </>
      )}
    </>
  );
}
