import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { lazy, Suspense, useRef, useState } from "react";
import {
  ApiError,
  api,
  type ImportPreview,
  type ImportSummary,
  type Issue,
  type Me,
  post,
  type SeriesItem,
} from "../api/client";
import { fmt } from "../lib/decision";
import { ColumnMapping } from "../components/ColumnMapping";
import { Mark } from "../components/icons";
import { TableRegion } from "../components/TableRegion";
import { Link } from "../router";

const Glance = lazy(() => import("../components/Glance")); // brings the chart library; the sign-in page must not

const SEVERITY: Record<Issue["severity"], { cls: string; icon: "bad" | "warn" | "info"; label: string }> = {
  error: { cls: "bad", icon: "bad", label: "Quarantined" },
  warning: { cls: "warn", icon: "warn", label: "Warning" },
  info: { cls: "info", icon: "info", label: "Info" },
};

function QualityTable({ issues }: { issues: Issue[] }) {
  if (!issues.length) return <p className="muted">No issues recorded for this import.</p>;
  return (
    <TableRegion label="Data issues">
      <table>
        <caption>
          Errors are quarantined and never reach snapshots. Warnings and spikes stay for review.
        </caption>
        <thead>
          <tr>
            <th>Severity</th>
            <th>Check</th>
            <th>Series</th>
            <th className="n">Row</th>
            <th>Detail</th>
          </tr>
        </thead>
        <tbody>
          {issues.map((i, k) => {
            const s = SEVERITY[i.severity];
            return (
              <tr key={k}>
                <td>
                  <span className={`tag ${s.cls}`}>
                    <Mark name={s.icon} /> {s.label}
                  </span>
                </td>
                <td className="num">{i.code}</td>
                <td>{i.series_key ?? "—"}</td>
                <td className="n">{i.row_number ?? "—"}</td>
                <td>{i.message}</td>
              </tr>
            );
          })}
        </tbody>
      </table>
    </TableRegion>
  );
}

