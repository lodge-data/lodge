/**
 * What the project noticed, for the pane to ring and for the panel to explain.
 *
 * A PROJECT-WIDE READ, NOT A VIEWPORT ONE, and that is deliberate rather than
 * a shortcut. ``api/network/geo_alerts`` takes no bbox at all: alerts are
 * low-cardinality, they are read as a list, and a shape parameter would make
 * every figure in the response differenceable against a redrawn box -- one bit
 * per redraw about where a withheld facility is. So this fetches once per
 * project instead of once per camera move, which also means panning and
 * zooming cost nothing here.
 *
 * A single in-flight request is shared across every caller in the page. The
 * canvas rings the alerts and the entity panel explains one of them, and those
 * are two components mounted at different times asking the same question; two
 * fetches of a five-hundred-row list per selection is waste with no upside.
 * The cache is invalidated by an explicit refresh, never by a timer -- a list
 * that silently reorders under an operator mid-read is worse than a stale one
 * with a button.
 */

import { useCallback, useEffect, useMemo, useState } from "react";

import { apiFetch } from "@/api/client";

/** The three words, ordered. Not a scale: the order exists so a list can be
 *  ranked and a floor can be expressed, and nothing may average these. */
export const GEO_ALERT_SEVERITIES = ["info", "warning", "critical"] as const;

export type GeoAlertSeverity = (typeof GEO_ALERT_SEVERITIES)[number];

/** Why an alert could not be drawn. There is deliberately no
 *  ``policy_withheld``: a count of alerts hidden by object policy is a fact
 *  about hidden facilities, so those are absent from the response entirely
 *  rather than counted as a hole. */
export type GeoAlertOffMapReason = "no_placement" | "unplaceable";

export interface GeoAlert {
  id: string;
  rule_id: string;
  rule_name: string;
  trigger_kind: string;
  /** The EFFECTIVE severity: what the author declared, escalated by what
   *  actually happened. A firing that could not act is always critical. */
  severity: GeoAlertSeverity;
  status: string;
  error: string | null;
  entity_id: string | null;
  entity_type: string | null;
  entity_name: string | null;
  /** The object's current operational state. Carried so the detail panel can
   *  filter the available operations to the ones that admit it -- which is
   *  what "the operation that would resolve this" means. */
  state: string | null;
  operation_run_id: string | null;
  run_status: string | null;
  run_error: string | null;
  created_at: string | null;
}

export interface GeoAlertOnMap extends GeoAlert {
  longitude: number;
  latitude: number;
}

export interface GeoAlertOffMap extends GeoAlert {
  reason: GeoAlertOffMapReason;
}

export interface GeoAlertsResponse {
  alerts: GeoAlertOnMap[];
  off_map: GeoAlertOffMap[];
  /** Alerts this caller may see, on the map and off it. Exact unless
   *  ``truncated``, in which case it is a lower bound. */
  total: number;
  truncated: boolean;
  cap: number;
}

export interface UseGeoAlertsResult extends GeoAlertsResponse {
  loading: boolean;
  /** The read failed. Distinct from "no alerts": a pane that draws no rings
   *  because a request 500'd must not read as a calm map. */
  failed: boolean;
  refresh: () => void;
}

const EMPTY_ALERTS: GeoAlertOnMap[] = [];
const EMPTY_OFF_MAP: GeoAlertOffMap[] = [];

// Frozen module constants rather than fresh literals per render: the canvas
// keys its layer memo on ``alerts``, and a new array identity there rebuilds
// the halo buffers on every render for the entire time nothing is wrong.
const EMPTY_RESPONSE: GeoAlertsResponse = {
  alerts: EMPTY_ALERTS,
  off_map: EMPTY_OFF_MAP,
  total: 0,
  truncated: false,
  cap: 0,
};

interface CacheEntry {
  promise: Promise<GeoAlertsResponse>;
  /** Bumped by ``refresh``; a response for a superseded generation is dropped
   *  rather than written, so a slow request cannot repaint a newer answer. */
  generation: number;
}

const cache = new Map<string, CacheEntry>();

/** Drop a project's cached read so the next mount refetches. Exported for the
 *  approval path: executing a run changes what is alerting, and a panel that
 *  kept showing the alert it just resolved is contradicting itself. */
export function invalidateGeoAlerts(projectId?: string): void {
  if (!projectId) {
    cache.clear();
    return;
  }
  for (const key of cache.keys()) {
    if (key === projectId || key.startsWith(`${projectId}:`)) cache.delete(key);
  }
}

