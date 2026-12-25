import { useCallback, useEffect, useMemo, useState } from "react";

import { defineSourceText } from "@/lib/i18n";
import type { ModelRun } from "./api";
import { ACTIVE_STATUSES } from "./useModelStudio";
import {
  fetchModelDatasets,
  fetchRunTracking,
  type ModelDatasets,
  type RunTracking,
} from "./trackingApi";

const POLL_MS = 5_000;

function message(reason: unknown): string {
  return reason instanceof Error ? reason.message : defineSourceText("Request failed");
}

/** Metric series for the chosen runs, refreshed while any of them is still running. */
export function useRunTracking(modelId: string, runs: ModelRun[], runIds: string[]) {
  const [tracked, setTracked] = useState<RunTracking[]>([]);
  const [error, setError] = useState("");
  const key = runIds.join(",");
  const live = runs.some((run) => runIds.includes(run.id) && ACTIVE_STATUSES.has(run.status));
  // A run that finished since the last read still has final points to fetch.
  const statusKey = runs
    .filter((run) => runIds.includes(run.id))
    .map((run) => `${run.id}:${run.status}`)
    .join(",");

  const load = useCallback(async () => {
    if (runIds.length === 0) {
      setTracked([]);
      return;
    }
    try {
      const response = await fetchRunTracking(modelId, runIds);
      setTracked(response.runs);
      setError("");
    } catch (reason) {
      setError(message(reason));
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [modelId, key]);

  useEffect(() => {
    void load();
  }, [load, statusKey, runIds.length]);
  useEffect(() => {
    if (!live) return;
    const handle = window.setInterval(() => void load(), POLL_MS);
    return () => window.clearInterval(handle);
  }, [live, load]);

  const loading = runIds.length > 0 && tracked.length === 0 && !error;
  return { tracked, error, loading, reload: load };
}

/** The model's dataset and output tables, refreshed when its runs change state. */
export function useModelDatasets(modelId: string, runs: ModelRun[]) {
  const [datasets, setDatasets] = useState<ModelDatasets | null>(null);
  const [error, setError] = useState("");
  const signature = useMemo(
    () => runs.map((run) => `${run.id}:${run.status}:${run.output_datatable_id ?? ""}`).join(","),
    [runs],
  );

  const load = useCallback(async () => {
    try {
      setDatasets(await fetchModelDatasets(modelId));
      setError("");
    } catch (reason) {
      setError(message(reason));
    }
  }, [modelId]);

  useEffect(() => {
    void load();
  }, [load, signature]);

  return { datasets, error, reload: load };
}
