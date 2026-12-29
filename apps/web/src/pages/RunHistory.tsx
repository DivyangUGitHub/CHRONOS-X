import { useQuery } from "@tanstack/react-query";
import { api, type Run } from "../api/client";
import { RunBadge } from "../components/RunBadge";
import { TableRegion } from "../components/TableRegion";
import { Link } from "../router";

/** Where the result of each kind of work is shown. */
const PAGE: Record<string, string> = {
  forecast: "/forecast",
  backtest: "/backtests",
  experiment: "/experiments",
  policy: "/experiments",
  monitor: "/drift",
  challenger: "/registry",
  training: "/registry",
};

function duration(r: Run<unknown, unknown>) {
  if (!r.started_at) return "—";
  const end = r.finished_at ? new Date(r.finished_at) : new Date();
  return `${((end.getTime() - new Date(r.started_at).getTime()) / 1000).toFixed(1)} s`;
}

export function RunHistory() {
  const runs = useQuery({
    queryKey: ["runs", "all"],
    queryFn: () => api<{ items: Run<unknown, unknown>[] }>("/runs?limit=50"),
    refetchInterval: 4000,
  });
  return (
    <>
      <div className="page-head">
        <div>
          <h1>Run history</h1>
          <p>
            Jobs are durable: a restarted worker resumes interrupted runs, and a stale worker cannot overwrite
            a result.
          </p>
        </div>
      </div>
      {runs.data?.items.length === 0 && <div className="empty">No runs yet.</div>}
      {!!runs.data?.items.length && (
        <TableRegion label="Runs">
          <table>
            <thead>
              <tr>
                <th>Run</th>
                <th>Work</th>
                <th>State</th>
                <th>Submitted (UTC)</th>
                <th className="n">Attempts</th>
                <th className="n">Duration</th>
                <th>Error</th>
              </tr>
            </thead>
            <tbody>
              {runs.data.items.map((r) => (
                <tr key={r.id}>
                  <td className="num">
                    <Link to={`${PAGE[r.kind] ?? "/runs"}?run=${r.id}`}>{r.id.slice(0, 8)}</Link>
                  </td>
                  <td>{r.kind}</td>
                  <td>
                    <RunBadge state={r.state} />
                  </td>
                  <td className="num">{r.created_at.slice(0, 19).replace("T", " ")}</td>
                  <td className="n">{r.attempts}</td>
                  <td className="n">{duration(r)}</td>
                  <td>{r.error ?? ""}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </TableRegion>
      )}
    </>
  );
}