function load(
  projectId: string,
  generation: number,
  startEpochSeconds?: number,
  endEpochSeconds?: number,
): Promise<GeoAlertsResponse> {
  const windowKey =
    startEpochSeconds === undefined || endEpochSeconds === undefined
      ? "current"
      : `${startEpochSeconds}:${endEpochSeconds}`;
  const cacheKey = `${projectId}:${windowKey}`;
  const existing = cache.get(cacheKey);
  if (existing && existing.generation === generation) return existing.promise;
  const params = new URLSearchParams({ project_id: projectId });
  if (startEpochSeconds !== undefined && endEpochSeconds !== undefined) {
    params.set("start", new Date(startEpochSeconds * 1_000).toISOString());
    params.set("end", new Date(endEpochSeconds * 1_000).toISOString());
  }
  const promise = apiFetch<GeoAlertsResponse>(`/network/geo/alerts?${params}`);
  cache.set(cacheKey, { promise, generation });
  // A failure must not be cached: the next mount has to be able to try again,
  // and an error stored here would make one bad request look like a project
  // with no alerts for as long as the page lives.
  void promise.catch(() => {
    if (cache.get(cacheKey)?.promise === promise) cache.delete(cacheKey);
  });
  return promise;
}

export function useGeoAlerts({
  projectId,
  enabled = true,
  startEpochSeconds,
  endEpochSeconds,
}: {
  projectId: string;
  /** False for a pane that is not drawing alerts. A fetch nobody reads is a
   *  round trip per pane in a four-up grid. */
  enabled?: boolean;
  /** Optional bounded replay window. Both values are required together. */
  startEpochSeconds?: number;
  endEpochSeconds?: number;
}): UseGeoAlertsResult {
  const [generation, setGeneration] = useState(0);
  const [settled, setSettled] = useState<{
    key: string;
    response: GeoAlertsResponse | null;
  } | null>(null);

  const windowKey =
    startEpochSeconds === undefined || endEpochSeconds === undefined
      ? "current"
      : `${startEpochSeconds}:${endEpochSeconds}`;
  const key =
    enabled && projectId ? `${projectId}:${windowKey}:${generation}` : "";

  useEffect(() => {
    if (!key) return;
    let cancelled = false;
    void load(projectId, generation, startEpochSeconds, endEpochSeconds)
      .then((response) => {
        if (!cancelled) setSettled({ key, response });
      })
      .catch(() => {
        // Reported as failed, never as an empty list.
        if (!cancelled) setSettled({ key, response: null });
      });
    return () => {
      cancelled = true;
    };
  }, [endEpochSeconds, generation, key, projectId, startEpochSeconds]);

  const refresh = useCallback(() => {
    invalidateGeoAlerts(projectId);
    setGeneration((current) => current + 1);
  }, [projectId]);

  return useMemo(() => {
    if (!key)
      return { ...EMPTY_RESPONSE, loading: false, failed: false, refresh };
    if (settled?.key !== key) {
      return { ...EMPTY_RESPONSE, loading: true, failed: false, refresh };
    }
    if (!settled.response) {
      return { ...EMPTY_RESPONSE, loading: false, failed: true, refresh };
    }
    return {
      alerts: settled.response.alerts ?? EMPTY_ALERTS,
      off_map: settled.response.off_map ?? EMPTY_OFF_MAP,
      total: settled.response.total ?? 0,
      truncated: settled.response.truncated ?? false,
      cap: settled.response.cap ?? 0,
      loading: false,
      failed: false,
      refresh,
    };
  }, [key, settled, refresh]);
}

/** Events detected no later than the visible playhead. */
export function geoAlertsThroughPlayhead(
  response: Pick<GeoAlertsResponse, "alerts" | "off_map">,
  playheadEpochSeconds: number,
): Pick<GeoAlertsResponse, "alerts" | "off_map"> {
  const visible = (alert: GeoAlert) => {
    if (!alert.created_at) return false;
    const detectedAt = Date.parse(alert.created_at) / 1_000;
    return Number.isFinite(detectedAt) && detectedAt <= playheadEpochSeconds;
  };
  return {
    alerts: response.alerts.filter(visible),
    off_map: response.off_map.filter(visible),
  };
}

/** Every alert this entity has, on the map or off it, newest first.
 *
 *  The detail panel asks per entity while the response is per project, so the
 *  split the map cares about (drawn / not drawn) is exactly the split the
 *  panel does not: an operator who clicked a facility wants everything the
 *  system noticed about it. */
export function alertsForEntity(
  response: Pick<GeoAlertsResponse, "alerts" | "off_map">,
  entityId: string | null | undefined,
): GeoAlert[] {
  if (!entityId) return [];
  return [...response.alerts, ...response.off_map].filter(
    (alert) => alert.entity_id === entityId,
  );
}