export function Overview({ me }: { me: Me }) {
  const qc = useQueryClient();
  const canImport = me.permissions.includes("import");
  const series = useQuery({ queryKey: ["series"], queryFn: () => api<{ items: SeriesItem[] }>("/series") });
  const imports = useQuery({ queryKey: ["imports"], queryFn: () => api<ImportSummary[]>("/imports") });
  const [selected, setSelected] = useState<string | null>(null);
  const shown =
    selected ?? (imports.data?.find((i) => i.kind !== "covariates") ?? imports.data?.[0])?.id ?? null;
  const issues = useQuery({
    queryKey: ["issues", shown],
    queryFn: () => api<{ issues: Issue[] }>(`/imports/${shown}/issues`),
    enabled: !!shown,
  });
  const file = useRef<HTMLInputElement>(null);

  const inspect = useMutation({
    mutationFn: (f: File) => {
      const body = new FormData();
      body.append("file", f);
      return api<ImportPreview>("/imports/preview", { method: "POST", body });
    },
  });
  const closePreview = () => {
    inspect.reset();
    if (file.current) file.current.value = "";
  };
  const done = (imp: ImportSummary) => {
    closePreview();
    setSelected(imp.id);
    qc.invalidateQueries({ queryKey: ["imports"] });
    qc.invalidateQueries({ queryKey: ["series"] });
  };
  const sample = useMutation({ mutationFn: () => post<ImportSummary>("/imports/sample"), onSuccess: done });
  const upload = useMutation({
    mutationFn: ({ f, mapping }: { f: File; mapping?: Record<string, string | null> }) => {
      const body = new FormData();
      body.append("file", f);
      if (mapping) body.append("mapping", JSON.stringify(mapping));
      return api<ImportSummary>(mapping ? "/imports" : "/imports?kind=covariates", {
        method: "POST",
        body,
      });
    },
    onSuccess: done,
  });
  const err = (sample.error ?? inspect.error ?? upload.error) as ApiError | null;
  const visible = series.data?.items.filter((s) => s.periods > 0) ?? [];
  const total = (of: (s: SeriesItem) => number) => visible.reduce((n, s) => n + of(s), 0);

  return (
    <>
      <div className="page-head">
        <div>
          <h1>Data &amp; quality</h1>
          <p>
            Every value is stored as a revision with the time it became visible. Snapshots read only what was
            known.
          </p>
        </div>
        {visible.length > 0 && (
          <Link to="/forecast" className="btn primary">
            Continue to forecasting
          </Link>
        )}
      </div>

      {visible.length > 0 && (
        <div className="figures section">
          {[
            ["Series visible", fmt(visible.length, 0)],
            [
              "Daily values",
              fmt(
                total((s) => s.periods),
                0,
              ),
            ],
            [
              "Corrections kept",
              fmt(
                total((s) => s.corrections),
                0,
              ),
            ],
            [
              "Newest day",
              visible
                .map((s) => s.last_period ?? "")
                .sort()
                .at(-1),
            ],
          ].map(([label, value]) => (
            <div className="figure" key={label}>
              <div className="label">{label}</div>
              <div className="value">{value}</div>
            </div>
          ))}
        </div>
      )}

      {visible.length > 0 && (
        <Suspense fallback={null}>
          <Glance me={me} series={visible[0]} imported={imports.data?.find((i) => i.id === shown)} />
        </Suspense>
      )}

      <section className="section" aria-labelledby="import-h">
        <header>
          <h2 id="import-h">Import daily demand</h2>
          <span className="label">CSV or Parquet · max 25 MiB · 250,000 rows</span>
        </header>
        <div className="toolbar">
          <button
            className="btn primary"
            disabled={!canImport || sample.isPending}
            onClick={() => sample.mutate()}
          >
            {sample.isPending ? "Importing…" : "Import seeded sample"}
          </button>
          <label className="field">
            <span>Or upload demand events (CSV, Parquet)</span>
            <input
              ref={file}
              type="file"
              accept=".csv,text/csv,.parquet"
              disabled={!canImport || inspect.isPending || upload.isPending}
              onChange={(e) => {
                upload.reset();
                if (e.target.files?.[0]) inspect.mutate(e.target.files[0]);
              }}
            />
          </label>
          <label className="field">
            <span>Known-in-advance values with issue times (CSV)</span>
            <input
              type="file"
              accept=".csv,text/csv"
              disabled={!canImport || upload.isPending}
              onChange={(e) => e.target.files?.[0] && upload.mutate({ f: e.target.files[0] })}
            />
          </label>
          {!canImport && <span className="tag info">Your role ({me.role}) cannot import</span>}
        </div>
        {err && (
          <p className="callout bad" role="alert">
            {err.message}
          </p>
        )}
        {inspect.data && (
          <ColumnMapping
            key={inspect.submittedAt}
            filename={inspect.variables.name}
            preview={inspect.data}
            busy={upload.isPending}
            onImport={(mapping) => upload.mutate({ f: inspect.variables, mapping })}
            onCancel={closePreview}
          />
        )}
        {imports.data?.length ? (
          <TableRegion label="Imports">
            <table>
              <thead>
                <tr>
                  <th>File</th>
                  <th>Status</th>
                  <th className="n">Rows</th>
                  <th className="n">Accepted</th>
                  <th className="n">Quarantined</th>
                  <th className="n">Duplicates</th>
                  <th>SHA-256</th>
                  <th />
                </tr>
              </thead>
              <tbody>
                {imports.data.map((i) => (
                  <tr key={i.id} className={i.id === shown ? "selected" : undefined}>
                    <td>{i.filename}</td>
                    <td>
                      <span
                        className={`tag ${i.status === "accepted" ? "good" : i.status === "partial" ? "warn" : "bad"}`}
                      >
                        {i.status}
                      </span>{" "}
                      <span className="muted">{i.mode}</span>
                    </td>
                    <td className="n">{fmt(i.rows_total, 0)}</td>
                    <td className="n">{fmt(i.rows_accepted, 0)}</td>
                    <td className="n">{fmt(i.rows_rejected, 0)}</td>
                    <td className="n">{fmt(i.rows_duplicate, 0)}</td>
                    <td className="num muted">{i.sha256.slice(0, 12)}</td>
                    <td>
                      <button
                        className="btn quiet"
                        onClick={() => setSelected(i.id)}
                        aria-pressed={i.id === shown}
                      >
                        Issues
                      </button>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </TableRegion>
        ) : (
          !imports.isPending && (
            <div className="empty">
              <strong>No data imported yet.</strong>
              <span>Import the seeded synthetic sample to start the workflow.</span>
            </div>
          )
        )}
      </section>

      {shown && (
        <section className="section" aria-labelledby="issues-h">
          <header>
            <h2 id="issues-h">Data issues</h2>
          </header>
          {issues.isPending ? (
            <p className="loading">Loading issues…</p>
          ) : (
            <QualityTable issues={issues.data?.issues ?? []} />
          )}
        </section>
      )}

      <section className="section" aria-labelledby="series-h">
        <header>
          <h2 id="series-h">Series visible at the workspace cutoff</h2>
          <span className="label">as of {me.workspace.cutoff?.slice(0, 16).replace("T", " ")} UTC</span>
        </header>
        <TableRegion label="Visible series">
          <table>
            <thead>
              <tr>
                <th>Series</th>
                <th>Unit</th>
                <th>Zone</th>
                <th className="n">Days visible</th>
                <th>First</th>
                <th>Last</th>
                <th className="n">Corrections</th>
              </tr>
            </thead>
            <tbody>
              {series.data?.items.map((s) => (
                <tr key={s.id}>
                  <td>
                    <Link to={`/series?series=${s.id}`}>{s.key}</Link>
                  </td>
                  <td>{s.unit}</td>
                  <td>{s.timezone}</td>
                  <td className="n">{s.periods}</td>
                  <td className="num">{s.first_period ?? "—"}</td>
                  <td className="num">{s.last_period ?? "—"}</td>
                  <td className="n">{s.corrections}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </TableRegion>
      </section>
    </>
  );
}
