import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useMemo, useState } from "react";
import { api, type DriftView, type Me, post, type Registry } from "../api/client";
import { TERMINAL, useRuns, useSubmit } from "../api/hooks";
import { LinePlot } from "../components/plots";
import { Mark } from "../components/icons";
import { TableRegion } from "../components/TableRegion";
import { ErrorNote, PageHead, RunPicker, Section, when } from "../components/ui";
import { fmt, pct } from "../lib/decision";
import { modelLabel } from "../lib/models";
import { Link } from "../router";

const MEANING: Record<string, [string, string]> = {
  HEALTHY: ["good", "No active signals."],
  WATCH: ["warn", "Signals exist, but no persistent rise in forecast loss."],
  DEGRADED: ["bad", "Forecast loss rose and stayed high. A challenger can be trained."],
  TRAINING: ["info", "A challenger is being trained and shadowed."],
  SHADOW: ["info", "A challenger is being compared on shadow days."],
  REVIEW: ["warn", "A challenger met every rule and waits for a reviewer."],
  PROMOTED: ["good", "A reviewed challenger is now the champion."],
  ROLLED_BACK: ["warn", "The previous champion was restored."],
  PAUSED: ["warn", "Adaptation is stopped until a person resumes it."],
};

function Challenger({ me, registry }: { me: Me; registry: Registry }) {
  const [model, setModel] = useState("lightgbm");
  const [strategy, setStrategy] = useState("expanding");
  const qc = useQueryClient();
  const submit = useSubmit("/challengers", true, () => qc.invalidateQueries({ queryKey: ["drift"] }));
  const can = me.permissions.includes("train");
  return (
    <>
      <form
        className="toolbar"
        aria-label="Train a challenger"
        onSubmit={(e) => {
          e.preventDefault();
          submit.mutate({ model, strategy });
        }}
      >
        <label className="field">
          <span>Model</span>
          <select value={model} onChange={(e) => setModel(e.target.value)}>
            {registry.families.map((m) => (
              <option key={m} value={m}>
                {modelLabel(m)}
              </option>
            ))}
          </select>
        </label>
        <label className="field">
          <span>Update strategy</span>
          <select value={strategy} onChange={(e) => setStrategy(e.target.value)}>
            {registry.strategies.map((x) => (
              <option key={x}>{x}</option>
            ))}
          </select>
        </label>
        <button className="btn primary" disabled={!can || submit.isPending}>
          Train and shadow
        </button>
        {!can && <span className="tag info">Needs the ML engineer role</span>}
      </form>
      <ErrorNote error={submit.error} />
    </>
  );
}

