import type { GeoAlert, UseGeoAlertsResult } from "./useGeoAlerts";

/** Combine both placement classes into one stable, chronological replay lane. */
export function geoIncidentEvents(
  result: Pick<UseGeoAlertsResult, "alerts" | "off_map">,
): GeoAlert[] {
  return [...result.alerts, ...result.off_map]
    .filter(
      (alert) =>
        alert.created_at !== null &&
        Number.isFinite(Date.parse(alert.created_at)),
    )
    .sort(
      (left, right) =>
        Date.parse(left.created_at ?? "") - Date.parse(right.created_at ?? ""),
    );
}

export interface PositionedGeoIncident {
  incident: GeoAlert;
  left: number;
  offsetPx: number;
}

/** Fan coincident events inward by a full hit-target width. */
export function positionGeoIncidents(
  events: readonly GeoAlert[],
  startEpochSeconds: number,
  endEpochSeconds: number,
): PositionedGeoIncident[] {
  const duration = Math.max(1, endEpochSeconds - startEpochSeconds);
  const positioned = events.map((incident) => {
    const detectedAt = Date.parse(incident.created_at ?? "") / 1_000;
    return {
      incident,
      left: Math.max(
        0,
        Math.min(100, ((detectedAt - startEpochSeconds) / duration) * 100),
      ),
      offsetPx: 0,
    };
  });
  for (let start = 0; start < positioned.length; ) {
    let end = start + 1;
    while (
      end < positioned.length &&
      Math.abs(positioned[end].left - positioned[start].left) < 0.75
    ) {
      end += 1;
    }
    const count = end - start;
    for (let index = start; index < end; index += 1) {
      const rank = index - start;
      const slots =
        positioned[start].left >= 99
          ? rank - (count - 1)
          : positioned[start].left <= 1
            ? rank
            : rank - (count - 1) / 2;
      positioned[index].offsetPx = slots === 0 ? 0 : slots * 22;
    }
    start = end;
  }
  return positioned;
}
