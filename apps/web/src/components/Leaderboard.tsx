import type { ForecastResult } from "../api/client";
import { fmt, pct } from "../lib/decision";
import { modelLabel } from "../lib/models";
import { Mark } from "./icons";
import { TableRegion } from "./TableRegion";

/** Models on identical held-out rows. The skill column is WIS relative to the weekly baseline. */
export function Leaderboard({
  result,
  onPick,
  picked,
}: {
  result: ForecastResult;
  onPick?: (model: string) => void;
  picked?: string | null;
}) {
  const base = result.models.seasonal_naive?.wis;
  const rows = Object.entries(result.models).sort(([, a], [, b]) => a.wis - b.wis);
  const best = result.selected_by_backtest_wis;
  return (
    <TableRegion label="Backtest leaderboard">
      <table>
        <caption>
          Point-in-time backtest: each origin sees only revisions visible then. Censored (sold-out) and
          missing actuals are excluded. WIS = weighted interval score; lower is better. Coverage should be
          near 80% / 90%.
        </caption>
        <thead>
          <tr>
            <th>Model</th>
            <th className="n">n</th>
            <th className="n">WIS</th>
            <th className="n">vs baseline</th>
            <th className="n">MAE</th>
            <th className="n">RMSE</th>
            <th className="n">Bias</th>
            <th className="n">WAPE</th>
            <th className="n">MASE</th>
            <th className="n">Cover 80</th>
            <th className="n">Width 80</th>
            <th className="n">Cover 90</th>
            <th className="n">Fit s</th>
            {onPick && <th />}
          </tr>
        </thead>
        <tbody>
          {rows.map(([m, v]) => (
            <tr key={m} className={(picked ?? best) === m ? "selected" : undefined}>
              <td>
                {modelLabel(m)}
                {best === m && (
                  <span className="tag good" style={{ marginLeft: 6 }}>
                    lowest WIS
                  </span>
                )}
              </td>
              <td className="n">{v.n}</td>
              <td className="n">{fmt(v.wis, 2)}</td>
              <td className="n">
                {base ? `${v.wis > base ? "+" : ""}${fmt((v.wis / base - 1) * 100, 0)}%` : "—"}
              </td>
              <td className="n">{fmt(v.mae)}</td>
              <td className="n">{fmt(v.rmse)}</td>
              <td className="n">{fmt(v.bias)}</td>
              <td className="n">{pct(v.wape)}</td>
              <td className="n">{fmt(v.mase, 2)}</td>
              <td className="n">
                {pct(v.coverage_80)}
                {v.coverage_80 < 0.7 && (
                  <span
                    className="tag warn"
                    style={{ marginLeft: 6 }}
                    title="Observed coverage well below nominal 80%"
                  >
                    <Mark name="warn" /> low
                  </span>
                )}
              </td>
              <td className="n">{fmt(v.width_80)}</td>
              <td className="n">{pct(v.coverage_90)}</td>
              <td className="n">{fmt(v.backtest_fit_seconds ?? v.final_fit_seconds, 2)}</td>
              {onPick && (
                <td>
                  <button className="btn quiet" onClick={() => onPick(m)} aria-pressed={picked === m}>
                    Errors<span className="visually-hidden"> of {modelLabel(m)}</span>
                  </button>
                </td>
              )}
            </tr>
          ))}
        </tbody>
      </table>
    </TableRegion>
  );
}
