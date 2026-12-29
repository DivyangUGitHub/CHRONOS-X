import { useQuery } from "@tanstack/react-query";
import { useState } from "react";
import { api, type ExperimentParams, type ExperimentResult, type Me, type PolicyResult } from "../api/client";
import { useRuns, useSubmit } from "../api/hooks";
import { IntervalPlot } from "../components/plots";
import { TableRegion } from "../components/TableRegion";
import { ErrorNote, PageHead, RunPicker, Section, when } from "../components/ui";
import { fmt, money, pct } from "../lib/decision";
import { modelLabel } from "../lib/models";
import { useParam } from "../router";

const DECISION: Record<string, [string, string]> = {
  RECOMMEND_TREATMENT: ["good", "Treatment lowers simulated loss"],
  KEEP_CONTROL: ["warn", "Keep control: treatment costs more"],
  INCONCLUSIVE: ["info", "Inconclusive: the interval includes zero"],
  HOLD: ["bad", "Held: a validity check failed"],
};
const POLICY: Record<string, string> = {
  fixed_rule: "Fixed rule (same weekday + 10%)",
  naive_point: "Naive point forecast",
  median: "Median forecast",
  cost_aware: "Cost-aware quantile",
  constrained_stochastic: "Shared-capacity optimiser",
};

function Result({ id }: { id: string }) {
  const r = useQuery({
    queryKey: ["experiment", id],
    queryFn: () => api<ExperimentResult>(`/experiments/${id}/results`),
  }).data;
  if (!r) return <p className="loading">Loading results…</p>;
  const [cls, text] = DECISION[r.decision];
  const v = r.validity;
  const major = (x: { effect: number; low: number; high: number }) => ({
    value: x.effect / 100,
    low: x.low / 100,
    high: x.high / 100,
  });
  return (
    <Section
      id="res-h"
      title={r.hypothesis}
      note={`registered ${when(r.registered_at)} · analysed ${when(r.analysed_at)} UTC`}
    >
      <p>
        <span className={`tag ${cls}`}>{text}</span>
      </p>
      {r.blocked_by.map((b) => (
        <p className="callout bad" key={b}>
          {b}
        </p>
      ))}
      <div className="grid-2" style={{ marginTop: 16 }}>
        <div className="panel">
          <h3>Effect on mean daily loss per kitchen</h3>
          <IntervalPlot
            unit=""
            rows={[
              { name: "Randomized comparison", ...major(r.primary) },
              { name: "Paired replay (same random days)", ...major(r.paired_replay) },
            ]}
          />
          <p className="muted">
            Treatment minus control, currency units, {pct(1 - r.design.alpha)} intervals. Below zero favours
            treatment. p = {fmt(r.primary.p, 4)}. Secondary measures, Holm-adjusted: waste p ={" "}
            {fmt(r.secondary.waste.p_holm, 4)}, shortage p = {fmt(r.secondary.shortage.p_holm, 4)}.
          </p>
        </div>
        <div className="panel">
          <h3>Validity checks</h3>
          <TableRegion label="Validity checks">
            <table>
              <tbody>
                <tr>
                  <th scope="row">Kitchens analysed</th>
                  <td>
                    {r.clusters_analysed.control} control, {r.clusters_analysed.treatment} treatment (planned{" "}
                    {r.clusters_per_arm} each)
                  </td>
                </tr>
                <tr>
                  <th scope="row">Sample ratio</th>
                  <td>
                    p = {fmt(v.srm_p, 4)}; blocked below {v.srm_threshold}
                  </td>
                </tr>
                <tr>
                  <th scope="row">Missing outcomes</th>
                  <td>
                    {v.missing.control} vs {v.missing.treatment} days, p = {fmt(v.missing_p, 3)}
                  </td>
                </tr>
                <tr>
                  <th scope="row">Variability</th>
                  <td>
                    planned SD {money(v.planned_cluster_sd)}, observed {money(v.observed_cluster_sd)}
                  </td>
                </tr>
                <tr>
                  <th scope="row">Stopping rule</th>
                  <td>{r.stopping_rule}</td>
                </tr>
                <tr>
                  <th scope="row">Design digest</th>
                  <td className="num">{r.design_digest.slice(0, 16)}</td>
                </tr>
              </tbody>
            </table>
          </TableRegion>
        </div>
      </div>
    </Section>
  );
}

