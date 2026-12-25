import { defineSourceText } from "@/lib/i18n";
import { useEffect, useState } from "react";

import { apiFetch } from "@/api/client";

export interface EntityTimeSeriesSnapshotValue {
  property_name: string;
  value_type: string;
  value: unknown;
  observed_at: string | null;
  first_observed_at: string | null;
  last_observed_at: string | null;
  has_open_ended_interval: boolean;
  source_count: number;
}

export interface EntityTimeSeriesSnapshot {
  entity_id: string;
  as_of: string;
  values: EntityTimeSeriesSnapshotValue[];
}

interface SnapshotState {
  snapshot: EntityTimeSeriesSnapshot | null;
  rangeSnapshot: EntityTimeSeriesSnapshot | null;
  loading: boolean;
  error: string | null;
}

interface InternalSnapshotState {
  snapshot: EntityTimeSeriesSnapshot | null;
  loading: boolean;
  error: string | null;
  requestKey: string | null;
}

const EMPTY_INTERNAL_STATE: InternalSnapshotState = {
  snapshot: null,
  loading: false,
  error: null,
  requestKey: null,
};
const EMPTY_STATE: SnapshotState = {
  snapshot: null,
  rangeSnapshot: null,
  loading: false,
  error: null,
};

export function useEntityTimeSeriesSnapshot(
  entityId: string | null,
  projectId: string | null,
  asOfEpochSeconds: number | null,
  revision = 0,
): SnapshotState {
  const [state, setState] =
    useState<InternalSnapshotState>(EMPTY_INTERNAL_STATE);
  const requestKey =
    entityId && projectId && asOfEpochSeconds !== null
      ? `${entityId}:${projectId}:${asOfEpochSeconds}:${revision}`
      : null;

  useEffect(() => {
    if (!entityId || !projectId || asOfEpochSeconds === null || !requestKey)
      return;
    const controller = new AbortController();
    const timer = window.setTimeout(() => {
      setState((current) => ({
        requestKey,
        snapshot:
          current.snapshot?.entity_id === entityId ? current.snapshot : null,
        loading: true,
        error: null,
      }));
      const params = new URLSearchParams({
        project_id: projectId,
        as_of: new Date(asOfEpochSeconds * 1000).toISOString(),
      });
      void apiFetch<EntityTimeSeriesSnapshot>(
        `/network/entity/${encodeURIComponent(entityId)}/timeseries-snapshot?${params}`,
        { signal: controller.signal },
      )
        .then((snapshot) => {
          if (!controller.signal.aborted) {
            setState({
              requestKey,
              snapshot,
              loading: false,
              error: null,
            });
          }
        })
        .catch((error: unknown) => {
          if (!controller.signal.aborted) {
            setState((current) => ({
              requestKey,
              snapshot:
                current.snapshot?.entity_id === entityId
                  ? current.snapshot
                  : null,
              loading: false,
              error:
                error instanceof Error
                  ? error.message
                  : defineSourceText("Could not resolve values at this time"),
            }));
          }
        });
    }, 120);
    return () => {
      window.clearTimeout(timer);
      controller.abort();
    };
  }, [asOfEpochSeconds, entityId, projectId, requestKey]);

  if (requestKey === null) return EMPTY_STATE;
  const rangeSnapshot =
    state.snapshot?.entity_id === entityId ? state.snapshot : null;
  if (state.requestKey !== requestKey) {
    return {
      snapshot: null,
      rangeSnapshot,
      loading: true,
      error: null,
    };
  }
  return {
    snapshot: state.loading || state.error ? null : state.snapshot,
    rangeSnapshot,
    loading: state.loading,
    error: state.error,
  };
}
