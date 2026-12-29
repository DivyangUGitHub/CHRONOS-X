import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { api, type Me, post, type Registry as View, type Version } from "../api/client";
import { TableRegion } from "../components/TableRegion";
import { ErrorNote, PageHead, Section, when } from "../components/ui";
import { fmt, pct } from "../lib/decision";
import { inputLabel, modelLabel } from "../lib/models";
import { Link, useParam } from "../router";

const TONE: Record<string, string> = { CHAMPION: "good", REVIEW: "warn", REJECTED: "bad" };

function Evidence({ v }: { v: Version }) {
  const e = v.evidence;
  if (!e) return <p className="callout">Trained without a shadow comparison, so it cannot be proposed.</p>;
  return (
    <>
      <p className={`callout ${e.decision === "REJECT" ? "bad" : e.decision === "HOLD" ? "warn" : ""}`}>
        <span>
          <strong>
            {{ REVIEW: "Eligible for review", HOLD: "Held", REJECT: "Rejected by the rules" }[e.decision]}
          </strong>
          {e.reasons.join("; ")}.
        </span>
      </p>
      {e.metric && e.coverage_80 && e.segments && (
        <TableRegion label="Shadow comparison">
          <table>
            <caption>
              {e.pairs} paired days from {e.shadow?.join(" to ")}, scored on the first report. 95% interval of
              the daily difference: {fmt(e.metric.daily_difference_ci[0], 3)} to{" "}
              {fmt(e.metric.daily_difference_ci[1], 3)}, from about {e.metric.independent_blocks} independent
              weeks. Incumbent: {e.incumbent}.
            </caption>
            <thead>
              <tr>
                <th>Measure</th>
                <th className="n">Incumbent</th>
                <th className="n">This version</th>
                <th className="n">Change</th>
              </tr>
            </thead>
            <tbody>
              <tr>
                <td>Scaled interval score (primary)</td>
                <td className="n">{fmt(e.metric.champion, 3)}</td>
                <td className="n">{fmt(e.metric.challenger, 3)}</td>
                <td className="n">{fmt(e.metric.relative_change * 100)}%</td>
              </tr>
              <tr>
                <td>Coverage of 80% interval</td>
                <td className="n">{pct(e.coverage_80.champion)}</td>
                <td className="n">{pct(e.coverage_80.challenger)}</td>
                <td className="n">—</td>
              </tr>
              {Object.entries(e.segments).map(([k, x]) => (
                <tr key={k}>
                  <td>{k}, interval score</td>
                  <td className="n">—</td>
                  <td className="n">—</td>
                  <td className="n">{fmt(x * 100)}%</td>
                </tr>
              ))}
            </tbody>
          </table>
        </TableRegion>
      )}
      {e.inputs && (
        <TableRegion label="Inputs the model relies on">
          <table>
            <caption>
              How much worse the forecast score became in the shadow period when one input was shuffled.
              Related inputs share the credit, and this does not say what causes demand.
            </caption>
            <thead>
              <tr>
                <th>Input</th>
                <th className="n">Score gets worse by</th>
              </tr>
            </thead>
            <tbody>
              {Object.entries(e.inputs)
                .sort((a, b) => b[1] - a[1])
                .slice(0, 8)
                .map(([k, x]) => (
                  <tr key={k}>
                    <td>{inputLabel(k)}</td>
                    <td className="n">{fmt(x * 100)}%</td>
                  </tr>
                ))}
            </tbody>
          </table>
        </TableRegion>
      )}
    </>
  );
}

