/**
 * Region-select request lifecycle for one geographic pane.
 *
 * Owns the in-flight request, the abort of a superseded one, and the last
 * result. Kept separate from the drawing hook because a region select outlives
 * the gesture that produced it: the analyst draws once and then keeps working
 * against the returned entity set.
 */

import { useCallback, useEffect, useRef, useState } from "react";
import { ApiRequestError } from "@/api/client";
import type { PropertyFilterValue } from "@/lib/propertyFilterParams";
import { zoneGeoJson } from "../drawing/zones";
import type { DrawnPolygon, LngLat } from "../drawing/types";
import { selectRegion, type RegionSelectResult } from "./regionSelectApi";
import { defineSourceText } from "@/lib/i18n";


export interface RegionSelection {
  zoneId: string;
  zoneName: string;
  result: RegionSelectResult;
  /** The project the region was drawn over. */
  projectId: string;
  /**
   * The ring exactly as the server was asked about it. Carried on the result
   * so a follow-up action -- clipping a DataTable to the same region -- asks
   * about the same shape rather than re-deriving it from pane state that may
   * have moved on.
   */
  polygon: { type: "Polygon"; coordinates: LngLat[][] };
}

export interface UseRegionSelectParams {
  projectId: string;
  entityTypes?: string[];
  minMentionCount?: number;
  propertyFilters?: Record<string, PropertyFilterValue>;
  /** Applies the returned ids as the pane's selection. */
  onEntitiesSelected?: (entityIds: string[]) => void;
}

export interface RegionSelectState {
  selection: RegionSelection | null;
  pendingZoneId: string | null;
  error: string | null;
  run: (zone: DrawnPolygon) => void;
  clear: () => void;
}

export function useRegionSelect(params: UseRegionSelectParams): RegionSelectState {
  const {
    projectId,
    entityTypes,
    minMentionCount,
    propertyFilters,
    onEntitiesSelected,
  } = params;
  const [selection, setSelection] = useState<RegionSelection | null>(null);
  const [pendingZoneId, setPendingZoneId] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const abortRef = useRef<AbortController | null>(null);
  // Latest-value ref: the callback only ever fires from a settled request or a
  // click, both after the commit that synced it.
  const onEntitiesSelectedRef = useRef(onEntitiesSelected);
  useEffect(() => {
    onEntitiesSelectedRef.current = onEntitiesSelected;
  }, [onEntitiesSelected]);

  useEffect(
    () => () => {
      abortRef.current?.abort();
    },
    [],
  );

  const run = useCallback(
    (zone: DrawnPolygon) => {
      // A second draw supersedes the first. Leaving the earlier request in
      // flight would let a slower answer for an older region land last.
      abortRef.current?.abort();
      const controller = new AbortController();
      abortRef.current = controller;
      setPendingZoneId(zone.id);
      setError(null);
      const polygon = zoneGeoJson(zone);
      selectRegion({
        projectId,
        polygon,
        entityTypes,
        minMentionCount,
        propertyFilters,
        signal: controller.signal,
      })
        .then((result) => {
          if (controller.signal.aborted) return;
          setSelection({
            zoneId: zone.id,
            zoneName: zone.name,
            result,
            projectId,
            polygon,
          });
          setPendingZoneId(null);
          onEntitiesSelectedRef.current?.(result.entity_ids);
        })
        .catch((err: unknown) => {
          if (controller.signal.aborted) return;
          setPendingZoneId(null);
          if (err instanceof ApiRequestError) {
            setError(
              err.status === 503
                ? defineSourceText("Geographic region selection is unavailable on this server.")
                : (err.detail ?? err.message),
            );
            return;
          }
          setError(err instanceof Error ? err.message : defineSourceText("Region select failed."));
        });
    },
    [entityTypes, minMentionCount, projectId, propertyFilters],
  );

  const clear = useCallback(() => {
    abortRef.current?.abort();
    setPendingZoneId(null);
    setSelection(null);
    setError(null);
    onEntitiesSelectedRef.current?.([]);
  }, []);

  return { selection, pendingZoneId, error, run, clear };
}
