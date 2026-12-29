/** L(q, D) = cu·max(D − q, 0) + co·max(q − D, 0), identical to the server's oracle.newsvendor.loss. */
export function loss(q: number, demand: number, cu: number, co: number): number {
  return cu * Math.max(demand - q, 0) + co * Math.max(q - demand, 0);
}

export interface Ranked {
  policy: string;
  qty: number;
  abs_error: number;
  loss: number;
}

/** A pair where the lower-error choice costs more: the §8 "ranking reversal". */
export function findReversal(rows: Ranked[]): [Ranked, Ranked] | null {
  for (const a of rows) for (const b of rows) if (a.abs_error < b.abs_error && a.loss > b.loss) return [a, b];
  return null;
}

export const fmt = (n: number | null | undefined, digits = 1) =>
  n == null || Number.isNaN(n)
    ? "—"
    : n.toLocaleString("en-GB", { minimumFractionDigits: digits, maximumFractionDigits: digits });

export const pct = (n: number | null | undefined) => (n == null ? "—" : `${(n * 100).toFixed(0)}%`);

/** Minor currency units -> major with two decimals (costs are stored as integers). */
export const money = (minor: number | null | undefined) => (minor == null ? "—" : fmt(minor / 100, 2));

export function addDays(iso: string, n: number): string {
  const d = new Date(`${iso}T00:00:00Z`);
  d.setUTCDate(d.getUTCDate() + n);
  return d.toISOString().slice(0, 10);
}

/** Every calendar day from `from` to `to`, both included. */
export function dayRange(from: string, to: string): string[] {
  const out: string[] = [];
  for (let d = from; d <= to; d = addDays(d, 1)) out.push(d);
  return out;
}
