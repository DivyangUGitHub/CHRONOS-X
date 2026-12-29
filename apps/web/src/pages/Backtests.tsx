import { useQuery } from "@tanstack/react-query";
import { useMemo, useState } from "react";
import { api, type Fold, type Me, type Registry } from "../api/client";
import { TERMINAL, useExport, useRun, useRuns, useSubmit } from "../api/hooks";
import { Leaderboard } from "../components/Leaderboard";
import { LinePlot } from "../components/plots";
import { TableRegion } from "../components/TableRegion";
import { ErrorNote, PageHead, RunPicker, Section } from "../components/ui";
import { fmt } from "../lib/decision";
import { modelLabel } from "../lib/models";
import { useParam } from "../router";

const DEFAULT = ["seasonal_naive", "ets", "gbt_quantile", "lightgbm"];

function Folds({ runId, model, keys }: { runId: string; model: string; keys: string[] }) {
  const [chosen, setSeries] = useState<string | null>(null);
  const series = chosen && keys.includes(chosen) ? chosen : keys[0];
  const folds = useQuery({
    queryKey: ["folds", runId, series, model],
    queryFn: () => api<{ folds: Fold[] }>(`/runs/${runId}/folds?${new URLSearchParams({ series, model })}`),
  });
  const rows = useMemo(
    () =>
      (folds.data?.folds ?? []).flatMap((f) =>
        f.targets.map((t, i) => ({
          t,
          origin: f.origin,
          lead: f.leads[i],
          y: f.actual[i],
          p: f.p50[i],
          lo: f.p10?.[i] ?? null,
          hi: f.p90?.[i] ?? null,
        })),
      ),
    [folds.data],
  );
  const lines = useMemo(
    () => [
      {
        name: "Observed later",
        tone: "observed" as const,
        data: rows.map((r) => [r.t, r.y] as [string, number]),
      },
      {
        name: "Forecast median",
        tone: "forecast" as const,
        dashed: true,
        data: rows.map((r) => [r.t, r.p] as [string, number]),
      },
    ],
    [rows],
  );
  return (
    <Section id="folds-h" title={`Raw errors: ${modelLabel(model)}`} note="each origin saw only its own past">
      <div className="toolbar">
        <label className="field">
          <span>Series</span>
          <select value={series} onChange={(e) => setSeries(e.target.value)}>
            {keys.map((k) => (
              <option key={k}>{k}</option>
            ))}
          </select>
        </label>
      </div>
      <ErrorNote error={folds.error} />
      {rows.length > 0 && (
        <>
          <LinePlot
            lines={lines}
            unit="demand"
            label={`${series}: observed demand and ${modelLabel(model)} median over ${folds.data!.folds.length} backtest origins.`}
          />
          <details className="data-view">
            <summary>Show {rows.length} scored days</summary>
            <TableRegion label="Backtest rows">
              <table>
                <thead>
                  <tr>
                    <th>Origin</th>
                    <th>Target</th>
                    <th className="n">Lead</th>
                    <th className="n">Observed</th>
                    <th className="n">P50</th>
                    <th className="n">P10–P90</th>
                    <th className="n">Error</th>
                  </tr>
                </thead>
                <tbody>
                  {rows.map((r) => (
                    <tr key={`${r.origin}-${r.t}`}>
                      <td className="num">{r.origin}</td>
                      <td className="num">{r.t}</td>
                      <td className="n">{r.lead}</td>
                      <td className="n">{fmt(r.y, 0)}</td>
                      <td className="n">{fmt(r.p)}</td>
                      <td className="n">
                        {fmt(r.lo, 0)}–{fmt(r.hi, 0)}
                      </td>
                      <td className="n">{fmt(r.p - r.y)}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </TableRegion>
          </details>
        </>
      )}
    </Section>
  );
}

export function Backtests({ me }: { me: Me }) {
  const can = me.permissions.includes("forecast");
  const [runParam, setRun] = useParam("run");
  const [model, setModel] = useParam("model");
  const [picked, setPicked] = useState(DEFAULT);
  const [horizon, setHorizon] = useState(7);
  const [origins, setOrigins] = useState(6);
  const [blend, setBlend] = useState(true);
  const families =
    useQuery({ queryKey: ["models"], queryFn: () => api<Registry>("/models") }).data?.families ?? DEFAULT;
  const runs = useRuns("backtest").data?.items ?? [];
  const runId = runParam ?? runs[0]?.id ?? null;
  const run = useRun(runId).data;
  const submit = useSubmit("/backtests", true, (r) => setRun(r.id));
  const repeat = useSubmit("/backtests", false, (r) => setRun(r.id));
  const save = useExport();
  const result = run?.state === "SUCCEEDED" ? run.result : null;
  const busy = !!run && !TERMINAL.includes(run.state);

  return (
    <>
      <PageHead title="Backtests">
        Compare model families on the same past evenings. A model earns its place only by beating the weekly
        baseline here.
      </PageHead>
      <form
        className="toolbar"
        aria-label="New backtest"
        onSubmit={(e) => {
          e.preventDefault();
          submit.mutate({
            models: picked,
            horizon_days: horizon,
            backtest_origins: origins,
            ensembles: blend && picked.length > 1,
          });
        }}
      >
        <fieldset className="checks">
          <legend>Models</legend>
          {families.map((m) => (
            <label key={m}>
              <input
                type="checkbox"
                checked={picked.includes(m)}
                onChange={(e) => setPicked(e.target.checked ? [...picked, m] : picked.filter((x) => x !== m))}
              />
              {modelLabel(m)}
            </label>
          ))}
        </fieldset>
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
          <span>Weekly origins</span>
          <select value={origins} onChange={(e) => setOrigins(Number(e.target.value))}>
            {[2, 4, 6, 8, 12].map((h) => (
              <option key={h}>{h}</option>
            ))}
          </select>
        </label>
        <label className="check">
          <input type="checkbox" checked={blend} onChange={(e) => setBlend(e.target.checked)} /> Score
          ensembles
        </label>
        <button className="btn primary" disabled={!can || !picked.length || submit.isPending}>
          {submit.isPending ? "Submitting…" : "Freeze snapshot & compare"}
        </button>
        {!can && <span className="tag info">Role {me.role}: view only</span>}
      </form>
      <ErrorNote error={submit.error ?? repeat.error ?? save.error} />
      <div className="toolbar">
        <RunPicker
          runs={runs}
          value={runId}
          onChange={setRun}
          describe={(r) => `${r.params.models.length} models · ${r.params.horizon_days}d`}
        />
        {run && result && (
          <>
            <button
              className="btn"
              disabled={!can || repeat.isPending}
              onClick={() => {
                const { snapshot_id, models, horizon_days, backtest_origins, ensembles, seed, series_ids } =
                  run.params;
                repeat.mutate({
                  snapshot_id,
                  models,
                  horizon_days,
                  backtest_origins,
                  ensembles,
                  seed,
                  series_ids,
                });
              }}
            >
              Reproduce from the same snapshot
            </button>
            {me.permissions.includes("export") && (
              <button
                className="btn"
                disabled={save.isPending}
                onClick={() => save.mutate({ run_id: run.id, kind: "metrics" })}
              >
                Export metrics CSV
              </button>
            )}
          </>
        )}
      </div>
      {!runs.length && <div className="empty">No backtest yet. Choose models above to start one.</div>}
      {busy && (
        <p className="loading" role="status">
          Backtest is {run.state.toLowerCase()}. It continues if you leave this page.
        </p>
      )}
      {run && result && (
        <>
          <Section
            id="lb-h"
            title="Leaderboard"
            note={`${result.backtest_origins.length} origins · ${result.backtest_origins[0]} → ${result.backtest_origins.at(-1)} · snapshot ${result.snapshot_digest.slice(0, 12)}`}
          >
            <Leaderboard
              result={result}
              picked={model}
              onPick={me.permissions.includes("read") ? setModel : undefined}
            />
            {[...result.failures, ...result.notes].length > 0 && (
              <details className="data-view">
                <summary>
                  {result.failures.length} failures, {result.notes.length} notes
                </summary>
                <ul>
                  {[...result.failures, ...result.notes].map((n, i) => (
                    <li key={i}>{n}</li>
                  ))}
                </ul>
              </details>
            )}
          </Section>
          {model && model in result.models && (
            <Folds runId={run.id} model={model} keys={Object.keys(result.series)} />
          )}
        </>
      )}
    </>
  );
}
