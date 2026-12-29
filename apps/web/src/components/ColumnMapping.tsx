import { useState } from "react";
import type { ImportPreview } from "../api/client";
import { TableRegion } from "./TableRegion";

const MEANING: Record<string, string> = {
  event_id: "Unique id of the report",
  series_id: "Hotel or product",
  period: "Day the demand belongs to",
  event_at: "When it was measured",
  available_at: "When you could first see it",
  revision: "1, then higher for corrections",
  target: "Quantity, or DELETE",
  unit: "portions, units, kwh or kg",
  censored: "true when it sold out",
  source: "System it came from",
};

/** The uploader confirms which file column feeds each field before anything is stored. */
export function ColumnMapping({
  filename,
  preview,
  busy,
  onImport,
  onCancel,
}: {
  filename: string;
  preview: ImportPreview;
  busy: boolean;
  onImport: (mapping: Record<string, string | null>) => void;
  onCancel: () => void;
}) {
  const [mapping, setMapping] = useState(preview.suggested);
  const fields = Object.keys(preview.suggested);
  const missing = fields.filter((f) => !mapping[f] && !(f in preview.defaults));
  const unused = preview.columns.filter((c) => !Object.values(mapping).includes(c));

  return (
    <form
      aria-labelledby="mapping-h"
      onSubmit={(e) => {
        e.preventDefault();
        onImport(mapping);
      }}
    >
      <h3 id="mapping-h">Check the columns of {filename}</h3>
      <TableRegion label="Column mapping">
        <table>
          <caption>Nothing is stored until you import. The mapping is saved with the file.</caption>
          <thead>
            <tr>
              <th>Field</th>
              <th>Meaning</th>
              <th>Column in your file</th>
              <th>First values, or what is assumed</th>
            </tr>
          </thead>
          <tbody>
            {fields.map((f) => {
              const column = mapping[f];
              return (
                <tr key={f}>
                  <td className="num">{f}</td>
                  <td>{MEANING[f]}</td>
                  <td>
                    <select
                      aria-label={`Column for ${f}`}
                      value={column ?? ""}
                      onChange={(e) => setMapping({ ...mapping, [f]: e.target.value || null })}
                    >
                      <option value="">{f in preview.defaults ? "Not in my file" : "Choose a column"}</option>
                      {preview.columns.map((c) => (
                        <option key={c}>{c}</option>
                      ))}
                    </select>
                  </td>
                  <td className="num muted">
                    {column
                      ? preview.rows
                          .slice(0, 2)
                          .map((r) => r[column])
                          .join(", ")
                      : (preview.defaults[f] ?? "—")}
                  </td>
                </tr>
              );
            })}
          </tbody>
        </table>
      </TableRegion>
      {unused.length > 0 && <p className="muted">Not imported: {unused.join(", ")}</p>}
      <div className="toolbar">
        <button className="btn primary" disabled={missing.length > 0 || busy}>
          {busy ? "Importing…" : "Import with these columns"}
        </button>
        <button type="button" className="btn" onClick={onCancel} disabled={busy}>
          Cancel
        </button>
        <span role="status" className="muted">
          {missing.length > 0 && `Still to choose: ${missing.join(", ")}`}
        </span>
      </div>
    </form>
  );
}
