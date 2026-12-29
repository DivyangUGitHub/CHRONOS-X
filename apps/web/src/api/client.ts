// Same-origin client. The session lives in an HttpOnly cookie; the CSRF token is kept in memory only.
let csrf = "";

export function setCsrf(token: string) {
  csrf = token;
}

export class ApiError extends Error {
  readonly status: number;
  readonly code: string;
  readonly fieldErrors: Record<string, string>;
  readonly traceId: string;
  constructor(
    status: number,
    code: string,
    message: string,
    fieldErrors: Record<string, string> = {},
    traceId = "",
  ) {
    super(message);
    this.status = status;
    this.code = code;
    this.fieldErrors = fieldErrors;
    this.traceId = traceId;
  }
}

type Init = RequestInit & { json?: unknown; idempotencyKey?: string };

// Sensitive actions may ask for a fresh proof of identity. The app registers how to ask for it.
let askIdentity: (() => Promise<boolean>) | null = null;
export function setIdentityPrompt(fn: typeof askIdentity) {
  askIdentity = fn;
}

export async function api<T>(path: string, init: Init = {}): Promise<T> {
  try {
    return await request<T>(path, init);
  } catch (e) {
    if (e instanceof ApiError && e.code === "step_up_required" && askIdentity && (await askIdentity()))
      return request<T>(path, init);
    throw e;
  }
}

async function request<T>(path: string, init: Init): Promise<T> {
  const { json, idempotencyKey, headers, ...rest } = init;
  const h = new Headers(headers);
  if (json !== undefined) h.set("content-type", "application/json");
  if (rest.method && rest.method !== "GET") h.set("x-csrf-token", csrf);
  if (idempotencyKey) h.set("idempotency-key", idempotencyKey);
  const res = await fetch(`/api/v1${path}`, {
    credentials: "same-origin",
    ...rest,
    headers: h,
    body: json !== undefined ? JSON.stringify(json) : rest.body,
  });
  if (res.status === 204) return undefined as T;
  const body = await res.json().catch(() => ({}));
  if (!res.ok) {
    const e = body?.error ?? {};
    throw new ApiError(
      res.status,
      e.code ?? "error",
      e.message ?? res.statusText,
      e.field_errors,
      e.trace_id,
    );
  }
  return body as T;
}

export const post = <T>(path: string, json?: unknown, idempotencyKey?: string) =>
  api<T>(path, { method: "POST", json: json ?? {}, idempotencyKey });

type Quantiles = Record<string, number>;