export function Drift({ me }: { me: Me }) {
  const qc = useQueryClient();
  const drift = useQuery({ queryKey: ["drift"], queryFn: () => api<DriftView>("/drift") });
  const registry = useQuery({ queryKey: ["models"], queryFn: () => api<Registry>("/models") }).data;
  const jobs = [
    ...(useRuns<unknown>("monitor").data?.items ?? []),
    ...(useRuns<unknown>("challenger").data?.items ?? []),
  ].sort((a, b) => b.created_at.localeCompare(a.created_at));
  const active = jobs.filter((j) => !TERMINAL.includes(j.state)).length;
  const [seen, setSeen] = useState(active);
  if (seen !== active) {
    setSeen(active); // a job started or ended: the state below is stale
    queueMicrotask(() => {
      qc.invalidateQueries({ queryKey: ["drift"] });
      qc.invalidateQueries({ queryKey: ["models"] });
    });
  }
  const [job, setJob] = useState<string | null>(null);
  const [reason, setReason] = useState("");
  const monitor = useSubmit("/monitoring");
  const switchState = useMutation({
    mutationFn: (action: "pause" | "resume") => post(`/adaptation/${action}`, { reason }),
    onSuccess: () => {
      setReason("");
      qc.invalidateQueries({ queryKey: ["drift"] });
    },
  });
  const d = drift.data;
  const m = d?.latest;
  const plots = useMemo(
    () =>
      m && {
        loss: [{ name: "Mean scaled error, all series", tone: "observed" as const, data: m.daily }],
        stat: [{ name: "Page-Hinkley statistic", tone: "forecast" as const, data: m.statistic }],
      },
    [m],
  );
  const limit = useMemo(() => (m?.threshold ? { value: m.threshold, name: "alarm" } : undefined), [m]);
  if (!d)
    return (
      <>
        <PageHead title="Drift">Monitoring of the approved champion.</PageHead>
        <ErrorNote error={drift.error} />
      </>
    );
  const [cls, text] = MEANING[d.state];
  const canPause = me.permissions.includes("pause_adaptation");

  return (
    <>
      <PageHead
        title="Drift"
        action={
          <button
            className="btn primary"
            disabled={
              !me.permissions.includes("train") || !registry?.champion_id || monitor.isPending || active > 0
            }
            onClick={() => monitor.mutate({})}
          >
            Run monitoring
          </button>
        }
      >
        The champion&apos;s past forecasts are joined to demand reports as they arrive. An input change alone
        does not prove that the model got worse.
      </PageHead>
      <ErrorNote error={monitor.error ?? switchState.error} />
      <Section
        id="state-h"
        title={
          <>
            State <span className={`tag ${cls}`}>{d.state.toLowerCase().replace("_", " ")}</span>
          </>
        }
        note={d.monitored_through ? `monitored through ${d.monitored_through}` : "never monitored"}
      >
        <p>{text}</p>
        {!registry?.champion_id && (
          <p className="callout" style={{ marginTop: 12 }}>
            No champion is approved yet. Train a challenger here, then propose it in the{" "}
            <Link to="/registry">registry</Link>.
          </p>
        )}
        <form
          className="toolbar"
          style={{ marginTop: 16 }}
          onSubmit={(e) => {
            e.preventDefault();
            switchState.mutate(d.state === "PAUSED" ? "resume" : "pause");
          }}
        >
          <label className="field wide">
            <span>Reason</span>
            <input
              type="text"
              required
              minLength={3}
              maxLength={500}
              disabled={!canPause}
              value={reason}
              onChange={(e) => setReason(e.target.value)}
            />
          </label>
          <button className="btn" disabled={!canPause || switchState.isPending}>
            {d.state === "PAUSED" ? "Resume adaptation" : "Pause adaptation"}
          </button>
        </form>
      </Section>

      {m && plots && (
        <>
          <div className="figures section">
            {[
              ["Champion", `v${m.version} ${m.model}`],
              ["Coverage of 80% interval", pct(m.coverage_80)],
              [
                "Scaled error, lead 1 / 7",
                `${fmt(m.by_lead["1"]?.scaled_error, 2)} / ${fmt(m.by_lead["7"]?.scaled_error, 2)}`,
              ],
              ["Labels missing", pct(m.missing_share)],
            ].map(([k, v]) => (
              <div className="figure" key={k}>
                <div className="label">{k}</div>
                <div className="value">{v}</div>
              </div>
            ))}
          </div>
          <div className="grid-2 section">
            <figure className="chart-frame panel">
              <h3>Forecast loss as labels matured</h3>
              <LinePlot
                lines={plots.loss}
                unit="× naive"
                label={`Daily mean scaled error over ${m.daily.length} days. Above 1 is worse than the seasonal naive in training.`}
              />
              <figcaption>
                Uses the first report of each day. {m.restated_changes} days were corrected later.
              </figcaption>
            </figure>
            <figure className="chart-frame panel">
              <h3>Evidence of a lasting increase</h3>
              {m.statistic.length ? (
                <LinePlot
                  lines={plots.stat}
                  unit=""
                  threshold={limit}
                  label={`Page-Hinkley statistic over ${m.tested_days} tested days, alarm level ${fmt(m.threshold, 1)}. ${m.alarms.length ? `First alarm ${m.alarms[0].period}.` : "No alarm."}`}
                />
              ) : (
                <p className="muted">{m.status}</p>
              )}
              <figcaption>
                The alarm level comes from the first {m.reference_days} days, set for about 1% false alarms.
              </figcaption>
            </figure>
          </div>
          <Section id="in-h" title="Input change by series" note="last 28 days against training">
            <TableRegion label="Input change">
              <table>
                <caption>
                  PSI alarms at the larger of 0.25 and its own 99% noise level. Wasserstein distance is in
                  training standard deviations.
                </caption>
                <thead>
                  <tr>
                    <th>Series</th>
                    <th className="n">PSI</th>
                    <th className="n">Alarm at</th>
                    <th className="n">Wasserstein</th>
                    <th className="n">Missing</th>
                    <th>Reading</th>
                  </tr>
                </thead>
                <tbody>
                  {m.inputs.map((x) => (
                    <tr key={x.series}>
                      <td>{x.series}</td>
                      <td className="n">{fmt(x.psi, 2)}</td>
                      <td className="n">{fmt(x.threshold, 2)}</td>
                      <td className="n">{fmt(x.wasserstein, 2)}</td>
                      <td className="n">{pct(x.missing_share)}</td>
                      <td>
                        {x.psi > x.threshold ? (
                          <span className="tag warn">
                            <Mark name="warn" /> shifted
                          </span>
                        ) : (
                          <span className="tag good">
                            <Mark name="ok" /> usual
                          </span>
                        )}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </TableRegion>
          </Section>
        </>
      )}

      <Section
        id="ch-h"
        title="Train a challenger"
        note={`${d.retrains_used} of ${d.limits.max_retrains} retrainings used`}
      >
        {registry && <Challenger me={me} registry={registry} />}
        {jobs.length > 0 && (
          <div className="toolbar">
            <RunPicker runs={jobs} value={job ?? jobs[0].id} onChange={setJob} describe={(r) => r.kind} />
          </div>
        )}
      </Section>

      <div className="grid-2 section">
        <div>
          <h3>Signals</h3>
          {d.events.length ? (
            <TableRegion label="Drift signals">
              <table>
                <thead>
                  <tr>
                    <th>Day</th>
                    <th>Signal</th>
                    <th>Scope</th>
                    <th className="n">Value</th>
                    <th className="n">Limit</th>
                  </tr>
                </thead>
                <tbody>
                  {d.events.map((e) => (
                    <tr key={e.id}>
                      <td className="num">{e.period}</td>
                      <td>
                        {e.detector.replaceAll("_", " ")} <span className="muted">{e.kind}</span>
                      </td>
                      <td>
                        {e.series ?? "all series"} · v{e.version}
                      </td>
                      <td className="n">{fmt(e.statistic, 2)}</td>
                      <td className="n">{fmt(e.threshold, 3)}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </TableRegion>
          ) : (
            <p className="muted">No signals recorded.</p>
          )}
        </div>
        <div>
          <h3>State history</h3>
          {d.transitions.length ? (
            <ol className="log" aria-label="State history" tabIndex={0}>
              {d.transitions.map((t) => (
                <li key={t.id}>
                  {when(t.created_at)} {t.from} → {t.to} ({t.actor}): {t.reason}
                </li>
              ))}
            </ol>
          ) : (
            <p className="muted">No transitions yet.</p>
          )}
        </div>
      </div>
    </>
  );
}
