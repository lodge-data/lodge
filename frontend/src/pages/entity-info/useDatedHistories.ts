import { useCallback, useEffect, useMemo, useState } from "react";

import { apiFetch } from "@/api/client";

import type { DatedPoint } from "./propertySchema";

/** What a property holds now, as the server resolves it: one value, or every
 *  value reported together at the latest instant. ``at`` is that instant. */
export interface CurrentValue {
  value: unknown;
  at: string;
}

export type DatedHistories =
  | { status: "idle" }
  | { status: "loading" }
  | {
      status: "ready";
      histories: Record<string, DatedPoint[]>;
      current: Record<string, CurrentValue>;
      complete: boolean;
    }
  | { status: "error"; message: string };

interface SnapshotBatchResponse {
  items: Array<{
    entity_id: string;
    histories?: Record<string, DatedPoint[] | null>;
    values?: Array<{ property_name: string; value: unknown; observed_at: string | null }>;
  }>;
  histories_complete?: boolean;
}

// Each snapshot read accepts 32 properties. Read every batch so large
// schemas retain complete histories, with no time-span cap.
const MAX_PROPERTIES = 32;

/** Complete dated histories of an entity's time-varying properties. */
export function useDatedHistories(
  projectId: string | undefined,
  entityId: string | undefined,
  propertyNames: string[],
): { state: DatedHistories; reload: () => void } {
  const key = propertyNames.slice().sort().join("\u0000");
  const names = useMemo(() => (key ? key.split("\u0000") : []), [key]);
  const [snapshot, setSnapshot] = useState<{ key: string; state: DatedHistories }>({ key: "", state: { status: "idle" } });
  const [reloadKey, setReloadKey] = useState(0);
  const reload = useCallback(() => setReloadKey((value) => value + 1), []);

  const scope = `${projectId}:${entityId}:${key}:${reloadKey}`;
  useEffect(() => {
    const setState = (state: DatedHistories) => setSnapshot({ key: scope, state });
    if (!projectId || !entityId || names.length === 0) {
      queueMicrotask(() => setState({ status: "idle" }));
      return;
    }
    let cancelled = false;
    queueMicrotask(() => {
      if (!cancelled) setState({ status: "loading" });
    });
    async function load() {
      const histories: Record<string, DatedPoint[]> = {};
      const current: Record<string, CurrentValue> = {};
      let complete = true;
      const asOf = new Date().toISOString();
      for (let offset = 0; offset < names.length; offset += MAX_PROPERTIES) {
        if (cancelled) return;
        const batch = names.slice(offset, offset + MAX_PROPERTIES);
        const response = await apiFetch<SnapshotBatchResponse>(
          `/ontology/entities/timeseries-snapshot/batch?project_id=${encodeURIComponent(projectId!)}`,
          {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({
              entity_ids: [entityId], as_of: asOf, include_history: true,
              include_snapshot: true, property_names: batch,
            }),
          },
        );
        if (cancelled) return;
        const item = response.items.find((row) => row.entity_id === entityId);
        for (const name of batch) histories[name] = item?.histories?.[name] ?? [];
        for (const row of item?.values ?? []) {
          if (row.observed_at !== null && row.value !== null && row.value !== undefined) {
            current[row.property_name] = { value: row.value, at: row.observed_at };
          }
        }
        complete = complete && response.histories_complete !== false;
      }
      setState({ status: "ready", histories, current, complete });
    }
    load()
      .catch((error: unknown) => {
        if (!cancelled) {
          setState({
            status: "error",
            message: error instanceof Error ? error.message : String(error),
          });
        }
      });
    return () => {
      cancelled = true;
    };
  }, [projectId, entityId, names, reloadKey, scope]);

  return { state: snapshot.key === scope ? snapshot.state : { status: "loading" }, reload };
}
