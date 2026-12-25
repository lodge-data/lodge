/**
 * The coloured property's values AT THE PLAYHEAD, for replay.
 *
 * The artifact packs each node's latest value of the colour property; that
 * is the map now. Dragged into the past, a map coloured by wind speed kept
 * showing today's wind. When the coloured property is numeric and the
 * playhead is behind the present, this reads the value each carrying node
 * had at that instant from the time-series snapshot and hands the scene a
 * per-id override. Nodes that carry the property but had no reading then
 * take the no-value colour, which is the truthful answer for that instant.
 *
 * Bounded: at most ``GEO_PLAYHEAD_VALUES_MAX_ENTITIES`` carrying nodes, in
 * batches the endpoint accepts, keyed on a playhead snapped to whole
 * minutes so a playing timeline does not fetch per frame.
 */

import { useEffect, useMemo, useRef, useState } from "react";

import { apiFetch } from "@/api/client";
import type { PackedNetworkBinaryGraph } from "../network-binary-format";
import type { ColorSelection } from "../types";
import type { GeoTemporalSelection } from "./geoTemporal";

export const GEO_PLAYHEAD_VALUES_MAX_ENTITIES = 2_000;
const SNAPSHOT_BATCH = 500;
/** A playhead within this many seconds of now is the present: the packed
 *  (latest) values already answer it, and no read is made. */
const PRESENT_TOLERANCE_SECONDS = 120;
const PLAYHEAD_SNAP_SECONDS = 60;

interface SnapshotBatchResponse {
  items: Array<{
    entity_id: string;
    values: Array<{ property_name: string; value: unknown }>;
  }>;
}

export interface GeoPlayheadValues {
  /** Values by node id, or ``null`` while no override applies. */
  overrides: ReadonlyMap<string, number | null> | null;
  pending: boolean;
  overBudget: boolean;
}

/** Node ids that carry the packed numeric colour property. */
export function carryingNodeIds(graph: PackedNetworkBinaryGraph): string[] {
  const values = graph.arrays.nodeColorValue;
  const ids: string[] = [];
  for (let index = 0; index < graph.nodeCount; index += 1) {
    const value = values[index];
    if (value !== undefined && !Number.isNaN(value)) ids.push(graph.nodeIdAt(index));
  }
  return ids;
}

export function playheadIsPast(
  temporal: GeoTemporalSelection,
  nowEpochSeconds = Math.floor(Date.now() / 1_000),
): boolean {
  return temporal.playheadEpochSeconds < nowEpochSeconds - PRESENT_TOLERANCE_SECONDS;
}

export function parsePlayheadValues(
  response: SnapshotBatchResponse,
  key: string,
  requested: readonly string[],
): Map<string, number | null> {
  const out = new Map<string, number | null>();
  for (const id of requested) out.set(id, null);
  for (const item of response.items ?? []) {
    const row = (item.values ?? []).find((value) => value.property_name === key);
    const number = row ? Number(row.value) : NaN;
    out.set(item.entity_id, Number.isFinite(number) ? number : null);
  }
  return out;
}

export function useGeoTimeSeriesAtPlayhead({
  projectId,
  graph,
  colorSelection,
  temporal,
  temporalAllTime,
}: {
  projectId: string;
  graph: PackedNetworkBinaryGraph | null;
  colorSelection: ColorSelection;
  temporal: GeoTemporalSelection;
  temporalAllTime: boolean;
}): GeoPlayheadValues {
  const packed = graph?.colorProperty ?? null;
  const key =
    colorSelection.kind === "property" &&
    packed &&
    packed.key === colorSelection.key &&
    packed.kind === "numeric"
      ? colorSelection.key
      : null;
  const ids = useMemo(() => (graph && key ? carryingNodeIds(graph) : []), [graph, key]);
  const overBudget = ids.length > GEO_PLAYHEAD_VALUES_MAX_ENTITIES;
  const snappedPlayhead =
    Math.floor(temporal.playheadEpochSeconds / PLAYHEAD_SNAP_SECONDS) * PLAYHEAD_SNAP_SECONDS;
  const active =
    Boolean(key) && !temporalAllTime && !overBudget && ids.length > 0 && playheadIsPast(temporal);
  const requestKey = active ? `${projectId}:${key}:${snappedPlayhead}:${ids.length}:${ids[0]}` : "";
  const idsRef = useRef(ids);
  useEffect(() => {
    idsRef.current = ids;
  }, [ids]);
  const [settled, setSettled] = useState<{
    key: string;
    overrides: Map<string, number | null>;
  } | null>(null);
  useEffect(() => {
    if (!requestKey || !key) return;
    const controller = new AbortController();
    const requested = idsRef.current;
    const asOf = new Date(snappedPlayhead * 1_000).toISOString();
    (async () => {
      const merged = new Map<string, number | null>();
      for (let start = 0; start < requested.length; start += SNAPSHOT_BATCH) {
        const chunk = requested.slice(start, start + SNAPSHOT_BATCH);
        const response = await apiFetch<SnapshotBatchResponse>(
          `/ontology/entities/timeseries-snapshot/batch?project_id=${encodeURIComponent(projectId)}`,
          {
            method: "POST",
            body: JSON.stringify({
              entity_ids: chunk,
              as_of: asOf,
              property_names: [key],
              include_snapshot: true,
              include_history: false,
            }),
            signal: controller.signal,
          },
        );
        for (const [id, value] of parsePlayheadValues(response, key, chunk)) merged.set(id, value);
      }
      if (!controller.signal.aborted) setSettled({ key: requestKey, overrides: merged });
    })().catch(() => {
      // A failed read leaves the packed (latest) colours in place; the next
      // playhead step tries again.
    });
    return () => controller.abort();
  }, [key, projectId, requestKey, snappedPlayhead]);
  if (!active) return { overrides: null, pending: false, overBudget };
  const ready = settled !== null && settled.key === requestKey;
  return { overrides: ready ? settled.overrides : null, pending: !ready, overBudget };
}