function PolicyReplay({ me }: { me: Me }) {
  const runs = useRuns<PolicyResult>("policy").data?.items ?? [];
  const [chosen, setChosen] = useState<string | null>(null);
  const [cap, setCap] = useState("");
  const id = chosen ?? runs[0]?.id ?? null;
  const run = runs.find((r) => r.id === id);
  const submit = useSubmit("/policy-comparisons", true, (r) => setChosen(r.id));
  const r = run?.state === "SUCCEEDED" ? run.result : null;
  return (
    <Section
      id="pol-h"
      title="Policy replay on past days"
      note="simulated latent demand · identical days for every policy"
    >
      <form
        className="toolbar"
        onSubmit={(e) => {
          e.preventDefault();
          submit.mutate({ capacity: cap ? Number(cap) : null });
        }}
      >
        <label className="field">
          <span>Shared capacity (optional)</span>
          <input type="number" min={1} value={cap} onChange={(e) => setCap(e.target.value)} />
        </label>
        <button className="btn" disabled={!me.permissions.includes("forecast") || submit.isPending}>
          Replay policies
        </button>
        <RunPicker runs={runs} value={id} onChange={setChosen} />
      </form>
      <ErrorNote error={submit.error} />
      {r && (
        <TableRegion label="Policy comparison on past days">
          <table>
            <caption>
              {r.days} days from {r.origins[0]}, {r.sites.length} sites, shortage {money(r.shortage_cost)},
              waste {money(r.excess_cost)}
              {r.capacity ? `, shared capacity ${r.capacity}` : ""}. {r.interval}. Regret compares with a
              planner that knows demand.
            </caption>
            <thead>
              <tr>
                <th>Policy</th>
                <th>Forecast</th>
                <th className="n">Mean loss</th>
                <th className="n">vs fixed rule</th>
                <th className="n">Regret</th>
                <th className="n">Waste</th>
                <th className="n">Shortage</th>
                <th className="n">Fill rate</th>
              </tr>
            </thead>
            <tbody>
              {r.table.map((x) => (
                <tr key={x.model + x.policy}>
                  <td>{POLICY[x.policy] ?? x.policy}</td>
                  <td>{x.model === "none" ? "—" : modelLabel(x.model)}</td>
                  <td className="n">{money(x.mean_loss)}</td>
                  <td className="n">
                    {x.vs_fixed_rule
                      ? `${money(x.vs_fixed_rule.mean)} [${money(x.vs_fixed_rule.low)}, ${money(x.vs_fixed_rule.high)}]`
                      : "—"}
                  </td>
                  <td className="n">{money(x.mean_regret)}</td>
                  <td className="n">{fmt(x.waste, 0)}</td>
                  <td className="n">{fmt(x.shortage, 0)}</td>
                  <td className="n">{pct(x.fill_rate)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </TableRegion>
      )}
    </Section>
  );
}

export function Experiments({ me }: { me: Me }) {
  const can = me.permissions.includes("simulate");
  const [id, setId] = useParam("run");
  const runs = useRuns<unknown, ExperimentParams>("experiment").data?.items ?? [];
  const runId = id ?? runs[0]?.id ?? null;
  const run = runs.find((r) => r.id === runId);
  const submit = useSubmit("/experiments", false, (r) => setId(r.id));
  const [f, setF] = useState({
    hypothesis:
      "Cost-aware preparation lowers mean daily loss per kitchen compared with the median forecast.",
    control_policy: "median",
    treatment_policy: "cost_aware",
    sd: 15,
    mde: 9,
    days: 28,
    broken: false,
  });
  // The same normal approximation the server freezes into the design (two-sided 5%, 80% power).
  const need = Math.max(4, Math.ceil(2 * ((2.8016 * f.sd) / f.mde) ** 2) + 1);
  const policy = (k: "control_policy" | "treatment_policy", label: string) => (
    <label className="field">
      <span>{label}</span>
      <select value={f[k]} onChange={(e) => setF({ ...f, [k]: e.target.value })}>
        {["fixed_rule", "median", "cost_aware"].map((p) => (
          <option key={p} value={p}>
            {POLICY[p]}
          </option>
        ))}
      </select>
    </label>
  );
  const num = (k: "sd" | "mde" | "days", label: string, min: number, max: number) => (
    <label className="field">
      <span>{label}</span>
      <input
        type="number"
        required
        min={min}
        max={max}
        step={k === "days" ? 1 : 0.5}
        value={f[k]}
        onChange={(e) => setF({ ...f, [k]: Number(e.target.value) })}
      />
    </label>
  );
  return (
    <>
      <PageHead title="Experiments">
        Randomize whole simulated kitchens, because sites that share a kitchen affect each other. The design
        is stored before any outcome exists.
      </PageHead>
      <form
        className="toolbar"
        aria-label="Register an experiment"
        onSubmit={(e) => {
          e.preventDefault();
          submit.mutate({
            hypothesis: f.hypothesis,
            control_policy: f.control_policy,
            treatment_policy: f.treatment_policy,
            cluster_sd: f.sd * 100,
            mde: f.mde * 100,
            days: f.days,
            broken_assignment: f.broken ? 0.4 : 0,
          });
        }}
      >
        <label className="field wide">
          <span>Hypothesis</span>
          <input
            type="text"
            required
            minLength={10}
            maxLength={500}
            value={f.hypothesis}
            onChange={(e) => setF({ ...f, hypothesis: e.target.value })}
          />
        </label>
        {policy("control_policy", "Control")}
        {policy("treatment_policy", "Treatment")}
        {num("sd", "SD between kitchens", 0.5, 1000)}
        {num("mde", "Smallest effect of interest", 0.5, 1000)}
        {num("days", "Days", 7, 90)}
        <label className="check">
          <input
            type="checkbox"
            checked={f.broken}
            onChange={(e) => setF({ ...f, broken: e.target.checked })}
          />{" "}
          Inject broken assignment
        </label>
        <button className="btn primary" disabled={!can || submit.isPending}>
          Register & simulate
        </button>
        <small className="muted">{need} kitchens per arm for 80% power at 5%</small>
        {!can && <span className="tag info">Role {me.role}: view only</span>}
      </form>
      <ErrorNote error={submit.error} />
      <div className="toolbar">
        <RunPicker
          runs={runs}
          value={runId}
          onChange={setId}
          describe={(r) => r.params.hypothesis.slice(0, 48)}
        />
      </div>
      {!runs.length && <div className="empty">No experiment registered yet.</div>}
      {run?.state === "SUCCEEDED" && <Result id={run.id} />}
      <PolicyReplay me={me} />
    </>
  );
}
