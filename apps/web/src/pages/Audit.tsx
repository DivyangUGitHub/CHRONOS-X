import { useInfiniteQuery, useQuery } from "@tanstack/react-query";
import { api, type AuditPage } from "../api/client";
import { TableRegion } from "../components/TableRegion";
import { ErrorNote, PageHead } from "../components/ui";
import { fmt } from "../lib/decision";
import { useParam } from "../router";

interface Integrity {
  status: "INTACT" | "MODIFIED" | "NO_CHECKPOINT" | "INVALID_CHECKPOINT";
  message?: string;
  events?: number;
  found?: number;
  checkpoint_at?: string;
}

export function Audit() {
  const [action, setAction] = useParam("action");
  const [outcome, setOutcome] = useParam("outcome");
  const q = useInfiniteQuery({
    queryKey: ["audit", action, outcome],
    initialPageParam: null as number | null,
    queryFn: ({ pageParam }) => {
      const p = new URLSearchParams(
        Object.entries({ action, outcome, before: pageParam }).flatMap(([k, v]) =>
          v ? [[k, String(v)]] : [],
        ),
      );
      return api<AuditPage>(`/audit?${p}`);
    },
    getNextPageParam: (last) => last.next_cursor,
  });
  const check = useQuery({
    queryKey: ["integrity"],
    queryFn: () => api<Integrity>("/audit/integrity"),
    enabled: false,
  });
  const rows = q.data?.pages.flatMap((p) => p.items) ?? [];
  const c = check.data;
  return (
    <>
      <PageHead
        title="Audit trail"
        action={
          <button className="btn" disabled={check.isFetching} onClick={() => check.refetch()}>
            Check integrity
          </button>
        }
      >
        Who did what in this workspace. Entries are append-only and hold no data rows or secrets.
      </PageHead>
      <ErrorNote error={q.error ?? check.error} />
      {c && (
        <p
          className={`callout ${c.status === "INTACT" ? "" : c.status === "NO_CHECKPOINT" ? "warn" : "bad"}`}
          role="status"
        >
          <span>
            <strong>
              {
                {
                  INTACT: "Matches the signed checkpoint",
                  MODIFIED: "Differs from the signed checkpoint",
                  NO_CHECKPOINT: "No checkpoint yet",
                  INVALID_CHECKPOINT: "The checkpoint itself is not valid",
                }[c.status]
              }
            </strong>
            {c.message ??
              `${fmt(c.found, 0)} of ${fmt(c.events, 0)} events found, checkpoint from ${c.checkpoint_at?.slice(0, 16).replace("T", " ")} UTC.`}
          </span>
        </p>
      )}
      <div className="toolbar" role="group" aria-label="Filters" style={{ marginTop: 16 }}>
        <label className="field">
          <span>Action</span>
          <select value={action ?? ""} onChange={(e) => setAction(e.target.value || null)}>
            <option value="">All</option>
            {q.data?.pages[0].actions.map((a) => (
              <option key={a}>{a}</option>
            ))}
          </select>
        </label>
        <label className="field">
          <span>Outcome</span>
          <select value={outcome ?? ""} onChange={(e) => setOutcome(e.target.value || null)}>
            <option value="">All</option>
            {["success", "accepted", "denied", "failure", "promoted", "rejected", "rolled_back"].map((a) => (
              <option key={a}>{a}</option>
            ))}
          </select>
        </label>
      </div>
      {q.data && !rows.length && <div className="empty">No event matches these filters.</div>}
      {rows.length > 0 && (
        <TableRegion label="Audit events">
          <table>
            <thead>
              <tr>
                <th>When (UTC)</th>
                <th>Actor</th>
                <th>Action</th>
                <th>Outcome</th>
                <th>Object</th>
                <th>Detail</th>
              </tr>
            </thead>
            <tbody>
              {rows.map((e) => (
                <tr key={e.id}>
                  <td className="num">{e.at.slice(0, 19).replace("T", " ")}</td>
                  <td>{e.actor ?? "—"}</td>
                  <td>{e.action}</td>
                  <td>{e.outcome}</td>
                  <td className="num">
                    {e.object_type ? `${e.object_type} ${e.object_id?.slice(0, 8) ?? ""}` : "—"}
                  </td>
                  <td className="wrap">
                    {Object.entries(e.detail)
                      .map(([k, v]) => `${k}: ${typeof v === "object" ? JSON.stringify(v) : v}`)
                      .join(" · ")}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </TableRegion>
      )}
      {q.hasNextPage && (
        <button
          className="btn"
          style={{ marginTop: 16 }}
          disabled={q.isFetchingNextPage}
          onClick={() => q.fetchNextPage()}
        >
          Show older events
        </button>
      )}
    </>
  );
}