export interface Me {
  email: string;
  display_name: string;
  role: string;
  permissions: string[];
  csrf_token: string;
  workspace: { slug: string; name: string; simulation: boolean; sim_date: string; cutoff: string };
}
export interface SeriesItem {
  id: string;
  key: string;
  unit: string;
  timezone: string;
  periods: number;
  first_period: string | null;
  last_period: string | null;
  corrections: number;
}
export interface ImportSummary {
  id: string;
  filename: string;
  status: "accepted" | "partial" | "rejected";
  mode: string;
  kind: string;
  sha256: string;
  size_bytes: number;
  rows_total: number;
  rows_accepted: number;
  rows_rejected: number;
  rows_duplicate: number;
  created_at: string;
}
export interface ImportPreview {
  columns: string[];
  rows: Record<string, string>[];
  suggested: Record<string, string | null>;
  defaults: Record<string, string>;
}
export interface Issue {
  severity: "error" | "warning" | "info";
  code: string;
  message: string;
  series_key: string | null;
  period: string | null;
  row_number: number | null;
}
export interface Snapshot {
  id: string;
  cutoff: string;
  digest: string;
  row_count: number;
}
export type RunState = "QUEUED" | "RUNNING" | "SUCCEEDED" | "FAILED" | "CANCELLED" | "INTERRUPTED";
interface ModelMetrics {
  mae: number;
  rmse: number;
  bias: number;
  wape: number | null;
  mase: number | null;
  pinball: number;
  wis: number;
  coverage_80: number;
  width_80: number;
  coverage_90: number;
  width_90: number;
  n: number;
  final_fit_seconds: number;
  backtest_fit_seconds?: number;
}
export interface ForecastParams {
  snapshot_id: string;
  series_ids: string[];
  horizon_days: number;
  backtest_origins: number;
  models: string[];
  ensembles: boolean;
  seed: number;
}
export interface ForecastResult {
  origin: string;
  snapshot_digest: string;
  feature_version?: string;
  backtest_origins: string[];
  models: Record<string, ModelMetrics>;
  series: Record<string, Record<string, unknown>>;
  selected_by_backtest_wis: string | null;
  failures: string[];
  notes: string[];
  champion?: { version: number; model: string };
}
export interface Run<R = ForecastResult, P = ForecastParams> {
  id: string;
  kind: string;
  state: RunState;
  params: P;
  created_at: string;
  started_at: string | null;
  finished_at: string | null;
  attempts: number;
  error: string | null;
  cancel_requested: boolean;
  result: R | null;
}
export interface RunEvent {
  id: number;
  type: string;
  message: string;
  created_at: string;
}
export interface ForecastRow {
  target_date: string;
  lead: number;
  q: Quantiles;
}
export interface Points {
  series_key: string;
  unit: string;
  origin: string;
  models: Record<string, ForecastRow[]>;
}
export interface HistoryPoint {
  period: string;
  value: number;
  revision: number;
  censored: boolean;
  first_value: number | null;
}
export interface Metric {
  series: string | null;
  model: string;
  lead: number | null;
  metric: string;
  value: number | null;
  n: number;
}
export interface Analysis {
  critical_ratio: number;
  recommended_qty: number;
  unconstrained_qty: number;
  capacity_binding: boolean;
  expected_loss: number;
  chosen_qty: number;
  chosen_expected_loss: number | null;
  distribution: { method: string; levels: number[]; values: number[] };
  alternatives: { policy: string; qty: number; expected_loss: number | null }[];
  curve: [number, number][];
  forecast_origin: string;
  stale: boolean;
  units: { quantity: string; cost: string };
}
export interface Plan {
  id: string;
  series_key: string;
  series_id: string;
  model: string;
  run_id: string;
  target_date: string;
  shortage_cost: number;
  excess_cost: number;
  capacity: number | null;
  critical_ratio: number;
  recommended_qty: number;
  chosen_qty: number;
  expected_loss: number;
  created_at: string;
  outcome: null | { demand: number; waste: number; shortage: number; loss: number; simulated: true };
  explain?: Analysis & {
    realized_alternatives?: { policy: string; qty: number; abs_error: number; loss: number }[];
  };
}

