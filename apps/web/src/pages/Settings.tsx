import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { api, type Me, type Member } from "../api/client";
import { TableRegion } from "../components/TableRegion";
import { ErrorNote, PageHead, Section } from "../components/ui";
import { fmt } from "../lib/decision";

const ROLES = ["viewer", "analyst", "ml_engineer", "reviewer", "tenant_admin", "auditor"];
type Limits = Record<string, { value: number; default: number; ceiling: number }>;

function Members({ me }: { me: Me }) {
  const qc = useQueryClient();
  const members = useQuery({ queryKey: ["members"], queryFn: () => api<Member[]>("/members") });
  const change = useMutation({
    mutationFn: ({ id, ...json }: { id: string; role?: string; revoked?: string[]; sign_out?: boolean }) =>
      api(`/members/${id}`, { method: "PATCH", json }),
    onSettled: () => qc.invalidateQueries({ queryKey: ["members"] }),
  });
  return (
    <Section id="mem-h" title="Members" note="changes apply to the next request">
      <ErrorNote error={members.error ?? change.error} />
      <TableRegion label="Members">
        <table>
          <caption>
            Untick a permission to revoke it for one person. A role change also ends their sessions.
          </caption>
          <thead>
            <tr>
              <th>Person</th>
              <th>Role</th>
              <th>Permissions</th>
              <th />
            </tr>
          </thead>
          <tbody>
            {members.data?.map((m) => {
              const own = m.email === me.email;
              return (
                <tr key={m.id}>
                  <td>
                    {m.email}
                    {own && <span className="muted"> (you)</span>}
                  </td>
                  <td>
                    <select
                      aria-label={`Role of ${m.email}`}
                      value={m.role}
                      disabled={own || change.isPending}
                      onChange={(e) => change.mutate({ id: m.id, role: e.target.value })}
                    >
                      {ROLES.map((r) => (
                        <option key={r}>{r}</option>
                      ))}
                    </select>
                  </td>
                  <td>
                    <fieldset className="checks" disabled={own || change.isPending}>
                      <legend className="visually-hidden">Permissions of {m.email}</legend>
                      {m.defaults.map((p) => (
                        <label key={p}>
                          <input
                            type="checkbox"
                            checked={!m.revoked.includes(p)}
                            onChange={(e) =>
                              change.mutate({
                                id: m.id,
                                revoked: e.target.checked
                                  ? m.revoked.filter((x) => x !== p)
                                  : [...m.revoked, p],
                              })
                            }
                          />
                          {p.replaceAll("_", " ")}
                        </label>
                      ))}
                    </fieldset>
                  </td>
                  <td>
                    <button
                      className="btn quiet"
                      disabled={own || change.isPending}
                      onClick={() => change.mutate({ id: m.id, sign_out: true })}
                    >
                      End sessions<span className="visually-hidden"> of {m.email}</span>
                    </button>
                  </td>
                </tr>
              );
            })}
          </tbody>
        </table>
      </TableRegion>
    </Section>
  );
}

function LimitsForm({ limits, editable }: { limits: Limits; editable: boolean }) {
  const qc = useQueryClient();
  const [draft, setDraft] = useState<Record<string, number>>({});
  const save = useMutation({
    mutationFn: () => api("/settings/limits", { method: "PUT", json: draft }),
    onSuccess: () => {
      setDraft({});
      qc.invalidateQueries({ queryKey: ["settings"] });
    },
  });
  return (
    <form
      onSubmit={(e) => {
        e.preventDefault();
        save.mutate();
      }}
    >
      <ErrorNote error={save.error} />
      <TableRegion label="Workspace limits">
        <table>
          <thead>
            <tr>
              <th>Limit</th>
              <th className="n">In force</th>
              <th className="n">Default</th>
              <th className="n">Ceiling</th>
            </tr>
          </thead>
          <tbody>
            {Object.entries(limits).map(([k, v]) => (
              <tr key={k}>
                <td>{k.replaceAll("_", " ")}</td>
                <td className="n">
                  {editable ? (
                    <input
                      type="number"
                      aria-label={k.replaceAll("_", " ")}
                      min={1}
                      max={v.ceiling}
                      value={draft[k] ?? v.value}
                      onChange={(e) => setDraft({ ...draft, [k]: Number(e.target.value) })}
                    />
                  ) : (
                    fmt(v.value, 0)
                  )}
                </td>
                <td className="n">{fmt(v.default, 0)}</td>
                <td className="n">{fmt(v.ceiling, 0)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </TableRegion>
      {editable && (
        <button
          className="btn primary"
          style={{ marginTop: 16 }}
          disabled={!Object.keys(draft).length || save.isPending}
        >
          Save limits
        </button>
      )}
    </form>
  );
}

export function Settings({ me }: { me: Me }) {
  const manage = me.permissions.includes("manage_members");
  const q = useQuery({ queryKey: ["settings"], queryFn: () => api<{ limits: Limits }>("/settings") });
  return (
    <>
      <PageHead title="Settings">
        Access and resource limits of {me.workspace.name}. Every change is audited.
      </PageHead>
      <ErrorNote error={q.error} />
      {q.data && (
        <Section id="lim-h" title="Limits">
          <LimitsForm limits={q.data.limits} editable={manage} />
        </Section>
      )}
      {manage ? (
        <Members me={me} />
      ) : (
        <p className="callout">Only a workspace administrator can see and change members.</p>
      )}
      <Section id="own-h" title="Your access">
        <p>
          {me.email}, {me.role}: {me.permissions.map((p) => p.replaceAll("_", " ")).join(", ")}.
        </p>
      </Section>
    </>
  );
}