export function Registry({ me }: { me: Me }) {
  const qc = useQueryClient();
  const q = useQuery({ queryKey: ["models"], queryFn: () => api<View>("/models") });
  const [picked, setPicked] = useParam("version");
  const [reason, setReason] = useState("");
  const act = useMutation({
    mutationFn: ({ path, body }: { path: string; body?: unknown }) => post<{ outcome?: string }>(path, body),
    onSettled: () => {
      setReason("");
      qc.invalidateQueries({ queryKey: ["models"] });
      qc.invalidateQueries({ queryKey: ["drift"] });
    },
  });
  const items = q.data?.items ?? [];
  const v = items.find((x) => x.id === picked) ?? items.find((x) => x.state === "REVIEW") ?? items[0];
  const approvals = q.data?.approvals.filter((a) => a.version_id === v?.id) ?? [];
  const pending = approvals.find((a) => a.decision === "PENDING");
  const can = (x: string) => me.permissions.includes(x);
  const own = pending?.requested_by === me.display_name;
  const decide = (decision: "approve" | "reject") =>
    act.mutate({
      path: "/approvals",
      body: {
        approval_id: pending!.id,
        decision,
        artifact_digest: pending!.artifact_digest,
        evidence_digest: pending!.evidence_digest,
        reason,
      },
    });
  const isChampion = v?.id === q.data?.champion_id;
  return (
    <>
      <PageHead title="Model registry">
        A version becomes champion only when its shadow evidence meets every rule and a second person approves
        that exact artifact.
      </PageHead>
      <ErrorNote error={q.error ?? act.error} />
      {act.data?.outcome && (
        <p className={`callout ${act.data.outcome === "rolled_back" ? "bad" : ""}`} role="status">
          {
            {
              promoted: "Promoted. New forecasts can use this champion.",
              rejected: "Rejected. The champion is unchanged.",
              rolled_back:
                "The artifact failed its check after the switch, so the earlier champion was restored.",
            }[act.data.outcome]
          }
        </p>
      )}
      {q.data && !items.length && (
        <div className="empty">
          No versions yet. <Link to="/drift">Train a challenger</Link>
        </div>
      )}
      {items.length > 0 && (
        <Section id="ver-h" title="Versions">
          <TableRegion label="Model versions">
            <table>
              <thead>
                <tr>
                  <th>Version</th>
                  <th>Model</th>
                  <th>State</th>
                  <th>Strategy</th>
                  <th>Trained through</th>
                  <th>Shadow result</th>
                  <th>By</th>
                  <th>Artifact</th>
                  <th />
                </tr>
              </thead>
              <tbody>
                {items.map((x) => (
                  <tr key={x.id} className={x.id === v?.id ? "selected" : undefined}>
                    <td className="num">v{x.number}</td>
                    <td>{modelLabel(x.model)}</td>
                    <td>
                      <span className={`tag ${TONE[x.state] ?? "info"}`}>{x.state.toLowerCase()}</span>
                    </td>
                    <td>{x.strategy}</td>
                    <td className="num">{x.trained_through}</td>
                    <td>
                      {x.evidence
                        ? x.evidence.metric
                          ? `${fmt(x.evidence.metric.relative_change * 100)}% vs incumbent`
                          : x.evidence.decision.toLowerCase()
                        : "none"}
                    </td>
                    <td>{x.created_by}</td>
                    <td className="num">{x.artifact_digest.slice(0, 12)}</td>
                    <td>
                      <button
                        className="btn quiet"
                        aria-pressed={x.id === v?.id}
                        onClick={() => setPicked(x.id)}
                      >
                        Open<span className="visually-hidden"> version {x.number}</span>
                      </button>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </TableRegion>
        </Section>
      )}
      {v && (
        <Section
          id="ev-h"
          title={`v${v.number} evidence`}
          note={`snapshot ${v.snapshot_id.slice(0, 8)} · evidence ${v.evidence_digest?.slice(0, 12) ?? "none"}`}
        >
          <Evidence v={v} />
          <div style={{ marginTop: 16 }}>
            {v.state === "SHADOW" && v.evidence?.decision === "REVIEW" && (
              <button
                className="btn primary"
                disabled={!can("propose") || act.isPending}
                onClick={() => act.mutate({ path: `/models/${v.id}/propose` })}
              >
                Propose for review
              </button>
            )}
            {(pending || (isChampion && q.data?.previous_id)) && (
              <form
                className="toolbar"
                onSubmit={(e) => {
                  e.preventDefault();
                  const how = (e.nativeEvent as SubmitEvent).submitter?.getAttribute("value");
                  if (how === "rollback") act.mutate({ path: `/models/${v.id}/rollback`, body: { reason } });
                  else decide(how === "reject" ? "reject" : "approve");
                }}
              >
                <label className="field wide">
                  <span>Reason for the record</span>
                  <input
                    type="text"
                    required
                    minLength={3}
                    maxLength={500}
                    value={reason}
                    disabled={!can("approve")}
                    onChange={(e) => setReason(e.target.value)}
                  />
                </label>
                {pending ? (
                  <>
                    <button
                      className="btn primary"
                      value="approve"
                      disabled={!can("approve") || own || act.isPending}
                    >
                      Approve this artifact
                    </button>
                    <button className="btn" value="reject" disabled={!can("approve") || own || act.isPending}>
                      Reject
                    </button>
                    <small className="muted">
                      Requested by {pending.requested_by}, expires {when(pending.expires_at)} UTC
                    </small>
                  </>
                ) : (
                  <button className="btn" value="rollback" disabled={!can("approve") || act.isPending}>
                    Roll back to the previous champion
                  </button>
                )}
                {!can("approve") && <span className="tag info">Needs the reviewer role</span>}
              </form>
            )}
          </div>
          {approvals.length > 0 && (
            <TableRegion label="Approval history">
              <table>
                <thead>
                  <tr>
                    <th>Decision</th>
                    <th>Requested by</th>
                    <th>Decided by</th>
                    <th>When (UTC)</th>
                    <th>Reason</th>
                  </tr>
                </thead>
                <tbody>
                  {approvals.map((a) => (
                    <tr key={a.id}>
                      <td>{a.decision.toLowerCase()}</td>
                      <td>{a.requested_by}</td>
                      <td>{a.decided_by ?? "—"}</td>
                      <td className="num">{when(a.decided_at ?? a.created_at)}</td>
                      <td>{a.reason ?? ""}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </TableRegion>
          )}
        </Section>
      )}
    </>
  );
}
