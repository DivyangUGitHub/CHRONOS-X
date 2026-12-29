import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  api,
  type ForecastParams,
  type ForecastResult,
  post,
  type Run,
  type SeriesItem,
  type Snapshot,
} from "./client";

export const TERMINAL = ["SUCCEEDED", "FAILED", "CANCELLED"];

export const useSeries = () =>
  useQuery({ queryKey: ["series"], queryFn: () => api<{ items: SeriesItem[] }>("/series") });

/** Recent runs of one kind. Refreshes only while one of them is still working. */
export const useRuns = <R = ForecastResult, P = ForecastParams>(kind: string) =>
  useQuery({
    queryKey: ["runs", kind],
    queryFn: () => api<{ items: Run<R, P>[] }>(`/runs?limit=20&kind=${kind}`),
    refetchInterval: (q) => (q.state.data?.items.some((r) => !TERMINAL.includes(r.state)) ? 2000 : false),
  });

export const useRun = <R = ForecastResult>(runId: string | null) =>
  useQuery({
    queryKey: ["run", runId],
    queryFn: () => api<Run<R>>(`/runs/${runId}`),
    enabled: !!runId,
    refetchInterval: (q) => (q.state.data && TERMINAL.includes(q.state.data.state) ? false : 2000),
  });

/** Submit durable work. `freeze` first creates a snapshot at the workspace cutoff. */
export function useSubmit(path: string, freeze = false, onDone?: (run: Run<unknown>) => void) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: async (body: Record<string, unknown>) => {
      const snap = freeze ? { snapshot_id: (await post<Snapshot>("/snapshots", {})).id } : {};
      return post<Run<unknown>>(path, { ...snap, ...body }, crypto.randomUUID());
    },
    onSuccess: (run) => {
      qc.invalidateQueries({ queryKey: ["runs"] });
      onDone?.(run);
    },
  });
}

export function useExport() {
  return useMutation({
    mutationFn: async (body: { run_id: string; kind: "forecasts" | "metrics" }) => {
      const e = await post<{ download_url: string }>("/exports", body);
      const res = await fetch(e.download_url, { credentials: "same-origin" });
      if (!res.ok) throw new Error((await res.json()).error?.message ?? "download refused");
      const url = URL.createObjectURL(await res.blob());
      const a = document.createElement("a");
      a.href = url;
      a.download = `chronos-${body.kind}-${body.run_id.slice(0, 8)}.csv`;
      a.click();
      setTimeout(() => URL.revokeObjectURL(url), 30_000); // the browser reads it after the click
    },
  });
}
