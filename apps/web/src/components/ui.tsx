import type { ReactNode } from "react";
import type { Run } from "../api/client";
import { RunBadge } from "./RunBadge";

export function ErrorNote({ error }: { error: unknown }) {
  if (!(error instanceof Error)) return null;
  const fields = "fieldErrors" in error ? Object.entries(error.fieldErrors as Record<string, string>) : [];
  return (
    <p className="callout bad" role="alert">
      {error.message}
      {fields.length > 0 && ` (${fields.map(([k, v]) => `${k}: ${v}`).join("; ")})`}
    </p>
  );
}

export function PageHead({
  title,
  children,
  action,
}: {
  title: string;
  children: ReactNode;
  action?: ReactNode;
}) {
  return (
    <div className="page-head">
      <div>
        <h1>{title}</h1>
        <p>{children}</p>
      </div>
      {action}
    </div>
  );
}

export function Section({
  id,
  title,
  note,
  children,
}: {
  id: string;
  title: ReactNode;
  note?: ReactNode;
  children: ReactNode;
}) {
  return (
    <section className="section" aria-labelledby={id}>
      <header>
        <h2 id={id}>{title}</h2>
        {note && <span className="label">{note}</span>}
      </header>
      {children}
    </section>
  );
}

export const when = (iso: string | null | undefined) => iso?.slice(0, 16).replace("T", " ") ?? "—";

/** Select one of the recent runs; shows state and failure reason of the selected one. */
export function RunPicker<R, P>({
  runs,
  value,
  onChange,
  describe,
}: {
  runs: Run<R, P>[];
  value: string | null;
  onChange: (id: string) => void;
  describe?: (r: Run<R, P>) => string;
}) {
  const run = runs.find((r) => r.id === value);
  return (
    <>
      <label className="field">
        <span>Run</span>
        <select value={value ?? ""} onChange={(e) => onChange(e.target.value)} disabled={!runs.length}>
          {!runs.length && <option value="">none yet</option>}
          {runs.map((r) => (
            <option key={r.id} value={r.id}>
              {when(r.created_at)} · {describe?.(r) ?? r.id.slice(0, 8)}
            </option>
          ))}
        </select>
      </label>
      {run && <RunBadge state={run.state} />}
      {run?.error && <span className="tag bad">{run.error}</span>}
    </>
  );
}