export interface Profile {
  unit: string;
  as_of: string;
  last: string;
  days: number;
  missing: number;
  censored: number;
  mean: number;
  quantiles: Record<"p05" | "p25" | "p50" | "p75" | "p95", number>;
  weekday_mean: number[];
}
interface UnitRoot {
  null: string;
  statistic: number;
  p: number;
  reject_5pct: boolean;
}
export interface Diagnostics {
  insufficient?: string;
  start: string;
  end: string;
  stl: { trend: (number | null)[]; trend_strength: number | null; seasonal_strength: number | null };
  acf: (number | null)[];
  pacf: (number | null)[];
  white_noise_bound: number;
  stationarity: { skipped?: string; adf?: UnitRoot; kpss?: UnitRoot; limits?: string };
  outliers: { period: string; value: number; robust_z: number }[];
  calendar: { first_monday: string; value: (number | null)[][]; status: number[][] };
}
export interface Fold {
  origin: string;
  leads: number[];
  targets: string[];
  actual: number[];
  p50: number[];
  p10: number[] | null;
  p90: number[] | null;
}
export interface ExperimentParams {
  hypothesis: string;
}
interface Effect {
  effect: number;
  low: number;
  high: number;
  p: number;
}
type Arms = Record<"control" | "treatment", number>;
export interface ExperimentResult {
  hypothesis: string;
  design_digest: string;
  registered_at: string;
  analysed_at: string;
  design: { alpha: number };
  clusters_per_arm: number;
  clusters_analysed: Arms;
  stopping_rule: string;
  primary: Effect;
  secondary: Record<"waste" | "shortage", Effect & { p_holm: number }>;
  paired_replay: { effect: number; low: number; high: number };
  validity: {
    srm_p: number;
    srm_threshold: number;
    missing: Arms;
    missing_p: number;
    observed_cluster_sd: number;
    planned_cluster_sd: number;
  };
  decision: string;
  blocked_by: string[];
}
export interface PolicyResult {
  days: number;
  sites: string[];
  origins: string[];
  capacity: number | null;
  shortage_cost: number;
  excess_cost: number;
  interval: string;
  table: {
    model: string;
    policy: string;
    mean_loss: number;
    mean_regret: number;
    waste: number;
    shortage: number;
    fill_rate: number | null;
    vs_fixed_rule?: { mean: number; low: number; high: number };
  }[];
}
export interface AllocationResult {
  status: string;
  reasons: string[];
  expected_loss: number | null;
  cvar_90: number | null;
  gap: number | null;
  scenarios: number;
  sites: {
    key: string;
    quantity: number | null;
    baseline_quantity: number | null;
    unconstrained_quantity: number;
    demand_p10: number;
    demand_p50: number;
    demand_p90: number;
  }[];
  unconstrained: { total: number; breaks: string[] };
}
export interface Version {
  id: string;
  number: number;
  model: string;
  strategy: string;
  state: string;
  artifact_digest: string;
  evidence_digest: string | null;
  snapshot_id: string;
  trained_through: string;
  created_by: string;
  evidence: null | {
    decision: "REVIEW" | "HOLD" | "REJECT";
    reasons: string[];
    pairs: number;
    incumbent: string;
    shadow?: string[];
    metric?: {
      champion: number;
      challenger: number;
      relative_change: number;
      daily_difference_ci: [number, number];
      independent_blocks: number;
    };
    coverage_80?: { champion: number; challenger: number };
    segments?: Record<string, number>;
    inputs?: Record<string, number>;
  };
}
export interface Registry {
  champion_id: string | null;
  previous_id: string | null;
  items: Version[];
  approvals: {
    id: string;
    version_id: string;
    decision: string;
    artifact_digest: string;
    evidence_digest: string;
    requested_by: string | null;
    decided_by: string | null;
    reason: string | null;
    expires_at: string;
    decided_at: string | null;
    created_at: string;
  }[];
  strategies: string[];
  families: string[];
}
export interface DriftView {
  state: string;
  monitored_through: string | null;
  retrains_used: number;
  limits: { max_retrains: number };
  latest: null | {
    version: number;
    model: string;
    status: string;
    daily: [string, number][];
    statistic: [string, number][];
    threshold: number | null;
    reference_days: number;
    tested_days: number;
    alarms: { detector: string; period: string }[];
    coverage_80: number | null;
    missing_share: number;
    restated_changes: number;
    by_lead: Record<string, { scaled_error: number | null }>;
    inputs: { series: string; psi: number; threshold: number; wasserstein: number; missing_share: number }[];
  };
  events: {
    id: number;
    version: number;
    series: string | null;
    detector: string;
    kind: string;
    period: string;
    statistic: number;
    threshold: number;
  }[];
  transitions: { id: number; from: string; to: string; reason: string; actor: string; created_at: string }[];
}
export interface AuditPage {
  items: {
    id: number;
    at: string;
    actor: string | null;
    action: string;
    outcome: string;
    object_type: string | null;
    object_id: string | null;
    detail: Record<string, unknown>;
  }[];
  actions: string[];
  next_cursor: number | null;
}
export interface Member {
  id: string;
  email: string;
  role: string;
  revoked: string[];
  defaults: string[];
}
