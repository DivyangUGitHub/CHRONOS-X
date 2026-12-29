import { useMutation } from "@tanstack/react-query";
import { useState } from "react";
import { type AllocationResult, type Me, post } from "../api/client";
import { fmt, money } from "../lib/decision";
import { TableRegion } from "./TableRegion";
import { ErrorNote, Section } from "./ui";

/** All sites of a run share one kitchen: integer allocation on joint demand paths. */
export function Allocation({
  me,
  base,
}: {
  me: Me;
  base: { run_id: string; model: string; target_date: string; shortage_cost: number; excess_cost: number };
}) {
  const [cap, setCap] = useState("");
  const [change, setChange] = useState(0);
  const [risk, setRisk] = useState(0);
  const [mins, setMins] = useState("");
  const solve = useMutation({
    mutationFn: () =>
      post<AllocationResult>("/scenarios", {
        ...base,
        capacity: cap ? Number(cap) : null,
        demand_change: change / 100,
        risk,
        min_fill: mins ? Number(mins) / 100 : null,
      }),
  });
  const r = solve.data;
  const can = me.permissions.includes("decide");
  return (
    <Section
      id="alloc-h"
      title="Shared kitchen: all sites together"
      note={`${base.target_date} · what-if, not an order`}
    >
      <form
        className="toolbar"
        onSubmit={(e) => {
          e.preventDefault();
          solve.mutate();
        }}
      >
        <label className="field">
          <span>Shared capacity</span>
          <input
            type="number"
            min={0}
            placeholder="none"
            value={cap}
            onChange={(e) => setCap(e.target.value)}
          />
        </label>
        <label className="field">
          <span>Demand change %</span>
          <input
            type="number"
            min={-90}
            max={500}
            value={change}
            onChange={(e) => setChange(Number(e.target.value))}
          />
        </label>
        <label className="field">
          <span>Minimum fill rate %</span>
          <input
            type="number"
            min={0}
            max={99}
            placeholder="none"
            value={mins}
            onChange={(e) => setMins(e.target.value)}
          />
        </label>
        <label className="field">
          <span>Tail-risk weight</span>
          <input
            type="number"
            min={0}
            max={10}
            step={0.1}
            value={risk}
            onChange={(e) => setRisk(Number(e.target.value))}
          />
        </label>
        <button className="btn primary" disabled={!can || solve.isPending}>
          {solve.isPending ? "Solving…" : "Solve allocation"}
        </button>
      </form>
      <ErrorNote error={solve.error} />
      {r && (
        <>
          <p role="status">
            <span
              className={`tag ${r.status === "OPTIMAL" ? "good" : r.status === "INFEASIBLE" ? "bad" : "warn"}`}
            >
              {r.status.toLowerCase()}
            </span>{" "}
            {r.expected_loss !== null && (
              <>
                Expected loss {money(r.expected_loss)}, worst-tenth average {money(r.cvar_90)}, on{" "}
                {r.scenarios} joint demand paths.
              </>
            )}
            {r.gap ? ` Optimality gap ${fmt(r.gap * 100, 2)}%.` : ""}
          </p>
          {r.reasons.map((x) => (
            <p className="callout bad" key={x}>
              {x}
            </p>
          ))}
          <TableRegion label="Allocation by site">
            <table>
              <caption>
                Deciding each site alone needs {r.unconstrained.total} portions
                {r.unconstrained.breaks.length
                  ? ` and breaks: ${r.unconstrained.breaks.join("; ")}`
                  : " and breaks no limit"}
                .
              </caption>
              <thead>
                <tr>
                  <th>Site</th>
                  <th className="n">Prepare</th>
                  <th className="n">Without the demand change</th>
                  <th className="n">Site alone</th>
                  <th className="n">Demand P10 / P50 / P90</th>
                </tr>
              </thead>
              <tbody>
                {r.sites.map((s) => (
                  <tr key={s.key}>
                    <td>{s.key}</td>
                    <td className="n">{s.quantity ?? "no valid plan"}</td>
                    <td className="n">{s.baseline_quantity ?? "—"}</td>
                    <td className="n">{s.unconstrained_quantity}</td>
                    <td className="n">
                      {fmt(s.demand_p10, 0)} / {fmt(s.demand_p50, 0)} / {fmt(s.demand_p90, 0)}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </TableRegion>
        </>
      )}
    </Section>
  );
}
