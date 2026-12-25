/** Policy-safe operational state derived locally across a replay window. */

import { useEffect, useMemo, useRef, useState } from "react";

import { apiFetch } from "@/api/client";

import { geoTemporalWindowKey, type GeoTemporalSelection } from "./geoTemporal";
import { objectStateKey } from "./geoObjectStateColors";

export const GEO_STATE_MAX_ENTITIES = 50_000;

export interface GeoObjectState {
  state: string;
  entity_type: string;
  dwell_band: string;
}

export interface GeoObjectStateLegendRow {
  entity_type: string;
  state: string;
  display_name: string;
  color: string | null;
  palette_index: number;
  count: number;
  undeclared: boolean;
}

interface StatePoint {
  state: string;
  /** Null for an implicit declared initial state with no recorded transition. */
  entered_at: string | null;
}

interface StateTransition {
  id: string;
  from_state: string | null;
  to_state: string;
  entered_at: string;
  actor_kind: string;
  operation_run_id: string | null;
  provenance?: "planned";
}

interface EntityStateHistory {
  entity_type: string;
  baseline: StatePoint | null;
  transitions: StateTransition[];
}

interface StateCatalogRow extends Omit<GeoObjectStateLegendRow, "count"> {
  dwell_thresholds: Record<string, number>;
}

export interface ObjectStateHistoryResponse {
  entity_ids: string[];
  histories: Record<string, EntityStateHistory>;
  catalog: StateCatalogRow[];
  start: string;
  end: string;
  event_cap: number;
}

export interface UseGeoObjectStatesResult {
  states: Record<string, GeoObjectState>;
  legend: GeoObjectStateLegendRow[];
  statelessCount: number;
  loading: boolean;
  failed: boolean;
  overBudget: boolean;
}

const EMPTY: UseGeoObjectStatesResult = {
  states: {},
  legend: [],
  statelessCount: 0,
  loading: false,
  failed: false,
  overBudget: false,
};
const EMPTY_LOADING: UseGeoObjectStatesResult = { ...EMPTY, loading: true };
const EMPTY_FAILED: UseGeoObjectStatesResult = { ...EMPTY, failed: true };
const EMPTY_OVER_BUDGET: UseGeoObjectStatesResult = {
  ...EMPTY,
  overBudget: true,
};

export function geoObjectStateKey(
  projectId: string,
  entityIds: readonly string[],
): string {
  let fold = 0;
  for (const id of entityIds) {
    let hash = 0x811c9dc5;
    for (let i = 0; i < id.length; i += 1) {
      hash ^= id.charCodeAt(i);
      hash = Math.imul(hash, 0x01000193) >>> 0;
    }
    fold = (fold ^ hash) >>> 0;
  }
  return `${projectId}:${entityIds.length}:${fold.toString(16)}`;
}

function epochSeconds(value: string): number | null {
  const parsed = Date.parse(value);
  return Number.isFinite(parsed) ? Math.floor(parsed / 1_000) : null;
}

function upperBound(sorted: readonly number[], value: number): number {
  let low = 0;
  let high = sorted.length;
  while (low < high) {
    const middle = (low + high) >>> 1;
    if ((sorted[middle] ?? Infinity) <= value) low = middle + 1;
    else high = middle;
  }
  return low;
}

function catalogByState(response: ObjectStateHistoryResponse) {
  return new Map(
    response.catalog.map((row) => [
      objectStateKey(row.entity_type, row.state),
      row,
    ]),
  );
}

/** Instants when state fill or dwell rim can actually change. */
export function geoObjectStateChangeInstants(
  response: ObjectStateHistoryResponse,
): number[] {
  const catalog = catalogByState(response);
  const start = epochSeconds(response.start) ?? -Infinity;
  const end = epochSeconds(response.end) ?? Infinity;
  const changes = new Set<number>();

  for (const history of Object.values(response.histories)) {
    const periods: Array<{ state: string; entered: number; end: number }> = [];
    const transitions = history.transitions
      .map((transition) => ({
        state: transition.to_state,
        entered: epochSeconds(transition.entered_at),
      }))
      .filter(
        (row): row is { state: string; entered: number } =>
          row.entered !== null,
      );
    if (history.baseline) {
      const entered = history.baseline.entered_at
        ? epochSeconds(history.baseline.entered_at)
        : null;
      if (entered !== null) {
        periods.push({
          state: history.baseline.state,
          entered,
          end: transitions[0]?.entered ?? end,
        });
      }
    }
    transitions.forEach((transition, index) => {
      changes.add(transition.entered);
      periods.push({
        state: transition.state,
        entered: transition.entered,
        end: transitions[index + 1]?.entered ?? end,
      });
    });
    for (const period of periods) {
      const row = catalog.get(
        objectStateKey(history.entity_type, period.state),
      );
      for (const threshold of Object.values(row?.dwell_thresholds ?? {})) {
        const instant = period.entered + threshold;
        if (
          instant > start &&
          instant > period.entered &&
          instant < period.end &&
          instant <= end
        ) {
          changes.add(instant);
        }
      }
    }
  }
  return [...changes].sort((left, right) => left - right);
}

