import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useDeferredValue, useState } from "react";
import {
  type Analysis,
  ApiError,
  api,
  type Me,
  type Plan,
  type Points,
  post,
  type SeriesItem,
} from "../api/client";
import { CostCurve } from "../components/CostCurve";
import { addDays, findReversal, fmt, loss, money, pct } from "../lib/decision";
import { TableRegion } from "../components/TableRegion";
import { Link, useParam } from "../router";
import { useRun, useRuns } from "../api/hooks";
import { Allocation } from "../components/Allocation";
import { modelLabel } from "../lib/models";

const POLICY: Record<string, string> = {
  cost_aware: "Cost-aware quantile",
  median_forecast: "Median forecast",
  analyst_override: "Analyst override",
};

function WorkedExample() {
  return (
    <div className="panel">
      <h3>Why lower error can cost more</h3>
      <p className="muted" style={{ fontSize: "var(--text-sm)" }}>
        Worked check from the specification: demand 10, shortage costs 10, waste costs 1 per portion.
      </p>
      <TableRegion label="Worked example">
        <table>
          <thead>
            <tr>
              <th className="n">Prepare</th>
              <th className="n">|error|</th>
              <th className="n">Loss</th>
            </tr>
          </thead>
          <tbody>
            {[9, 12].map((q) => (
              <tr key={q}>
                <td className="n">{q}</td>
                <td className="n">{Math.abs(q - 10)}</td>
                <td className="n">{loss(q, 10, 10, 1)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </TableRegion>
      <p style={{ fontSize: "var(--text-sm)", marginTop: 8 }}>
        9 is closer to demand, yet costs five times more than 12: accuracy ranking and cost ranking disagree.
      </p>
    </div>
  );
}

function Outcomes({ plans, unit }: { plans: Plan[]; unit: string }) {
  const latest = plans.find((p) => p.outcome);
  const explain = useQuery({
    queryKey: ["explain", latest?.id],
    queryFn: () => api<Plan>(`/plans/${latest!.id}/explain`),
    enabled: !!latest,
  });
  const realized = explain.data?.explain?.realized_alternatives ?? [];
  const reversal = findReversal(realized);
  if (!plans.length)
    return <p className="muted">No plans yet. Commit a plan, then advance the simulated day.</p>;
  return (
    <>
      {latest && realized.length > 0 && (
        <div className={`callout ${reversal ? "warn" : ""}`} style={{ marginBottom: 16 }}>
          <div>
            <strong>
              {latest.series_key} on {latest.target_date}: simulated demand {latest.outcome!.demand} {unit}
            </strong>
            {realized.map((a) => (
              <span key={a.policy} style={{ display: "block" }}>
                {POLICY[a.policy] ?? a.policy}: prepared {a.qty}, |error| {a.abs_error}, loss {money(a.loss)}
              </span>
            ))}
            {reversal && (
              <span style={{ display: "block", marginTop: 4 }}>
                <b>Ranking reversal:</b> {POLICY[reversal[0].policy]} was closer to demand but cost more than{" "}
                {POLICY[reversal[1].policy]}.
              </span>
            )}
          </div>
        </div>
      )}
      <TableRegion label="Plans and outcomes">
        <table>
          <caption>
            Outcomes are evaluated against hidden simulated demand, never shown to models. Costs in currency
            units.
          </caption>
          <thead>
            <tr>
              <th>Target</th>
              <th>Series</th>
              <th>Model</th>
              <th className="n">Recommended</th>
              <th className="n">Prepared</th>
              <th className="n">Expected loss</th>
              <th className="n">Demand</th>
              <th className="n">Waste</th>
              <th className="n">Shortage</th>
              <th className="n">Realized loss</th>
            </tr>
          </thead>
          <tbody>
            {plans.map((p) => (
              <tr key={p.id}>
                <td className="num">{p.target_date}</td>
                <td>{p.series_key}</td>
                <td>{p.model}</td>
                <td className="n">{p.recommended_qty}</td>
                <td className="n">{p.chosen_qty}</td>
                <td className="n">{money(p.expected_loss)}</td>
                <td className="n">{p.outcome?.demand ?? <span className="muted">pending</span>}</td>
                <td className="n">{p.outcome?.waste ?? "—"}</td>
                <td className="n">{p.outcome?.shortage ?? "—"}</td>
                <td className="n">{money(p.outcome?.loss)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </TableRegion>
    </>
  );
}

export function DecisionLab({ me }: { me: Me }) {
  const qc = useQueryClient();
  const canDecide = me.permissions.includes("decide");
  const canAdvance = me.permissions.includes("simulate");
  const [runParam, setRun] = useParam("run");
  const [seriesParam, setSeries] = useParam("series");
  const runs = useRuns("forecast");
  const newest = runs.data?.items.find((r) => r.state === "SUCCEEDED")?.id;
  const [opened, setOpened] = useState<string | null>(null);
  if (!opened && newest) setOpened(newest); // a run that finishes later must not replace the one being decided on
  const runId = runParam ?? opened;
  const run = useRun(runId).data;
  const series = useQuery({ queryKey: ["series"], queryFn: () => api<{ items: SeriesItem[] }>("/series") });
  const runSeries = (series.data?.items ?? []).filter((s) => run?.params.series_ids.includes(s.id));
  const seriesId = seriesParam ?? runSeries[0]?.id ?? null;
  const ser = runSeries.find((s) => s.id === seriesId);

  const [model, setModel] = useState<string | null>(null);
  const [target, setTarget] = useState<string | null>(null);
  const [cu, setCu] = useState(6);
  const [co, setCo] = useState(2.5);
  const [capOn, setCapOn] = useState(false);
  const [cap, setCap] = useState(150);
  const [override, setOverride] = useState<number | null>(null);

  const ok = run?.state === "SUCCEEDED" && !!seriesId;
  const points = useQuery({
    queryKey: ["points", runId, seriesId],
    queryFn: () => api<Points>(`/forecasts/${runId}/points?series_id=${seriesId}`),
    enabled: ok,
  });
  const m = model ?? run?.result?.selected_by_backtest_wis ?? "seasonal_naive";
  const dates = (points.data?.models[m] ?? [])
    .map((r) => r.target_date)
    .filter((d) => d > me.workspace.sim_date);
  const t = target && dates.includes(target) ? target : dates[0];
  const unit = points.data?.unit ?? "units";

  const body = {
    run_id: runId,
    series_id: seriesId,
    model: m,
    target_date: t,
    shortage_cost: Math.round(cu * 100),
    excess_cost: Math.round(co * 100),
    capacity: capOn ? cap : null,
  };
  const deferred = useDeferredValue(body);
  const valid = ok && !!t && cu > 0 && co > 0;
  const preview = useQuery({
    queryKey: ["preview", deferred],
    queryFn: () => post<Analysis>("/plans/preview", deferred),
    enabled: valid && !!deferred.target_date, // the deferred copy can still be without its date
    placeholderData: (prev) => prev,
  });
  const a = preview.data;
  const plans = useQuery({ queryKey: ["plans"], queryFn: () => api<Plan[]>("/plans") });

  const commit = useMutation({
    mutationFn: () => post<Plan>("/plans", { ...body, chosen_qty: override ?? undefined }),
    onSuccess: () => {
      setOverride(null);
      qc.invalidateQueries({ queryKey: ["plans"] });
    },
  });
  const advance = useMutation({
    mutationFn: () => post<{ sim_date: string }>("/simulation/advance"),
    onSuccess: () => qc.invalidateQueries(),
  });
  const err = (preview.error ?? commit.error ?? advance.error) as ApiError | null;
  const maxCap = Math.ceil(
    ((points.data?.models[m] ?? []).reduce((x, r) => Math.max(x, r.q["0.95"]), 0) || 200) * 1.4,
  );

  return (
    <>
      <div className="page-head">
        <div>
          <h1>Decision lab</h1>
          <p>
            Choose tomorrow&apos;s preparation from the forecast distribution and the cost of each mistake.
            Recommendations minimise expected loss over whole portions.
          </p>
        </div>
        <button className="btn" disabled={!canAdvance || advance.isPending} onClick={() => advance.mutate()}>
          {advance.isPending ? "Advancing…" : `Advance simulated day to ${addDays(me.workspace.sim_date, 1)}`}
        </button>
      </div>

      {!runs.isPending && !runId && (
        <div className="empty">
          <strong>No forecast run yet.</strong>
          <Link to="/forecast">Run a forecast first</Link>
        </div>
      )}

      {ok && (
        <div className="toolbar" role="group" aria-label="Decision inputs">
          <label className="field">
            <span>Run</span>
            <select value={runId ?? ""} onChange={(e) => setRun(e.target.value)}>
              {runs.data?.items
                .filter((r) => r.state === "SUCCEEDED")
                .map((r) => (
                  <option key={r.id} value={r.id}>
                    {r.created_at.slice(0, 16).replace("T", " ")} · {r.params.horizon_days}d ·{" "}
                    {r.id.slice(0, 8)}
                  </option>
                ))}
            </select>
          </label>
          <label className="field">
            <span>Series</span>
            <select value={seriesId ?? ""} onChange={(e) => setSeries(e.target.value)}>
              {runSeries.map((s) => (
                <option key={s.id} value={s.id}>
                  {s.key}
                </option>
              ))}
            </select>
          </label>
          <label className="field">
            <span>Model</span>
            <select value={m} onChange={(e) => setModel(e.target.value)}>
              {Object.keys(points.data?.models ?? { [m]: [] }).map((x) => (
                <option key={x} value={x}>
                  {modelLabel(x)}
                </option>
              ))}
            </select>
          </label>
          <label className="field">
            <span>Target date</span>
            <select value={t ?? ""} onChange={(e) => setTarget(e.target.value)}>
              {dates.map((d) => (
                <option key={d}>{d}</option>
              ))}
            </select>
          </label>
          <label className="field">
            <span>Shortage cost / {unit.replace(/s$/, "")}</span>
            <input
              type="number"
              min={0.01}
              step={0.5}
              value={cu}
              onChange={(e) => setCu(Number(e.target.value))}
            />
          </label>
          <label className="field">
            <span>Waste cost / {unit.replace(/s$/, "")}</span>
            <input
              type="number"
              min={0.01}
              step={0.5}
              value={co}
              onChange={(e) => setCo(Number(e.target.value))}
            />
          </label>
          <div className="field">
            <label>
              <input type="checkbox" checked={capOn} onChange={(e) => setCapOn(e.target.checked)} />{" "}
              <span>Kitchen capacity</span>
            </label>
            <input
              type="range"
              min={0}
              max={maxCap}
              value={cap}
              disabled={!capOn}
              aria-label="Kitchen capacity"
              aria-valuetext={`${cap} ${unit}`}
              onChange={(e) => setCap(Number(e.target.value))}
            />
            <small className="num">{capOn ? `${cap} ${unit}` : "unlimited"}</small>
          </div>
        </div>
      )}

      {err && (
        <p className="callout bad" role="alert">
          {err.message}
        </p>
      )}

      {ok && a && (
        <section className="section" aria-labelledby="rec-h" aria-busy={preview.isFetching}>
          <header>
            <h2 id="rec-h">
              {ser?.key} · {t}
            </h2>
            <span className="label">
              {preview.isFetching ? "recalculating…" : `forecast origin ${a.forecast_origin}`}
            </span>
          </header>
          {a.stale && (
            <p className="callout warn" style={{ marginBottom: 16 }}>
              <span>
                <strong>Forecast is older than the workspace clock.</strong> It was made at{" "}
                {a.forecast_origin}; newer data is now visible. Re-run the forecast for a current decision.
              </span>
            </p>
          )}
          <div className="grid-2">
            <div>
              <div className="figures" aria-live="polite">
                <div className="figure">
                  <div className="label">Recommended</div>
                  <div className="value hero">
                    <span className="tick" key={a.recommended_qty}>
                      {a.recommended_qty}
                    </span>
                    <span className="unit">{unit}</span>
                  </div>
                </div>
                <div className="figure">
                  <div className="label">Critical ratio α</div>
                  <div className="value">{fmt(a.critical_ratio, 3)}</div>
                </div>
                <div className="figure">
                  <div className="label">Expected loss</div>
                  <div className="value">{money(a.expected_loss)}</div>
                </div>
              </div>
              <p style={{ margin: "16px 0", fontSize: "var(--text-sm)" }}>
                Shortage costs {fmt(cu, 2)} and waste {fmt(co, 2)}, so the plan targets the{" "}
                <b>{pct(a.critical_ratio)} quantile</b> of demand: α = cu / (cu + co).
              </p>
              {a.capacity_binding && (
                <p className="callout warn" style={{ marginBottom: 16 }}>
                  <span>
                    <strong>Capacity binds.</strong> Unconstrained optimum is {a.unconstrained_qty} {unit};
                    the best feasible quantity is {a.recommended_qty}.
                  </span>
                </p>
              )}
              <TableRegion label="Policy comparison">
                <table>
                  <thead>
                    <tr>
                      <th>Policy</th>
                      <th className="n">Prepare</th>
                      <th className="n">Expected loss</th>
                    </tr>
                  </thead>
                  <tbody>
                    {a.alternatives.map((x) => (
                      <tr key={x.policy}>
                        <td>{POLICY[x.policy] ?? x.policy}</td>
                        <td className="n">{x.qty}</td>
                        <td className="n">{money(x.expected_loss)}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </TableRegion>
              <div className="toolbar" style={{ marginTop: 16 }}>
                <label className="field">
                  <span>Quantity to prepare</span>
                  <input
                    type="number"
                    min={0}
                    value={override ?? a.recommended_qty}
                    onChange={(e) => setOverride(e.target.value === "" ? null : Number(e.target.value))}
                  />
                </label>
                <button
                  className="btn primary"
                  disabled={!canDecide || commit.isPending}
                  onClick={() => commit.mutate()}
                >
                  {commit.isPending ? "Saving…" : "Commit plan"}
                </button>
                {!canDecide && <span className="tag info">Role {me.role} cannot commit plans</span>}
              </div>
            </div>
            <figure className="chart-frame panel">
              <h3>Expected loss by quantity</h3>
              <CostCurve a={a} capacity={capOn ? cap : null} unit={unit} />
              <figcaption>{a.distribution.method}.</figcaption>
            </figure>
          </div>
        </section>
      )}

      {valid && runId && t && (
        <Allocation
          key={`${runId}-${t}`}
          me={me}
          base={{
            run_id: runId,
            model: m,
            target_date: t,
            shortage_cost: body.shortage_cost,
            excess_cost: body.excess_cost,
          }}
        />
      )}

      <section className="section" aria-labelledby="out-h">
        <header>
          <h2 id="out-h">Plans and simulated outcomes</h2>
        </header>
        <div className="grid-2 wide-first">
          <div>{plans.data && <Outcomes plans={plans.data} unit={unit} />}</div>
          <WorkedExample />
        </div>
      </section>
    </>
  );
}
