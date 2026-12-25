import { useEffect, useState } from "react";

import { readEntitySummary } from "../entityDetailReads";
import type { EntityDetail } from "../types";

type RouteAnswer = {
  key: string;
  value: unknown;
};

export function routePlanFromEntityDetail(detail: EntityDetail): unknown {
  return detail.properties.route_plan ?? detail.properties.planned_route;
}

/**
 * Read the selected object's active route from the entity API rather than the
 * graph artifact. Graph properties are a projection snapshot and can remain
 * older than an operation that just changed the object's approved plan.
 */
export function useGeoSelectedRoutePlan(
  projectId: string,
  entityId: string | null,
  refreshToken: number,
  fallback: unknown,
): unknown {
  const key = entityId ? `${projectId}:${entityId}:${refreshToken}` : "";
  const [answer, setAnswer] = useState<RouteAnswer | null>(null);

  useEffect(() => {
    if (!entityId) return;
    let cancelled = false;
    // The summary card's own read: a click opens the card and asks for the
    // route in the same gesture, and asking for the same summary is what lets
    // ``readEntityDetail`` answer both with one request. The route lives in
    // the entity's properties, so the read leaves out relationships and
    // metrics.
    void readEntitySummary(entityId, projectId)
      .then((detail) => {
        if (!cancelled) {
          setAnswer({ key, value: routePlanFromEntityDetail(detail) });
        }
      })
      .catch(() => {
        // A route refresh must not take down the rest of the geographic pane.
        // The projection snapshot remains a truthful, if potentially older,
        // fallback until the next live invalidation retries the entity read.
      });
    return () => {
      cancelled = true;
    };
  }, [entityId, key, projectId]);

  return answer?.key === key ? answer.value : fallback;
}