function dwellBand(
  enteredAt: number,
  at: number,
  thresholds: Record<string, number> | undefined,
): string {
  const elapsed = Math.max(0, at - enteredAt);
  let band = "fresh";
  for (const candidate of ["steady", "stale", "stuck"]) {
    const threshold = thresholds?.[candidate];
    if (typeof threshold === "number" && elapsed >= threshold) band = candidate;
  }
  return band;
}

export function deriveGeoObjectStates(
  response: ObjectStateHistoryResponse,
  atEpochSeconds: number,
): UseGeoObjectStatesResult {
  const catalog = catalogByState(response);
  const states: Record<string, GeoObjectState> = {};
  const counts = new Map<string, number>();
  let statelessCount = 0;

  for (const entityId of response.entity_ids) {
    const history = response.histories[entityId];
    if (!history) {
      statelessCount += 1;
      continue;
    }
    let state = history.baseline?.state ?? null;
    let enteredAt = history.baseline?.entered_at
      ? epochSeconds(history.baseline.entered_at)
      : null;
    for (const transition of history.transitions) {
      const transitionAt = epochSeconds(transition.entered_at);
      if (transitionAt === null || transitionAt > atEpochSeconds) break;
      state = transition.to_state;
      enteredAt = transitionAt;
    }
    if (!state) {
      statelessCount += 1;
      continue;
    }
    const key = objectStateKey(history.entity_type, state);
    const catalogRow = catalog.get(key);
    states[entityId] = {
      state,
      entity_type: history.entity_type,
      dwell_band:
        enteredAt === null
          ? "fresh"
          : dwellBand(
              enteredAt,
              atEpochSeconds,
              catalogRow?.dwell_thresholds,
            ),
    };
    counts.set(key, (counts.get(key) ?? 0) + 1);
  }

  const legend = response.catalog
    .filter(
      (row) =>
        (counts.get(objectStateKey(row.entity_type, row.state)) ?? 0) > 0,
    )
    .map((row) => ({
      entity_type: row.entity_type,
      state: row.state,
      display_name: row.display_name,
      color: row.color,
      palette_index: row.palette_index,
      undeclared: row.undeclared,
      count: counts.get(objectStateKey(row.entity_type, row.state)) ?? 0,
    }));
  return {
    states,
    legend,
    statelessCount,
    loading: false,
    failed: false,
    overBudget: false,
  };
}

interface UseGeoObjectStatesArgs {
  projectId: string;
  entityIds: readonly string[];
  enabled: boolean;
  drawnCount: number;
  temporal: GeoTemporalSelection;
  refreshToken?: number;
}

export function useGeoObjectStates({
  projectId,
  entityIds,
  enabled,
  drawnCount,
  temporal,
  refreshToken = 0,
}: UseGeoObjectStatesArgs): UseGeoObjectStatesResult {
  const [settled, setSettled] = useState<{
    key: string;
    response: ObjectStateHistoryResponse | null;
    changeInstants: number[];
  } | null>(null);
  const overBudget = enabled && drawnCount > GEO_STATE_MAX_ENTITIES;
  const key = useMemo(
    () =>
      enabled && !overBudget && entityIds.length > 0
        ? `${geoObjectStateKey(projectId, entityIds)}:${geoTemporalWindowKey(temporal)}:${refreshToken}`
        : "",
    [enabled, entityIds, overBudget, projectId, refreshToken, temporal],
  );
  const idsRef = useRef(entityIds);
  useEffect(() => {
    idsRef.current = entityIds;
  }, [entityIds]);

  useEffect(() => {
    if (!key) return;
    const controller = new AbortController();
    void apiFetch<ObjectStateHistoryResponse>(
      "/network/geo/object-state-history",
      {
        method: "POST",
        body: JSON.stringify({
          project_id: projectId,
          entity_ids: idsRef.current,
          start: new Date(temporal.startEpochSeconds * 1_000).toISOString(),
          end: new Date(temporal.endEpochSeconds * 1_000).toISOString(),
        }),
        signal: controller.signal,
      },
    )
      .then((response) => {
        if (!controller.signal.aborted) {
          setSettled({
            key,
            response,
            changeInstants: geoObjectStateChangeInstants(response),
          });
        }
      })
      .catch(() => {
        if (!controller.signal.aborted) {
          setSettled({ key, response: null, changeInstants: [] });
        }
      });
    return () => controller.abort();
  }, [key, projectId, temporal.endEpochSeconds, temporal.startEpochSeconds]);

  const active = settled?.key === key ? settled : null;
  const changeCursor = active
    ? upperBound(active.changeInstants, temporal.playheadEpochSeconds)
    : 0;
  const snapshotEpochSeconds = active
    ? (active.changeInstants[changeCursor - 1] ?? temporal.startEpochSeconds)
    : temporal.startEpochSeconds;

  return useMemo(() => {
    if (overBudget) return EMPTY_OVER_BUDGET;
    if (!key) return EMPTY;
    if (!active) return EMPTY_LOADING;
    if (!active.response) return EMPTY_FAILED;
    return deriveGeoObjectStates(active.response, snapshotEpochSeconds);
  }, [active, key, overBudget, snapshotEpochSeconds]);
}
